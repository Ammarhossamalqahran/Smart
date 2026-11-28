# SmartAttend

SmartAttend is a Flask application for university lecture attendance. It uses SQLite, a 3-second polling dashboard (no websockets, no background scheduler), rotating HMAC check-in codes, an optional QR fallback, and Excel exports.

## Run locally

Requires Python 3.10 or newer.

```bash
cd smart_attendance
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env               # Windows PowerShell: Copy-Item .env.example .env
```

Edit `.env` and set every value. Generate the two secrets with Python instead of typing them:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"   # SMARTATTEND_SECRET_KEY
python -c "import secrets; print(secrets.token_urlsafe(24))"   # SMARTATTEND_DOCTOR_PASSWORD
```

Set `SMARTATTEND_ALLOWED_EMAIL_DOMAINS` to the university domain, for example `sut.edu.eg`. Only addresses on that domain can register, for students and doctors alike. Leave it empty only for local testing.

Then start the server:

```bash
python app.py
```

Open <http://127.0.0.1:5000>. The SQLite database is created automatically at `instance/smartattend.sqlite3`.

## Accounts and access

- Staff password: signs the doctor portal in with the email field left blank. It does not create accounts.
- Doctor accounts: created from the doctor portal with a single-use invite code printed by `python app.py --create-invite`.
- Students: register with a student ID and email that appear on the imported roster, and only on an allowed email domain.
- Lectures are linked to the doctor account that started them. That doctor, or a staff-password session, can end the session or export it; another doctor account cannot.

## Deployment notes

- Serve over HTTPS and set `SMARTATTEND_COOKIE_SECURE=1` for deployed environments. Localhost is suitable for local camera development.
- Set a stable, randomly generated secret before deployment. If no secret is configured, the app generates a temporary development secret on startup.
- `SMARTATTEND_DOCTOR_PASSWORD` only signs staff in. Creating a doctor account needs a single-use invite code: run `python app.py --create-invite "Dr. Sara"` and give the printed code to that doctor. Each code works once, so a shared password can no longer create accounts.
- Doctors must import the complete approved student roster from the doctor dashboard. Student registration and check-in only work for a matching student ID and email on that roster.
- The six-digit check-in code rotates every 10 seconds; the optional QR rotates every 3 seconds. Attendance is limited to one record per student and lecture, and incorrect code attempts are rate limited per student and lecture.
- SQLite lives on one machine, so run a single instance (Fly.io: one machine plus one volume). Polling needs no shared message queue.
- Student signup is limited to IDs and emails in the imported roster. This does not verify mailbox ownership; institutional SSO or email verification is needed for stronger identity assurance.
- The doctor dashboard includes a saved doctor-to-bus list. Add names one at a time or fill in the downloadable Excel template and import it; the current list can also be exported.

For a threaded Gunicorn deployment from this directory:

```bash
gunicorn --workers 1 --threads 100 app:app
```

## GitHub

`.gitignore` excludes local environment files, virtual environments, and SQLite databases. Initialize a repository from this directory and add your GitHub repository as the remote before pushing.

## License

Proprietary. All rights reserved. No part of this project may be copied, modified, distributed or used without the written permission of the copyright holder. See `LICENSE`.
