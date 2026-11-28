from conftest import login_doctor, make_doctor
from models import DoctorAccount, db


def test_starter_password_forces_change(app):
    with app.app_context():
        d = make_doctor("new@example.test", "BIO101", must_change=True, password="starter-password-1")
    c = app.test_client()
    r = c.post("/doctor/login", data={"email": "new@example.test", "password": "starter-password-1"})
    assert r.status_code == 302
    assert c.get("/doctor").headers["Location"].endswith("/doctor/change-password")
    r = c.get("/api/lectures")
    assert r.status_code == 403 and r.get_json()["error"] == "password_change_required"
    assert c.get("/doctor/change-password").status_code == 200


def test_change_password_flow(app):
    with app.app_context():
        d = make_doctor("new@example.test", "BIO101", must_change=True, password="starter-password-1")
    c = app.test_client(); login_doctor(c, d)
    # wrong current password
    c.post("/doctor/change-password", data={"current_password": "nope", "new_password": "brand-new-password", "confirm_password": "brand-new-password"})
    with app.app_context():
        assert db.session.get(DoctorAccount, d).must_change_password
    # same as starter is refused
    c.post("/doctor/change-password", data={"current_password": "starter-password-1", "new_password": "starter-password-1", "confirm_password": "starter-password-1"})
    with app.app_context():
        assert db.session.get(DoctorAccount, d).must_change_password
    c.post("/doctor/change-password", data={"current_password": "starter-password-1", "new_password": "brand-new-password", "confirm_password": "brand-new-password"})
    with app.app_context():
        acct = db.session.get(DoctorAccount, d)
        assert not acct.must_change_password and acct.check_password("brand-new-password")
    assert c.get("/api/lectures").status_code == 200
