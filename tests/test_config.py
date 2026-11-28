import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_production_refuses_to_start_without_secret_key(tmp_path):
    env = {"SMARTATTEND_COOKIE_SECURE": "1", "SMARTATTEND_DB_PATH": str(tmp_path / "x.sqlite3"), "PATH": ""}
    r = subprocess.run([sys.executable, "-c", "import app"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "SMARTATTEND_SECRET_KEY" in r.stderr


def test_seed_creates_accounts_that_must_change_password(app, tmp_path):
    from seed_accounts import seed
    from models import DoctorAccount
    f = tmp_path / "seed.json"
    f.write_text(json.dumps([{"full_name": "Dr Seed", "subject": "Physics", "course_code": "phy1",
                              "email": "Seed@Example.test", "password": "starter-password-1", "bus": "Bus 9"}]))
    seed(str(f)); seed(str(f))  # second run must skip, not duplicate
    with app.app_context():
        rows = DoctorAccount.query.filter_by(email="seed@example.test").all()
        assert len(rows) == 1 and rows[0].must_change_password and rows[0].course_code == "PHY1"
        assert rows[0].check_password("starter-password-1")
