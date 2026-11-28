"""Create doctor accounts from a private JSON file.

Usage:
    python seed_accounts.py /path/to/seed_accounts.json

The file is NOT part of the repo (see .gitignore). Copy `seed_accounts.example.json`,
fill in real emails and generated passwords, run this once, then delete the file.
Accounts created here must change their starter password on first sign-in.
Existing emails are skipped, never overwritten.
"""

import json
import sys

try:
    from .app import app
    from .models import DoctorAccount, DoctorAssignment, db
except ImportError:
    from app import app
    from models import DoctorAccount, DoctorAssignment, db


def seed(path):
    with open(path, encoding="utf-8") as handle:
        accounts = json.load(handle)
    created, skipped = [], []
    with app.app_context():
        for item in accounts:
            email = item["email"].strip().lower()
            password = item["password"]
            if len(password) < 10:
                raise SystemExit(f"Password for {email} is shorter than 10 characters.")
            if DoctorAccount.query.filter_by(email=email).first():
                skipped.append(email)
                continue
            doctor = DoctorAccount(
                full_name=item["full_name"].strip(),
                subject=item["subject"].strip(),
                course_code=item["course_code"].strip().upper(),
                email=email,
                must_change_password=True,
            )
            doctor.set_password(password)
            db.session.add(doctor)
            if item.get("bus"):
                db.session.add(DoctorAssignment(doctor_name=doctor.full_name, bus=item["bus"].strip()))
            created.append(email)
        db.session.commit()
    print(f"Created {len(created)} account(s): {', '.join(created) or '-'}")
    print(f"Skipped {len(skipped)} existing: {', '.join(skipped) or '-'}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    seed(sys.argv[1])
