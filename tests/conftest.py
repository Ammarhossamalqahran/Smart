import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["SMARTATTEND_DB_PATH"] = str(Path(_tmp) / "test.sqlite3")
os.environ["SMARTATTEND_SECRET_KEY"] = "test-secret-not-real"
os.environ["SMARTATTEND_DOCTOR_PASSWORD"] = "staff-test-password-1"
os.environ["SMARTATTEND_ALLOWED_EMAIL_DOMAINS"] = ""
os.environ.pop("SMARTATTEND_COOKIE_SECURE", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from app import app as flask_app
from models import ApprovedStudent, Attendance, DoctorAccount, Lecture, Student, db, utcnow
from datetime import timedelta

flask_app.config["WTF_CSRF_ENABLED"] = False


@pytest.fixture()
def app():
    with flask_app.app_context():
        for model in (Attendance, Lecture, Student, ApprovedStudent, DoctorAccount):
            model.query.delete()
        db.session.commit()
    yield flask_app


def make_doctor(email, course, must_change=False, password="doctor-password-1"):
    d = DoctorAccount(full_name=f"Dr {course}", subject=f"Subject {course}", course_code=course,
                      email=email, must_change_password=must_change)
    d.set_password(password)
    db.session.add(d)
    db.session.commit()
    return d.id


def make_lecture(doctor_id, course):
    now = utcnow()
    l = Lecture(title=f"Lecture {course}", course_code=course, doctor_id=doctor_id,
                duration_minutes=60, started_at=now, ends_at=now + timedelta(minutes=60), status="active")
    db.session.add(l)
    db.session.commit()
    return l.id


def login_doctor(client, doctor_id):
    with client.session_transaction() as s:
        s.clear(); s["role"] = "doctor"; s["doctor_pk"] = doctor_id


def login_staff(client):
    with client.session_transaction() as s:
        s.clear(); s["role"] = "doctor"
