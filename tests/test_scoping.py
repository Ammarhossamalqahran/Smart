import io
import pytest
from openpyxl import Workbook

from conftest import login_doctor, login_staff, make_doctor, make_lecture
from models import ApprovedStudent, DoctorAccount, Lecture, Student, db


@pytest.fixture()
def two_doctors(app):
    with app.app_context():
        a = make_doctor("a@example.test", "BIO101")
        b = make_doctor("b@example.test", "CHE201")
        la = make_lecture(a, "BIO101")
        lb = make_lecture(b, "CHE201")
    return a, b, la, lb


def test_doctor_lists_only_own_lectures(app, two_doctors):
    a, b, la, lb = two_doctors
    c = app.test_client(); login_doctor(c, a)
    ids = [l["id"] for l in c.get("/api/lectures").get_json()["lectures"]]
    assert ids == [la]


@pytest.mark.parametrize("path", [
    "/api/lectures/{id}/attendance", "/api/lectures/{id}/qr", "/api/lectures/{id}/qr.png",
    "/api/lectures/{id}/payload", "/api/lectures/{id}/checkin-code", "/api/lectures/{id}/export.xlsx",
])
def test_doctor_cannot_read_other_doctors_lecture(app, two_doctors, path):
    a, b, la, lb = two_doctors
    c = app.test_client(); login_doctor(c, a)
    assert c.get(path.format(id=la)).status_code == 200
    assert c.get(path.format(id=lb)).status_code == 404


def test_doctor_cannot_close_other_doctors_lecture(app, two_doctors):
    a, b, la, lb = two_doctors
    c = app.test_client(); login_doctor(c, a)
    assert c.post(f"/api/lectures/{lb}/close").status_code == 404
    with app.app_context():
        assert db.session.get(Lecture, lb).status == "active"


def test_staff_sees_everything(app, two_doctors):
    a, b, la, lb = two_doctors
    c = app.test_client(); login_staff(c)
    assert len(c.get("/api/lectures").get_json()["lectures"]) == 2
    assert c.get(f"/api/lectures/{lb}/attendance").status_code == 200


def test_new_lecture_uses_doctors_course_code(app, two_doctors):
    a, *_ = two_doctors
    c = app.test_client(); login_doctor(c, a)
    r = c.post("/api/lectures", json={"title": "T", "course_code": "HACK999", "duration_minutes": 30})
    assert r.status_code == 201
    assert r.get_json()["lecture"]["course_code"] == "BIO101"


def test_doctor_cannot_use_roster_or_bus_pages(app, two_doctors):
    a, *_ = two_doctors
    c = app.test_client(); login_doctor(c, a)
    wb = Workbook(); ws = wb.active
    ws.append(["Student ID", "Student name", "Email"]); ws.append(["1", "X", "x@example.test"])
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    with app.app_context():
        db.session.add(ApprovedStudent(student_id="KEEP", full_name="Keep", email="keep@example.test")); db.session.commit()
    r = c.post("/doctor/student-roster/import", data={"workbook": (buf, "r.xlsx")}, content_type="multipart/form-data")
    assert r.status_code == 302
    with app.app_context():
        assert ApprovedStudent.query.filter_by(student_id="KEEP").count() == 1
    assert c.get("/doctor/bus-list.xlsx").status_code == 302
    page = c.get("/doctor").get_data(as_text=True)
    assert "Approved student roster" not in page and "Doctor bus list" not in page


def test_staff_can_import_roster(app):
    c = app.test_client(); login_staff(c)
    wb = Workbook(); ws = wb.active
    ws.append(["Student ID", "Student name", "Email"]); ws.append(["S1", "One", "one@example.test"])
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    c.post("/doctor/student-roster/import", data={"workbook": (buf, "r.xlsx")}, content_type="multipart/form-data")
    with app.app_context():
        assert ApprovedStudent.query.count() == 1


def test_roster_email_change_keeps_registered_student_working(app):
    with app.app_context():
        db.session.add(ApprovedStudent(student_id="S1", full_name="One", email="old@example.test"))
        s = Student(student_id="S1", full_name="One", email="old@example.test"); s.set_password("password-12345")
        db.session.add(s); db.session.commit()
    c = app.test_client(); login_staff(c)
    wb = Workbook(); ws = wb.active
    ws.append(["Student ID", "Student name", "Email"]); ws.append(["S1", "One", "new@example.test"])
    buf = io.BytesIO(); wb.save(buf); buf.seek(0)
    c.post("/doctor/student-roster/import", data={"workbook": (buf, "r.xlsx")}, content_type="multipart/form-data")
    sc = app.test_client()
    r = sc.post("/student/login", data={"identifier": "S1", "password": "password-12345"})
    assert r.status_code == 302
    with sc.session_transaction() as sess:
        assert sess.get("role") == "student"


def test_deleted_doctor_session_rejected(app, two_doctors):
    a, *_ = two_doctors
    c = app.test_client(); login_doctor(c, a)
    with app.app_context():
        db.session.delete(db.session.get(DoctorAccount, a)); db.session.commit()
    assert c.get("/api/lectures").status_code == 401


def test_bad_json_bodies_rejected(app, two_doctors):
    a, *_ = two_doctors
    c = app.test_client(); login_doctor(c, a)
    assert c.post("/api/lectures", json=[1]).status_code == 400
    r = c.post("/api/lectures", data='{"title":"a","duration_minutes":Infinity}', content_type="application/json")
    assert r.status_code == 400


def test_doctor_blocked_from_every_admin_route(app, two_doctors):
    a, *_ = two_doctors
    c = app.test_client(); login_doctor(c, a)
    for path in ["/doctor/student-roster-template.xlsx", "/doctor/bus-list.xlsx", "/doctor/bus-list-template.xlsx"]:
        assert c.get(path).status_code == 302, path
    for path in ["/doctor/student-roster/import", "/doctor/bus-list/import", "/doctor/bus-list",
                 "/doctor/bus-list/1/delete"]:
        assert c.post(path, data={}).status_code == 302, path
    s = app.test_client(); login_staff(s)
    assert s.get("/doctor/student-roster-template.xlsx").status_code == 200
