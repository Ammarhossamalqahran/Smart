"""SmartAttend Flask application and real-time attendance server."""

from collections import defaultdict, deque
from datetime import datetime, timedelta
from functools import wraps
from io import BytesIO
import base64
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from zipfile import BadZipFile

import qrcode
from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from flask_wtf.csrf import CSRFError, CSRFProtect
from openpyxl import load_workbook
from werkzeug.middleware.proxy_fix import ProxyFix
from openpyxl.utils.exceptions import InvalidFileException
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import text as sa_text
from sqlalchemy.exc import IntegrityError

try:
    from .export_excel import (
        create_attendance_workbook,
        create_doctor_bus_workbook,
        create_student_roster_template,
    )
    from .models import (
        ApprovedStudent,
        Attendance,
        DoctorAccount,
        DoctorAssignment,
        Lecture,
        StaffInvite,
        Student,
        db,
        iso_utc,
        utcnow,
    )
    from .security import (
        QR_ROTATION_SECONDS,
        ROTATION_SECONDS,
        generate_checkin_code,
        generate_token,
        validate_checkin_code,
        validate_token,
    )
except ImportError:  # Supports `python app.py` from this directory.
    from export_excel import (
        create_attendance_workbook,
        create_doctor_bus_workbook,
        create_student_roster_template,
    )
    from models import (
        ApprovedStudent,
        Attendance,
        DoctorAccount,
        DoctorAssignment,
        Lecture,
        StaffInvite,
        Student,
        db,
        iso_utc,
        utcnow,
    )
    from security import (
        QR_ROTATION_SECONDS,
        ROTATION_SECONDS,
        generate_checkin_code,
        generate_token,
        validate_checkin_code,
        validate_token,
    )

logging.basicConfig(level=os.getenv("SMARTATTEND_LOG_LEVEL", "INFO"))
logger = logging.getLogger("smartattend")
load_dotenv(Path(__file__).with_name(".env"))

csrf = CSRFProtect()
_code_attempts = defaultdict(deque)
_code_attempts_lock = threading.Lock()
_login_attempts = defaultdict(deque)
_login_attempts_lock = threading.Lock()
LOGIN_LIMIT = 3
LOGIN_IP_LIMIT = 20
LOGIN_WINDOW_SECONDS = 60
LOGIN_LIMIT_MESSAGE = "Too many sign-in attempts. Wait a minute and try again."


def create_app():
    app = Flask(__name__, instance_relative_config=True)
    instance_dir = Path(app.instance_path)
    instance_dir.mkdir(parents=True, exist_ok=True)

    secret_key = os.getenv("SMARTATTEND_SECRET_KEY")
    if not secret_key:
        if os.getenv("SMARTATTEND_COOKIE_SECURE", "0").lower() in {"1", "true", "yes"}:
            raise RuntimeError(
                "SMARTATTEND_SECRET_KEY must be set when SMARTATTEND_COOKIE_SECURE=1 (production). "
                "Without it every restart would sign everyone out and change the check-in codes."
            )
        secret_key = secrets.token_urlsafe(48)
        logger.warning(
            "SMARTATTEND_SECRET_KEY is unset; using a temporary key. Set a persistent, random key before deployment."
        )

    default_db = instance_dir / "smartattend.sqlite3"
    database_path = Path(os.getenv("SMARTATTEND_DB_PATH", str(default_db))).expanduser().resolve()
    database_path.parent.mkdir(parents=True, exist_ok=True)

    app.config.update(
        SECRET_KEY=secret_key,
        QR_HMAC_SECRET=os.getenv("SMARTATTEND_QR_SECRET", secret_key),
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{database_path.as_posix()}",
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"connect_args": {"check_same_thread": False, "timeout": 15}},
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,
        WTF_CSRF_TIME_LIMIT=3600,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.getenv("SMARTATTEND_COOKIE_SECURE", "0").lower() in {"1", "true", "yes"},
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        DOCTOR_PASSWORD=os.getenv("SMARTATTEND_DOCTOR_PASSWORD"),
        ALLOWED_EMAIL_DOMAINS=[
            domain.strip().lower().lstrip("@")
            for domain in os.getenv("SMARTATTEND_ALLOWED_EMAIL_DOMAINS", "").split(",")
            if domain.strip()
        ],
    )

    # Behind a host's proxy (Fly.io) the real client address and https come in headers.
    if os.getenv("SMARTATTEND_BEHIND_PROXY", "0") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

    db.init_app(app)
    csrf.init_app(app)

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(self), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; connect-src 'self'; "
            "media-src 'self' blob:; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
        )
        if app.config["SESSION_COOKIE_SECURE"] and request.is_secure:
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.errorhandler(CSRFError)
    def csrf_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error="csrf_failed", message="Refresh the page and try again."), 400
        flash("Your session expired. Please try again.", "error")
        return redirect(url_for("index"))

    @app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/"):
            return jsonify(error="not_found"), 404
        return render_template("index.html"), 404

    return app


app = create_app()


@app.before_request
def _force_password_change():
    """Doctors with a starter password can only change it (or sign out) until they do."""
    if session.get("role") != "doctor" or not session.get("doctor_pk"):
        return None
    if request.endpoint in {"static", "change_password", "logout", "healthz"}:
        return None
    doctor = db.session.get(DoctorAccount, session["doctor_pk"])
    if doctor is None or doctor.disabled:
        session.clear()
        if request.path.startswith("/api/"):
            return jsonify(error="unauthorized"), 401
        flash("This account is not active. Ask the administrator.", "error")
        return redirect(url_for("doctor_page"))
    if doctor.must_change_password:
        if request.path.startswith("/api/"):
            return jsonify(error="password_change_required", message="Change your starter password first."), 403
        return redirect(url_for("change_password"))
    return None


