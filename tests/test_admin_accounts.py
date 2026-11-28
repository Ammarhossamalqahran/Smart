import pytest

from conftest import login_doctor, login_staff, make_doctor, make_lecture
from models import DoctorAccount, Lecture, db

FORM = {"full_name": "Dr New", "subject": "Physics", "course_code": "phy301", "email": "new.doc@example.test", "bus": "Bus 5"}


def create(client, **over):
    data = {**FORM, **over}
    return client.post("/doctor/admin/doctors", data=data, follow_redirects=True)


def starter_password(page):
    marker = 'class="starter-password">'
    i = page.index(marker) + len(marker)
    return page[i:page.index("</code>", i)]


def test_admin_creates_doctor_and_sees_password_once(app):
    c = app.test_client(); login_staff(c)
    page = create(c).get_data(as_text=True)
    pw = starter_password(page)
    assert len(pw) >= 12 and "Account created for Dr New" in page
    with app.app_context():
        d = DoctorAccount.query.filter_by(email="new.doc@example.test").one()
        assert d.course_code == "PHY301" and d.must_change_password and d.check_password(pw)
        assert pw not in d.password_hash
    # shown exactly once
    assert "starter-password" not in c.get("/doctor").get_data(as_text=True)


def test_new_doctor_signs_in_changes_password_and_is_scoped(app):
    c = app.test_client(); login_staff(c)
    pw = starter_password(create(c).get_data(as_text=True))
    with app.app_context():
        other = make_doctor("other@example.test", "CHE201"); other_lecture = make_lecture(other, "CHE201")
    d = app.test_client()
    assert d.post("/doctor/login", data={"email": "new.doc@example.test", "password": pw}).status_code == 302
    assert d.get("/api/lectures").status_code == 403
    d.post("/doctor/change-password", data={"current_password": pw, "new_password": "my-own-password-1", "confirm_password": "my-own-password-1"})
    assert d.get("/api/lectures").get_json() == {"lectures": []}
    r = d.post("/api/lectures", json={"title": "T", "course_code": "X", "duration_minutes": 30})
    assert r.get_json()["lecture"]["course_code"] == "PHY301"
    assert d.get(f"/api/lectures/{other_lecture}/attendance").status_code == 404


def test_validation_and_duplicates(app):
    c = app.test_client(); login_staff(c)
    create(c)
    assert "already exists" in create(c).get_data(as_text=True)
    assert "valid university email" in create(c, email="nope").get_data(as_text=True)
    assert "course code" in create(c, course_code="", email="x@example.test").get_data(as_text=True)
    with app.app_context():
        assert DoctorAccount.query.count() == 1


def test_reset_password_invalidates_old_and_forces_change(app):
    with app.app_context():
        d = make_doctor("r@example.test", "BIO101", password="old-password-123")
    c = app.test_client(); login_staff(c)
    page = c.post(f"/doctor/admin/doctors/{d}/reset-password", follow_redirects=True).get_data(as_text=True)
    new = starter_password(page)
    x = app.test_client()
    x.post("/doctor/login", data={"email": "r@example.test", "password": "old-password-123"})
    with x.session_transaction() as s:
        assert s.get("role") is None
    x.post("/doctor/login", data={"email": "r@example.test", "password": new})
    assert x.get("/api/lectures").status_code == 403


def test_disabled_doctor_cannot_sign_in_and_open_session_dies(app):
    with app.app_context():
        d = make_doctor("d@example.test", "BIO101")
    live = app.test_client(); login_doctor(live, d)
    assert live.get("/api/lectures").status_code == 200
    c = app.test_client(); login_staff(c)
    c.post(f"/doctor/admin/doctors/{d}/toggle-disabled")
    assert live.get("/doctor").status_code == 302      # page: bounced to sign-in, session cleared
    assert live.get("/api/lectures").status_code == 401
    fresh = app.test_client()
    fresh.post("/doctor/login", data={"email": "d@example.test", "password": "doctor-password-1"})
    with fresh.session_transaction() as s:
        assert s.get("role") is None
    c.post(f"/doctor/admin/doctors/{d}/toggle-disabled")
    fresh.post("/doctor/login", data={"email": "d@example.test", "password": "doctor-password-1"})
    assert fresh.get("/api/lectures").status_code == 200


def test_delete_keeps_lectures_for_admin_only(app):
    with app.app_context():
        d = make_doctor("del@example.test", "BIO101"); lec = make_lecture(d, "BIO101")
    c = app.test_client(); login_staff(c)
    c.post(f"/doctor/admin/doctors/{d}/delete")
    with app.app_context():
        assert DoctorAccount.query.count() == 0
        assert db.session.get(Lecture, lec).doctor_id is None
    assert len(c.get("/api/lectures").get_json()["lectures"]) == 1


@pytest.mark.parametrize("path", ["/doctor/admin/doctors", "/doctor/admin/doctors/1/reset-password",
                                   "/doctor/admin/doctors/1/toggle-disabled", "/doctor/admin/doctors/1/delete"])
def test_doctor_cannot_manage_accounts(app, path):
    with app.app_context():
        d = make_doctor("m@example.test", "BIO101")
    c = app.test_client(); login_doctor(c, d)
    assert c.post(path, data=FORM).status_code == 302
    with app.app_context():
        assert DoctorAccount.query.count() == 1 and not DoctorAccount.query.one().must_change_password
    assert "Doctor accounts" not in c.get("/doctor").get_data(as_text=True)
    anon = app.test_client()
    assert anon.post(path, data=FORM).status_code == 302


def test_doctor_can_change_own_password_any_time(app):
    with app.app_context():
        d = make_doctor("own@example.test", "BIO101", must_change=False, password="current-password-1")
    c = app.test_client(); login_doctor(c, d)
    assert "Change password" in c.get("/doctor").get_data(as_text=True)
    assert c.get("/doctor/change-password").status_code == 200
    c.post("/doctor/change-password", data={"current_password": "current-password-1", "new_password": "another-password-22", "confirm_password": "another-password-22"})
    with app.app_context():
        assert db.session.get(DoctorAccount, d).check_password("another-password-22")
    # the old password no longer signs in, the new one does
    x = app.test_client()
    x.post("/doctor/login", data={"email": "own@example.test", "password": "current-password-1"})
    with x.session_transaction() as s:
        assert s.get("role") is None
    x.post("/doctor/login", data={"email": "own@example.test", "password": "another-password-22"})
    assert x.get("/api/lectures").status_code == 200
