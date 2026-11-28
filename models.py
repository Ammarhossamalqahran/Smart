"""Database models for SmartAttend."""

from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, Index, UniqueConstraint
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


def utcnow():
    """Return a naive UTC timestamp (SQLite stores these consistently)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_utc(value):
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class Student(db.Model):
    __tablename__ = "students"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.String(40), nullable=False, unique=True, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    attendance_records = db.relationship(
        "Attendance", back_populates="student", cascade="all, delete-orphan"
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class ApprovedStudent(db.Model):
    __tablename__ = "approved_students"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.String(40), nullable=False, unique=True, index=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), nullable=False, unique=True, index=True)
    imported_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class DoctorAccount(db.Model):
    __tablename__ = "doctor_accounts"

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    subject = db.Column(db.String(120), nullable=False)
    # The doctor's own course code. Every lecture this doctor starts uses it.
    course_code = db.Column(db.String(32), nullable=False, default="", server_default="")
    email = db.Column(db.String(254), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    # Set for accounts created with a starter password. Cleared by /doctor/change-password.
    must_change_password = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    # A disabled doctor cannot sign in and any open session stops working.
    disabled = db.Column(db.Boolean, nullable=False, default=False, server_default="0")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Lecture(db.Model):
    __tablename__ = "lectures"
    __table_args__ = (
        CheckConstraint("duration_minutes >= 1 AND duration_minutes <= 480"),
        Index("ix_lectures_status_ends_at", "status", "ends_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(140), nullable=False)
    course_code = db.Column(db.String(32), nullable=False)
    doctor_id = db.Column(
        db.Integer,
        db.ForeignKey("doctor_accounts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    duration_minutes = db.Column(db.Integer, nullable=False)
    started_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    ends_at = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(16), nullable=False, default="active")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    attendance_records = db.relationship(
        "Attendance", back_populates="lecture", cascade="all, delete-orphan"
    )


class DoctorAssignment(db.Model):
    __tablename__ = "doctor_assignments"

    id = db.Column(db.Integer, primary_key=True)
    doctor_name = db.Column(db.String(120), nullable=False, index=True)
    bus = db.Column(db.String(80), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class Attendance(db.Model):
    __tablename__ = "attendance"
    __table_args__ = (
        UniqueConstraint("lecture_id", "student_id", name="uq_attendance_lecture_student"),
        Index("ix_attendance_lecture_checked_at", "lecture_id", "checked_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    lecture_id = db.Column(db.Integer, db.ForeignKey("lectures.id", ondelete="CASCADE"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False)
    checked_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    method = db.Column(db.String(16), nullable=False, default="qr")

    lecture = db.relationship("Lecture", back_populates="attendance_records")
    student = db.relationship("Student", back_populates="attendance_records")


class StaffInvite(db.Model):
    """A single-use code that lets one doctor create an account."""

    __tablename__ = "staff_invites"

    id = db.Column(db.Integer, primary_key=True)
    code_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    note = db.Column(db.String(120), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    used_at = db.Column(db.DateTime, nullable=True)
    used_email = db.Column(db.String(254), nullable=True)