def _role_required(role):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            authorized = session.get("role") == role
            if authorized and role == "doctor" and session.get("doctor_pk"):
                # A doctor account that was deleted must not keep a live session.
                account = db.session.get(DoctorAccount, session.get("doctor_pk"))
                authorized = account is not None and not account.disabled
            if authorized and role == "student":
                student = db.session.get(Student, session.get("student_pk"))
                authorized = bool(
                    student and _approved_student(student.student_id, student.email)
                )
            if not authorized:
                if request.path.startswith("/api/"):
                    return jsonify(error="unauthorized"), 401
                flash("Sign in to continue.", "error")
                return redirect(url_for("student_page" if role == "student" else "doctor_page"))
            return view(*args, **kwargs)

        return wrapped

    return decorator


def _attendance_row(student, attendance):
    return {
        "student_id": student.student_id,
        "student_name": student.full_name,
        "email": student.email,
        "status": "Present" if attendance else "Absent",
        "checked_at": iso_utc(attendance.checked_at) if attendance else None,
        "method": attendance.method if attendance else None,
    }


def _approved_student(student_id, email):
    return ApprovedStudent.query.filter_by(
        student_id=student_id,
        email=email,
    ).first()


def _email_hint():
    """Placeholder address for the sign-in and registration forms."""
    domains = app.config["ALLOWED_EMAIL_DOMAINS"]
    return f"name@{domains[0]}" if domains else "name@university.edu"


def _email_domain_allowed(email):
    """Check an address against the configured university domains."""
    allowed = app.config["ALLOWED_EMAIL_DOMAINS"]
    if not allowed:
        return True
    domain = str(email or "").rsplit("@", 1)[-1].strip().lower()
    return any(domain == item or domain.endswith("." + item) for item in allowed)


def _login_keys(identifier):
    """Rate-limit one account and, more loosely, one network address."""
    remote = request.remote_addr or "unknown"
    return [f"account:{identifier}", f"ip:{remote}"]


def _is_login_rate_limited(keys, record_failure=False):
    now = time.monotonic()
    limited = False
    with _login_attempts_lock:
        for key in keys:
            attempts = _login_attempts[key]
            while attempts and now - attempts[0] > LOGIN_WINDOW_SECONDS:
                attempts.popleft()
            limit = LOGIN_IP_LIMIT if key.startswith("ip:") else LOGIN_LIMIT
            if len(attempts) >= limit:
                limited = True
            elif record_failure:
                attempts.append(now)
            if not attempts:
                _login_attempts.pop(key, None)
    return limited


def _clear_login_attempts(keys):
    with _login_attempts_lock:
        for key in keys:
            _login_attempts.pop(key, None)


def _invite_hash(code):
    return hashlib.sha256(str(code or "").strip().encode("utf-8")).hexdigest()


def _unused_invite(code):
    if not code:
        return None
    invite = StaffInvite.query.filter_by(code_hash=_invite_hash(code)).first()
    if not invite or invite.used_at is not None:
        return None
    return invite


def _create_invite(note=""):
    """Create one single-use registration code and return it in clear text."""
    code = secrets.token_urlsafe(9)
    db.session.add(StaffInvite(code_hash=_invite_hash(code), note=str(note or "")[:120]))
    db.session.commit()
    return code


def _doctor_name(doctor_id):
    if not doctor_id:
        return "Staff"
    doctor = db.session.get(DoctorAccount, doctor_id)
    return doctor.full_name if doctor else "Staff"


def _is_staff_session():
    """A staff-password session (no doctor account) is the administrator."""
    return session.get("role") == "doctor" and not session.get("doctor_pk")


def _can_manage_lecture(lecture):
    """Staff see every lecture. A doctor account sees only the lectures it started."""
    if _is_staff_session():
        return True
    return lecture.doctor_id is not None and lecture.doctor_id == session.get("doctor_pk")


def _staff_required(view):
    """Administrator-only pages: the roster and the bus list."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not _is_staff_session():
            if request.path.startswith("/api/"):
                return jsonify(error="forbidden", message="Only the administrator can do this."), 403
            flash("Only the administrator can do that.", "error")
            return redirect(url_for("doctor_page"))
        return view(*args, **kwargs)
    return wrapped


def _lecture_or_error(lecture_id):
    """Return (lecture, None), or (None, error response) when missing or not yours."""
    lecture = db.session.get(Lecture, lecture_id)
    # A lecture that belongs to someone else looks the same as a missing one.
    if not lecture or not _can_manage_lecture(lecture):
        return None, (jsonify(error="not_found"), 404)
    return lecture, None


def _lecture_roster(lecture):
    pairs = (
        db.session.query(Student, Attendance)
        .join(
            ApprovedStudent,
            (ApprovedStudent.student_id == Student.student_id)
            & (ApprovedStudent.email == Student.email),
        )
        .outerjoin(
            Attendance,
            (Attendance.student_id == Student.id) & (Attendance.lecture_id == lecture.id),
        )
        .order_by(Student.full_name.asc())
        .all()
    )
    return [_attendance_row(student, attendance) for student, attendance in pairs]


def _lecture_summary(lecture):
    present = Attendance.query.filter_by(lecture_id=lecture.id).count()
    registered = (
        db.session.query(Student.id)
        .join(
            ApprovedStudent,
            (ApprovedStudent.student_id == Student.student_id)
            & (ApprovedStudent.email == Student.email),
        )
        .count()
    )
    return {
        "id": lecture.id,
        "title": lecture.title,
        "course_code": lecture.course_code,
        "duration_minutes": lecture.duration_minutes,
        "started_at": iso_utc(lecture.started_at),
        "ends_at": iso_utc(lecture.ends_at),
        "status": lecture.status,
        "doctor_id": lecture.doctor_id,
        "started_by": _doctor_name(lecture.doctor_id),
        "can_manage": _can_manage_lecture(lecture),
        "present_count": present,
        "student_count": registered,
    }


def _qr_png_for_payload(payload_text):
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=16, border=4)
    qr.add_data(payload_text)
    qr.make(fit=True)
    image = qr.make_image(fill_color="#000000", back_color="#ffffff")
    output = BytesIO()
    image.save(output, format="PNG")
    output.seek(0)
    return output


def _is_code_rate_limited(student_id, lecture_id, record_failure=False):
    key = (student_id, lecture_id)
    now = time.monotonic()
    with _code_attempts_lock:
        attempts = _code_attempts[key]
        while attempts and now - attempts[0] > 60:
            attempts.popleft()
        limited = len(attempts) >= 5
        if record_failure and not limited:
            attempts.append(now)
        if not attempts:
            _code_attempts.pop(key, None)
        return limited


def _clear_code_attempts(student_id, lecture_id):
    with _code_attempts_lock:
        _code_attempts.pop((student_id, lecture_id), None)


def _record_attendance(student_id, data):
    if not isinstance(data, dict):
        return {"ok": False, "message": "The attendance code is not valid."}
    method = data.get("method", "qr")
    if method == "code":
        try:
            lecture_id = int(data.get("lecture_id", 0))
        except (TypeError, ValueError, OverflowError):
            lecture_id = 0
        if not lecture_id:
            return {"ok": False, "message": "Choose a lecture and enter its current code."}
        if _is_code_rate_limited(student_id, lecture_id):
            return {"ok": False, "message": "Too many incorrect codes. Wait one minute and try again."}
        if not validate_checkin_code(data.get("code"), lecture_id, app.config["QR_HMAC_SECRET"]):
            _is_code_rate_limited(student_id, lecture_id, record_failure=True)
            return {"ok": False, "message": "That code is incorrect or expired. Check the lecturer's display."}
        _clear_code_attempts(student_id, lecture_id)
    else:
        if method != "qr":
            return {"ok": False, "message": "Choose a valid attendance method."}
        payload = data.get("payload")
        try:
            lecture_id = int(payload.get("l")) if isinstance(payload, dict) else 0
        except (TypeError, ValueError, OverflowError):
            lecture_id = 0
        if not lecture_id or not validate_token(payload, lecture_id, app.config["QR_HMAC_SECRET"]):
            return {"ok": False, "message": "That QR code has expired or is invalid."}

    lecture = db.session.get(Lecture, lecture_id)
    if not lecture:
        return {"ok": False, "message": "This lecture could not be found."}
    student = db.session.get(Student, student_id)
    if not student or not _approved_student(student.student_id, student.email):
        return {"ok": False, "message": "Your student account is not on the approved roster."}
    if lecture.status != "active" or lecture.ends_at <= utcnow():
        if lecture.status == "active":
            lecture.status = "ended"
            db.session.commit()
        return {"ok": False, "message": "Check-in for this lecture is closed."}

    existing = Attendance.query.filter_by(lecture_id=lecture.id, student_id=student_id).first()
    if existing:
        return {
            "ok": True,
            "already_present": True,
            "message": "You are already marked present for this lecture.",
            "lecture_id": lecture.id,
        }

    attendance = Attendance(lecture_id=lecture.id, student_id=student_id, method=method)
    db.session.add(attendance)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing = Attendance.query.filter_by(lecture_id=lecture.id, student_id=student_id).first()
        if not existing:
            return {"ok": False, "message": "Could not save attendance. Please try again."}
        attendance = existing

    row = _attendance_row(student, attendance)
    return {
        "ok": True,
        "already_present": False,
        "message": f"Attendance confirmed for {lecture.title}.",
        "lecture_id": lecture.id,
        "row": row,
    }


@app.get("/")
def index():
    if session.get("role") == "student":
        return redirect(url_for("student_page"))
    if session.get("role") == "doctor":
        return redirect(url_for("doctor_page"))
    return render_template("index.html")


@app.get("/student")
def student_page():
    student = db.session.get(Student, session.get("student_pk")) if session.get("role") == "student" else None
    if student and not _approved_student(student.student_id, student.email):
        session.clear()
        flash("Student access requires an approved university roster entry.", "error")
        student = None
    return render_template(
        "student.html",
        student=student,
        roster_configured=ApprovedStudent.query.count() > 0,
        email_hint=_email_hint(),
    )


@app.get("/doctor")
def doctor_page():
    doctor_account = None
    if session.get("role") == "doctor" and session.get("doctor_pk"):
        doctor_account = db.session.get(DoctorAccount, session["doctor_pk"])
    return render_template(
        "doctor.html",
        doctor_authenticated=session.get("role") == "doctor",
        doctor_configured=bool(app.config["DOCTOR_PASSWORD"]),
        registration_open=StaffInvite.query.filter(StaffInvite.used_at.is_(None)).count() > 0,
        email_hint=_email_hint(),
        qr_rotation_seconds=QR_ROTATION_SECONDS,
        code_rotation_seconds=ROTATION_SECONDS,
        doctor_account=doctor_account,
        is_staff=_is_staff_session(),
        managed_doctors=_managed_doctors() if _is_staff_session() else [],
        new_credentials=session.pop("new_credentials", None) if _is_staff_session() else None,
        approved_student_count=ApprovedStudent.query.count(),
        doctor_assignments=(
            DoctorAssignment.query.order_by(DoctorAssignment.doctor_name.asc()).all()
            if _is_staff_session()
            else []
        ),
    )


def _managed_doctors():
    counts = dict(
        db.session.query(Lecture.doctor_id, db.func.count(Lecture.id))
        .filter(Lecture.doctor_id.isnot(None))
        .group_by(Lecture.doctor_id)
        .all()
    )
    doctors = DoctorAccount.query.order_by(DoctorAccount.full_name.asc()).all()
    return [
        {
            "id": d.id,
            "full_name": d.full_name,
            "subject": d.subject,
            "course_code": d.course_code,
            "email": d.email,
            "disabled": d.disabled,
            "must_change_password": d.must_change_password,
            "lecture_count": counts.get(d.id, 0),
        }
        for d in doctors
    ]


def _starter_password():
    return secrets.token_urlsafe(12)


def _show_once(doctor, password, action):
    """Keep a starter password for exactly one render of the admin page."""
    session["new_credentials"] = {
        "full_name": doctor.full_name,
        "email": doctor.email,
        "password": password,
        "action": action,
    }


@app.post("/doctor/admin/doctors")
@_role_required("doctor")
@_staff_required
def admin_create_doctor():
    full_name = request.form.get("full_name", "").strip()
    subject = request.form.get("subject", "").strip()
    course_code = request.form.get("course_code", "").strip().upper()
    email = request.form.get("email", "").strip().lower()
    bus = request.form.get("bus", "").strip()
    if (
        not full_name or len(full_name) > 120
        or not subject or len(subject) > 120
        or not course_code or len(course_code) > 32
        or len(bus) > 80
    ):
        flash("Enter the doctor's name, subject and course code.", "error")
    elif len(email) > 254 or "@" not in email or not _email_domain_allowed(email):
        flash("Enter a valid university email address.", "error")
    elif DoctorAccount.query.filter_by(email=email).first():
        flash("A doctor with that email already exists.", "error")
    else:
        password = _starter_password()
        doctor = DoctorAccount(
            full_name=full_name, subject=subject, course_code=course_code,
            email=email, must_change_password=True,
        )
        doctor.set_password(password)
        db.session.add(doctor)
        if bus:
            db.session.add(DoctorAssignment(doctor_name=full_name, bus=bus))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash("A doctor with that email already exists.", "error")
            return redirect(url_for("doctor_page"))
        logger.info("Staff created doctor account %s", doctor.id)
        _show_once(doctor, password, "created")
    return redirect(url_for("doctor_page") + "#doctor-accounts")


@app.post("/doctor/admin/doctors/<int:doctor_id>/reset-password")
@_role_required("doctor")
@_staff_required
def admin_reset_doctor_password(doctor_id):
    doctor = db.session.get(DoctorAccount, doctor_id)
    if not doctor:
        flash("That doctor no longer exists.", "error")
    else:
        password = _starter_password()
        doctor.set_password(password)
        doctor.must_change_password = True
        db.session.commit()
        logger.info("Staff reset the password of doctor account %s", doctor.id)
        _show_once(doctor, password, "reset")
    return redirect(url_for("doctor_page") + "#doctor-accounts")


@app.post("/doctor/admin/doctors/<int:doctor_id>/toggle-disabled")
@_role_required("doctor")
@_staff_required
def admin_toggle_doctor(doctor_id):
    doctor = db.session.get(DoctorAccount, doctor_id)
    if not doctor:
        flash("That doctor no longer exists.", "error")
    else:
        doctor.disabled = not doctor.disabled
        db.session.commit()
        logger.info("Staff set doctor account %s disabled=%s", doctor.id, doctor.disabled)
        flash(f"{doctor.full_name} is now {'disabled' if doctor.disabled else 'enabled'}.", "success")
    return redirect(url_for("doctor_page") + "#doctor-accounts")


@app.post("/doctor/admin/doctors/<int:doctor_id>/delete")
@_role_required("doctor")
@_staff_required
def admin_delete_doctor(doctor_id):
    doctor = db.session.get(DoctorAccount, doctor_id)
    if not doctor:
        flash("That doctor no longer exists.", "error")
    else:
        name = doctor.full_name
        # Keep the doctor's lectures and attendance records; they become administrator-only.
        Lecture.query.filter_by(doctor_id=doctor.id).update({"doctor_id": None})
        db.session.delete(doctor)
        db.session.commit()
        logger.info("Staff deleted doctor account %s", doctor_id)
        flash(f"{name} was deleted. Their past lectures are kept and only the administrator can see them.", "success")
    return redirect(url_for("doctor_page") + "#doctor-accounts")


@app.post("/doctor/bus-list")
@_role_required("doctor")
@_staff_required
def save_doctor_assignment():
    doctor_name = request.form.get("doctor_name", "").strip()
    bus = request.form.get("bus", "").strip()
    if not doctor_name or len(doctor_name) > 120 or not bus or len(bus) > 80:
        flash("Enter a doctor name and bus.", "error")
        return redirect(url_for("doctor_page"))

    assignment = next(
        (
            item
            for item in DoctorAssignment.query.all()
            if item.doctor_name.casefold() == doctor_name.casefold()
        ),
        None,
    )
    if assignment:
        assignment.doctor_name = doctor_name
        assignment.bus = bus
        flash("Doctor and bus details updated.", "success")
    else:
        db.session.add(DoctorAssignment(doctor_name=doctor_name, bus=bus))
        flash("Doctor added to the bus list.", "success")
    db.session.commit()
    return redirect(url_for("doctor_page"))


@app.get("/doctor/student-roster-template.xlsx")
@_role_required("doctor")
@_staff_required
def download_student_roster_template():
    workbook = create_student_roster_template()
    return send_file(
        workbook,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="approved-student-roster-template.xlsx",
    )


@app.post("/doctor/student-roster/import")
@_role_required("doctor")
@_staff_required
def import_approved_students():
    if request.content_length and request.content_length > 5 * 1024 * 1024:
        flash("The student roster file must be smaller than 5 MB.", "error")
        return redirect(url_for("doctor_page"))

    upload = request.files.get("workbook")
    if not upload or not upload.filename:
        flash("Choose a student roster spreadsheet.", "error")
        return redirect(url_for("doctor_page"))
    if not upload.filename.lower().endswith(".xlsx"):
        flash("Upload an .xlsx file using the student roster template.", "error")
        return redirect(url_for("doctor_page"))

    workbook = None
    roster = []
    problem = None
    student_ids = set()
    emails = set()
    try:
        workbook = load_workbook(upload, read_only=True, data_only=True)
        sheet = workbook.active
        header = [str(cell.value or "").strip().casefold() for cell in sheet[1]]
        student_id_column = header.index("student id")
        name_column = header.index("student name")
        email_column = header.index("email")

        if sheet.max_row and sheet.max_row > 5001:
            problem = "A roster can contain up to 5,000 students."
        else:
            for row_number, cells in enumerate(sheet.iter_rows(min_row=2), start=2):
                student_id_cell = cells[student_id_column] if student_id_column < len(cells) else None
                name_cell = cells[name_column] if name_column < len(cells) else None
                email_cell = cells[email_column] if email_column < len(cells) else None
                student_id_value = student_id_cell.value if student_id_cell else None
                name_value = name_cell.value if name_cell else None
                email_value = email_cell.value if email_cell else None

                if student_id_value is None and name_value is None and email_value is None:
                    continue

                if isinstance(student_id_value, (int, float)) and not isinstance(student_id_value, bool):
                    number_format = student_id_cell.number_format or ""
                    if isinstance(student_id_value, float) and student_id_value.is_integer():
                        student_id_value = int(student_id_value)
                    student_id_value = str(student_id_value)
                    if re.fullmatch(r"0+", number_format):
                        student_id_value = student_id_value.zfill(len(number_format))

                student_id = str(student_id_value or "").strip().upper()
                full_name = str(name_value or "").strip()
                email = str(email_value or "").strip().lower()
                if (
                    not student_id or len(student_id) > 40
                    or not full_name or len(full_name) > 120
                    or len(email) > 254 or "@" not in email
                ):
                    problem = f"Check row {row_number}: enter a student ID, full name, and email."
                    break
                if student_id in student_ids or email in emails:
                    problem = f"The student ID or email in row {row_number} appears more than once."
                    break

                student_ids.add(student_id)
                emails.add(email)
                roster.append((student_id, full_name, email))
    except (BadZipFile, InvalidFileException, ValueError, IndexError, OSError):
        problem = "Could not read that spreadsheet. Download and use the approved roster template."
    finally:
        if workbook:
            workbook.close()

    if problem:
        flash(problem, "error")
        return redirect(url_for("doctor_page"))
    if not roster:
        flash("The roster spreadsheet has no student rows.", "error")
        return redirect(url_for("doctor_page"))

    taken_emails = {row.email: row.student_id for row in Student.query.all()}
    for student_id, full_name, _email in roster:
        account = Student.query.filter_by(student_id=student_id).first()
        if not account:
            continue
        account.full_name = full_name
        # A changed email in the new roster must not lock out a registered student.
        if account.email != _email and taken_emails.get(_email) in (None, student_id):
            taken_emails.pop(account.email, None)
            account.email = _email
            taken_emails[_email] = student_id
    logger.info("Approved roster replaced with %s rows by staff session", len(roster))

    ApprovedStudent.query.delete(synchronize_session=False)
    db.session.add_all(
        ApprovedStudent(student_id=student_id, full_name=full_name, email=email)
        for student_id, full_name, email in roster
    )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("The roster could not be imported. Check for duplicate student IDs or emails.", "error")
        return redirect(url_for("doctor_page"))

    flash(f"Approved roster replaced with {len(roster)} students.", "success")
    return redirect(url_for("doctor_page"))


@app.post("/doctor/bus-list/import")
@_role_required("doctor")
@_staff_required
def import_doctor_assignments():
    if request.content_length and request.content_length > 5 * 1024 * 1024:
        flash("The spreadsheet must be smaller than 5 MB.", "error")
        return redirect(url_for("doctor_page"))

    upload = request.files.get("workbook")
    if not upload or not upload.filename:
        flash("Choose an Excel file to import.", "error")
        return redirect(url_for("doctor_page"))
    if not upload.filename.lower().endswith(".xlsx"):
        flash("Upload an .xlsx file with Doctor name and Bus columns.", "error")
        return redirect(url_for("doctor_page"))
    workbook = None
    imported = []
    problem = None
    try:
        workbook = load_workbook(upload, read_only=True, data_only=True)
        sheet = workbook.active
        header = [str(cell.value or "").strip().casefold() for cell in sheet[1]]
        name_column = header.index("doctor name")
        bus_column = header.index("bus")
        if sheet.max_row and sheet.max_row > 1001:
            problem = "A spreadsheet can contain up to 1,000 doctors."
        else:
            for row_number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
                name_value = row[name_column] if name_column < len(row) else None
                bus_value = row[bus_column] if bus_column < len(row) else None
                if name_value is None and bus_value is None:
                    continue
                doctor_name = "" if name_value is None else str(name_value).strip()
                bus = "" if bus_value is None else str(bus_value).strip()
                if not doctor_name or not bus or len(doctor_name) > 120 or len(bus) > 80:
                    problem = f"Check row {row_number}: each doctor needs a name and bus."
                    break
                imported.append((doctor_name, bus))
    except (BadZipFile, InvalidFileException, ValueError, IndexError, OSError):
        problem = "Could not read that spreadsheet. Use the provided Excel template."
    finally:
        if workbook:
            workbook.close()

    if problem:
        flash(problem, "error")
        return redirect(url_for("doctor_page"))

    if not imported:
        flash("The spreadsheet does not contain any doctor rows.", "error")
        return redirect(url_for("doctor_page"))

    assignments = DoctorAssignment.query.all()
    by_name = {item.doctor_name.casefold(): item for item in assignments}
    for doctor_name, bus in imported:
        assignment = by_name.get(doctor_name.casefold())
        if assignment:
            assignment.doctor_name = doctor_name
            assignment.bus = bus
        else:
            assignment = DoctorAssignment(doctor_name=doctor_name, bus=bus)
            db.session.add(assignment)
            by_name[doctor_name.casefold()] = assignment
    db.session.commit()
    flash(f"Imported {len(imported)} doctor row(s).", "success")
    return redirect(url_for("doctor_page"))


@app.post("/doctor/bus-list/<int:assignment_id>/delete")
@_role_required("doctor")
@_staff_required
def delete_doctor_assignment(assignment_id):
    assignment = db.session.get(DoctorAssignment, assignment_id)
    if assignment:
        db.session.delete(assignment)
        db.session.commit()
        flash("Doctor removed from the bus list.", "success")
    return redirect(url_for("doctor_page"))


@app.get("/doctor/bus-list.xlsx")
@_role_required("doctor")
@_staff_required
def export_doctor_assignments():
    assignments = DoctorAssignment.query.order_by(DoctorAssignment.doctor_name.asc()).all()
    workbook = create_doctor_bus_workbook(assignments)
    return send_file(
        workbook,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="doctor-bus-list.xlsx",
    )


@app.get("/doctor/bus-list-template.xlsx")
@_role_required("doctor")
@_staff_required
def download_doctor_assignment_template():
    workbook = create_doctor_bus_workbook([])
    return send_file(
        workbook,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        as_attachment=True,
        download_name="doctor-bus-template.xlsx",
    )


@app.post("/student/register")
def student_register():
    student_id = request.form.get("student_id", "").strip().upper()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not student_id or len(student_id) > 40:
        flash("Enter a valid student ID.", "error")
        return redirect(url_for("student_page"))
    if len(email) > 254 or "@" not in email:
        flash("Enter a valid university email address.", "error")
        return redirect(url_for("student_page"))
    if len(password) < 10 or len(password) > 256:
        flash("Use a password between 10 and 256 characters.", "error")
        return redirect(url_for("student_page"))
    if not _email_domain_allowed(email):
        flash("Register with your university email address.", "error")
        return redirect(url_for("student_page"))
    approved = _approved_student(student_id, email)
    existing = Student.query.filter(
        (Student.student_id == student_id) | (Student.email == email)
    ).first()
    if not approved or existing:
        if ApprovedStudent.query.count() == 0:
            flash("Student registration is waiting for the administrator to import the official roster.", "error")
        else:
            flash(
                "Those details cannot be registered. Sign in if you already have an account, or contact the administrator.",
                "error",
            )
        return redirect(url_for("student_page"))

    student = Student(
        student_id=approved.student_id,
        full_name=approved.full_name,
        email=approved.email,
    )
    student.set_password(password)
    db.session.add(student)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("That student ID or email is already registered. Try signing in.", "error")
        return redirect(url_for("student_page"))
    session.clear()
    session["role"] = "student"
    session["student_pk"] = student.id
    session.permanent = True
    return redirect(url_for("student_page"))


@app.post("/student/login")
def student_login():
    identifier = request.form.get("identifier", "").strip()
    password = request.form.get("password", "")
    keys = _login_keys(identifier.lower())
    if _is_login_rate_limited(keys):
        flash(LOGIN_LIMIT_MESSAGE, "error")
        return redirect(url_for("student_page"))
    student = Student.query.filter(
        (Student.email == identifier.lower()) | (Student.student_id == identifier.upper())
    ).first()
    if (
        not student
        or not _approved_student(student.student_id, student.email)
        or not student.check_password(password)
    ):
        _is_login_rate_limited(keys, record_failure=True)
        flash("Student ID/email or password is incorrect.", "error")
        return redirect(url_for("student_page"))
    _clear_login_attempts(keys)
    session.clear()
    session["role"] = "student"
    session["student_pk"] = student.id
    session.permanent = True
    return redirect(url_for("student_page"))


@app.post("/doctor/register")
def doctor_register():
    full_name = request.form.get("full_name", "").strip()
    subject = request.form.get("subject", "").strip()
    bus = request.form.get("bus", "").strip()
    course_code = request.form.get("course_code", "").strip().upper()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    access_code = request.form.get("access_code", "")
    keys = _login_keys(email or "registration")
    if _is_login_rate_limited(keys):
        flash(LOGIN_LIMIT_MESSAGE, "error")
        return redirect(url_for("doctor_page"))
    invite = _unused_invite(access_code)
    if not invite:
        _is_login_rate_limited(keys, record_failure=True)
        flash("That registration code is not valid or has already been used. Ask the administrator for a new one.", "error")
        return redirect(url_for("doctor_page"))
    if (
        not full_name or len(full_name) > 120
        or not subject or len(subject) > 120
        or not bus or len(bus) > 80
        or not course_code or len(course_code) > 32
    ):
        flash("Enter the doctor's name, subject, course code, and bus.", "error")
        return redirect(url_for("doctor_page"))
    if len(email) > 254 or "@" not in email:
        flash("Enter a valid email address.", "error")
        return redirect(url_for("doctor_page"))
    if not _email_domain_allowed(email):
        flash("Register with your university email address.", "error")
        return redirect(url_for("doctor_page"))
    if len(password) < 10 or len(password) > 256:
        flash("Use a password between 10 and 256 characters.", "error")
        return redirect(url_for("doctor_page"))
    if DoctorAccount.query.filter_by(email=email).first():
        flash("That email is already registered. Sign in with it instead.", "error")
        return redirect(url_for("doctor_page"))

    doctor = DoctorAccount(full_name=full_name, subject=subject, course_code=course_code, email=email)
    doctor.set_password(password)
    db.session.add(doctor)
    assignment = next(
        (
            item
            for item in DoctorAssignment.query.all()
            if item.doctor_name.casefold() == full_name.casefold()
        ),
        None,
    )
    if assignment:
        assignment.doctor_name = full_name
        assignment.bus = bus
    else:
        db.session.add(DoctorAssignment(doctor_name=full_name, bus=bus))
    invite.used_at = utcnow()
    invite.used_email = doctor.email
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("That email is already registered. Sign in with it instead.", "error")
        return redirect(url_for("doctor_page"))

    _clear_login_attempts(keys)
    session.clear()
    session["role"] = "doctor"
    session["doctor_pk"] = doctor.id
    session.permanent = True
    return redirect(url_for("doctor_page"))


@app.post("/doctor/login")
def doctor_login():
    configured_password = app.config["DOCTOR_PASSWORD"]
    email = request.form.get("email", "").strip().lower()
    supplied_password = request.form.get("password", "")
    keys = _login_keys(email or "staff")
    if _is_login_rate_limited(keys):
        flash(LOGIN_LIMIT_MESSAGE, "error")
        return redirect(url_for("doctor_page"))

    if email:
        doctor = DoctorAccount.query.filter_by(email=email).first()
        if not doctor or doctor.disabled or not doctor.check_password(supplied_password):
            _is_login_rate_limited(keys, record_failure=True)
            flash("The email or password is incorrect.", "error")
            return redirect(url_for("doctor_page"))
    else:
        if not configured_password or not hmac.compare_digest(
            supplied_password.encode("utf-8"), configured_password.encode("utf-8")
        ):
            _is_login_rate_limited(keys, record_failure=True)
            flash("Enter your email and password, or use the staff password with email left blank.", "error")
            return redirect(url_for("doctor_page"))
        doctor = None
        logger.info("Staff-password sign-in from %s", request.remote_addr)

    _clear_login_attempts(keys)
    session.clear()
    session["role"] = "doctor"
    if doctor:
        session["doctor_pk"] = doctor.id
    session.permanent = True
    return redirect(url_for("doctor_page"))


@app.route("/doctor/change-password", methods=["GET", "POST"])
@_role_required("doctor")
def change_password():
    doctor = db.session.get(DoctorAccount, session.get("doctor_pk")) if session.get("doctor_pk") else None
    if not doctor:
        flash("The staff password is changed in the server settings, not here.", "error")
        return redirect(url_for("doctor_page"))
    if request.method == "POST":
        keys = _login_keys(f"change:{doctor.id}")
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if _is_login_rate_limited(keys):
            flash(LOGIN_LIMIT_MESSAGE, "error")
        elif not doctor.check_password(current):
            _is_login_rate_limited(keys, record_failure=True)
            flash("Your current password is incorrect.", "error")
        elif len(new) < 10 or len(new) > 256:
            flash("Use a new password between 10 and 256 characters.", "error")
        elif new != confirm:
            flash("The two new passwords do not match.", "error")
        elif new == current:
            flash("Choose a password different from the starter password.", "error")
        else:
            doctor.set_password(new)
            doctor.must_change_password = False
            db.session.commit()
            _clear_login_attempts(keys)
            flash("Password changed.", "success")
            return redirect(url_for("doctor_page"))
        return redirect(url_for("change_password"))
    return render_template("change_password.html", doctor_account=doctor, forced=doctor.must_change_password)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.get("/api/lectures")
@_role_required("doctor")
def api_lectures():
    query = Lecture.query
    if not _is_staff_session():
        query = query.filter(Lecture.doctor_id == session.get("doctor_pk"))
    lectures = query.order_by(Lecture.started_at.desc()).limit(100).all()
    now = utcnow()
    for lecture in lectures:
        if lecture.status == "active" and lecture.ends_at <= now:
            lecture.status = "ended"
    db.session.commit()
    return jsonify(lectures=[_lecture_summary(lecture) for lecture in lectures])


@app.get("/api/active-lectures")
@_role_required("student")
def api_active_lectures():
    now = utcnow()
    lectures = Lecture.query.filter(
        Lecture.status == "active", Lecture.ends_at > now
    ).order_by(Lecture.started_at.desc()).all()
    return jsonify(
        lectures=[
            {
                "id": lecture.id,
                "title": lecture.title,
                "course_code": lecture.course_code,
                "ends_at": iso_utc(lecture.ends_at),
            }
            for lecture in lectures
        ]
    )


@app.post("/api/lectures")
@_role_required("doctor")
def api_create_lecture():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="invalid_fields", message="Send the lecture details as a JSON object."), 400
    title = str(data.get("title", "")).strip()
    doctor = db.session.get(DoctorAccount, session.get("doctor_pk")) if session.get("doctor_pk") else None
    # A doctor's lectures always use that doctor's own course code.
    course_code = (doctor.course_code if doctor and doctor.course_code else str(data.get("course_code") or "")).strip().upper()
    try:
        duration = int(data.get("duration_minutes", 0))
    except (TypeError, ValueError, OverflowError):
        duration = 0
    if not title or len(title) > 140 or not course_code or len(course_code) > 32:
        return jsonify(error="invalid_fields", message="Add a lecture title and course code."), 400
    if duration < 1 or duration > 480:
        return jsonify(error="invalid_duration", message="Duration must be between 1 and 480 minutes."), 400

    now = utcnow()
    lecture = Lecture(
        title=title,
        course_code=course_code,
        doctor_id=session.get("doctor_pk"),
        duration_minutes=duration,
        started_at=now,
        ends_at=now + timedelta(minutes=duration),
        status="active",
    )
    db.session.add(lecture)
    db.session.commit()
    return jsonify(lecture=_lecture_summary(lecture)), 201


@app.post("/api/lectures/<int:lecture_id>/close")
@_role_required("doctor")
def api_close_lecture(lecture_id):
    lecture, error = _lecture_or_error(lecture_id)
    if error:
        return error
    if lecture.status == "active":
        lecture.status = "ended"
        lecture.ends_at = utcnow()
        db.session.commit()
    return jsonify(lecture=_lecture_summary(lecture))


@app.get("/api/lectures/<int:lecture_id>/attendance")
@_role_required("doctor")
def api_lecture_attendance(lecture_id):
    lecture, error = _lecture_or_error(lecture_id)
    if error:
        return error
    rows = _lecture_roster(lecture)
    return jsonify(lecture=_lecture_summary(lecture), attendance=rows)


@app.get("/api/lectures/<int:lecture_id>/qr.png")
@_role_required("doctor")
def api_lecture_qr(lecture_id):
    lecture, error = _lecture_or_error(lecture_id)
    if error:
        return error
    if lecture.status != "active" or lecture.ends_at <= utcnow():
        return jsonify(error="lecture_closed"), 410
    payload = generate_token(lecture.id, app.config["QR_HMAC_SECRET"])
    output = _qr_png_for_payload(payload)
    output.seek(0)
    response = make_response(send_file(output, mimetype="image/png", max_age=0))
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    return response


@app.get("/api/lectures/<int:lecture_id>/qr")
@_role_required("doctor")
def api_lecture_qr_bundle(lecture_id):
    lecture, error = _lecture_or_error(lecture_id)
    if error:
        return error
    if lecture.status != "active" or lecture.ends_at <= utcnow():
        return jsonify(error="lecture_closed"), 410
    now = time.time()
    payload_text = generate_token(lecture.id, app.config["QR_HMAC_SECRET"], timestamp=now)
    image = _qr_png_for_payload(payload_text)
    image_data = base64.b64encode(image.getvalue()).decode("ascii")
    response = jsonify(
        payload=json.loads(payload_text),
        image_data=f"data:image/png;base64,{image_data}",
        seconds_remaining=QR_ROTATION_SECONDS - (now % QR_ROTATION_SECONDS),
    )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.get("/api/lectures/<int:lecture_id>/payload")
@_role_required("doctor")
def api_lecture_payload(lecture_id):
    lecture, error = _lecture_or_error(lecture_id)
    if error:
        return error
    if lecture.status != "active" or lecture.ends_at <= utcnow():
        return jsonify(error="lecture_closed"), 410
    response = jsonify(payload=generate_token(lecture.id, app.config["QR_HMAC_SECRET"]))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/lectures/<int:lecture_id>/checkin-code")
@_role_required("doctor")
def api_lecture_checkin_code(lecture_id):
    lecture, error = _lecture_or_error(lecture_id)
    if error:
        return error
    if lecture.status != "active" or lecture.ends_at <= utcnow():
        return jsonify(error="lecture_closed"), 410
    now = time.time()
    response = jsonify(
        code=generate_checkin_code(lecture.id, app.config["QR_HMAC_SECRET"], timestamp=now),
        rotation_seconds=ROTATION_SECONDS,
        seconds_remaining=ROTATION_SECONDS - int(now % ROTATION_SECONDS),
    )
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.get("/api/lectures/<int:lecture_id>/export.xlsx")
@_role_required("doctor")
def api_export_lecture(lecture_id):
    lecture, error = _lecture_or_error(lecture_id)
    if error:
        return error
    workbook = create_attendance_workbook(lecture, _lecture_roster(lecture))
    filename = f"smartattend-{lecture.course_code}-{lecture.id}.xlsx"
    response = make_response(
        send_file(
            workbook,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=filename,
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/healthz")
def healthz():
    return jsonify(status="ok", service="smartattend")


@app.post("/api/check-in")
@_role_required("student")
def api_check_in():
    """Student check-in by QR payload or 6-digit code (was a Socket.IO event)."""
    result = _record_attendance(session.get("student_pk"), request.get_json(silent=True))
    return jsonify(result)


def _ensure_schema():
    """Add columns that newer versions need to an existing SQLite database."""
    doctor_columns = {column["name"] for column in sa_inspect(db.engine).get_columns("doctor_accounts")}
    if "course_code" not in doctor_columns:
        db.session.execute(sa_text("ALTER TABLE doctor_accounts ADD COLUMN course_code VARCHAR(32) NOT NULL DEFAULT ''"))
        db.session.commit()
    if "disabled" not in doctor_columns:
        db.session.execute(sa_text("ALTER TABLE doctor_accounts ADD COLUMN disabled BOOLEAN NOT NULL DEFAULT 0"))
        db.session.commit()
    if "must_change_password" not in doctor_columns:
        db.session.execute(sa_text("ALTER TABLE doctor_accounts ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT 0"))
        db.session.commit()
    columns = {column["name"] for column in sa_inspect(db.engine).get_columns("lectures")}
    if "doctor_id" not in columns:
        db.session.execute(
            sa_text("ALTER TABLE lectures ADD COLUMN doctor_id INTEGER REFERENCES doctor_accounts(id)")
        )
        db.session.commit()
        logger.info("Added lectures.doctor_id to the existing database")


with app.app_context():
    db.create_all()
    _ensure_schema()

# Lectures close themselves: every read compares ends_at with the clock, so no timer is needed.
with app.app_context():
    Lecture.query.filter(Lecture.status == "active", Lecture.ends_at <= utcnow()).update({"status": "ended"})
    db.session.commit()


if __name__ == "__main__":
    if "--create-invite" in sys.argv:
        position = sys.argv.index("--create-invite")
        note = " ".join(sys.argv[position + 1:])
        with app.app_context():
            print(_create_invite(note))
        raise SystemExit(0)
    host = os.getenv("SMARTATTEND_HOST", "127.0.0.1")
    port = int(os.getenv("SMARTATTEND_PORT", "5000"))
    app.run(host=host, port=port, debug=False, threaded=True)
