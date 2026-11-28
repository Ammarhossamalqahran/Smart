# SmartAttend

Lecture attendance for universities. A doctor starts a live session, students type a rotating six-digit code (or scan a rotating QR code) on their phones, and the doctor sees the roster fill in live and downloads it as Excel.

Flask + SQLite, polling only (no websockets, no background scheduler). Built to run as a single instance, for example on Fly.io.

| Home | Student check-in | Doctor dashboard |
| --- | --- | --- |
| ![Home page](docs/screenshots/home-desktop.png) | ![Student dashboard](docs/screenshots/student-dashboard-desktop.png) | ![Doctor dashboard](docs/screenshots/doctor-dashboard-desktop.png) |

On a phone:

<img src="docs/screenshots/home-mobile.png" width="240" alt="Home page on a phone"> <img src="docs/screenshots/student-dashboard-mobile.png" width="240" alt="Student dashboard on a phone">

All screenshots use made-up demo data (Demo Student 1 to 8, demo addresses). They contain no real student information.

## Features

Everything below is in the code today.

**Students**
- Register with a student ID and email that are on the imported roster, on an allowed email domain (password 10 to 256 characters).
- Sign in with student ID or email.
- Pick an active lecture and enter its six-digit code, or scan the lecture QR code with the phone camera (html5-qrcode, bundled in `static/vendor`).
- One attendance record per student per lecture (database unique constraint). A second check-in just says you are already present.
- Optional browser notification after check-in.

**Doctors and staff**
- Doctor accounts are created with a single-use invite code (`python app.py --create-invite "Dr. Sara"`). Invite codes are stored hashed.
- A staff password (`SMARTATTEND_DOCTOR_PASSWORD`, email field left blank) signs in without an account and can manage every lecture.
- Start a lecture with a title, course code and duration (the form offers 30 minutes to 4 hours, the server accepts 1 to 480 minutes). Lectures close themselves when the time is up, or the doctor can end one early.
- Live roster that refreshes every 3 seconds, with present and registered counts and a countdown.
- The six-digit code rotates every 10 seconds. The QR code rotates every 3 seconds and is hidden behind "Show QR code as an alternative". Both are HMAC-based.
- Download the lecture's attendance as Excel (attendance sheet and summary sheet). Only the doctor who started the lecture, or a staff-password session, can end or export it.
- Import the approved student roster from an Excel template (up to 5,000 rows). Importing replaces the whole roster.
- A doctor-to-bus list: add one at a time, or import and export it as Excel.
- Optional browser notification and sound alert when a student checks in.

**Security measures that exist in the code**
- CSRF protection on every form and API call (Flask-WTF).
- Passwords hashed with Werkzeug. HttpOnly, SameSite=Lax session cookies, optional Secure flag, 12 hour sessions.
- Rate limits: 3 failed sign-ins per minute per account, 20 per minute per IP, and 5 wrong check-in codes per minute per student and lecture. These counters live in memory, so they reset on restart and only work with a single worker.
- Excel exports escape cells that start with `=`, `+`, `-` or `@`.
- Security headers including a Content Security Policy, X-Frame-Options and (when cookies are Secure) HSTS.
- `GET /healthz` for health checks.

## Run locally

Requires Python 3.10 or newer.

```bash
git clone https://github.com/Ammarhossamalqahran/Smart.git
cd Smart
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

Then start the server:

```bash
python app.py
```

Open <http://127.0.0.1:5000>. The SQLite database is created automatically at `instance/smartattend.sqlite3`.

### First-time setup

1. Create a doctor invite: `python app.py --create-invite "Dr. Sara"` and give the printed code to that doctor.
2. Sign in to the doctor portal (staff password with the email blank, or the new doctor account).
3. Download the roster template, fill in `Student ID`, `Student name` and `Email`, and import it. Keep student IDs as text so leading zeros survive.
4. Students can now register and check in.

## Configuration

| Variable | Purpose |
| --- | --- |
| `SMARTATTEND_SECRET_KEY` | Signs sessions and CSRF tokens. If unset, a random temporary key is used and everyone is signed out on every restart. |
| `SMARTATTEND_QR_SECRET` | Optional separate key for check-in codes and QR codes. Defaults to the secret key. |
| `SMARTATTEND_DOCTOR_PASSWORD` | Staff password. If unset, staff-password sign-in is disabled. |
| `SMARTATTEND_ALLOWED_EMAIL_DOMAINS` | Comma-separated domains, for example `sut.edu.eg`. Empty allows any domain (local testing only). |
| `SMARTATTEND_COOKIE_SECURE` | `1` when served over HTTPS. |
| `SMARTATTEND_BEHIND_PROXY` | `1` behind a proxy such as Fly.io, so the real client IP and HTTPS are read from proxy headers. |
| `SMARTATTEND_DB_PATH` | SQLite file path (the Docker image uses `/data/smartattend.sqlite3`). |
| `SMARTATTEND_HOST`, `SMARTATTEND_PORT` | Dev server address (defaults `127.0.0.1` and `5000`). |
| `SMARTATTEND_LOG_LEVEL` | Python log level (default `INFO`). |

## Deploy (Fly.io)

The repo has a `Dockerfile` and a `fly.toml`. Before the first deploy:

- Change `app = "smartattend-CHANGE-ME"` in `fly.toml` to your own app name.
- Set `SMARTATTEND_SECRET_KEY` and `SMARTATTEND_DOCTOR_PASSWORD` as Fly secrets, never in `fly.toml` or git.
- Create the `smartattend_data` volume that `fly.toml` mounts at `/data`.
- Check `SMARTATTEND_ALLOWED_EMAIL_DOMAINS` in `fly.toml` (it is set to `sut.edu.eg`).

Run a single machine with one volume. The Docker image starts Gunicorn with 1 worker and 8 threads. SQLite and the in-memory rate limits both assume one process.

## Known limits

- Student signup checks the roster, not mailbox ownership. There is no email verification or SSO.
- There is no automated test suite yet.
- Any doctor account can replace the approved roster.

## Project layout

- `app.py`: routes, auth, rate limits, roster import, check-in logic
- `models.py`: SQLAlchemy models
- `security.py`: rotating HMAC codes and QR tokens
- `export_excel.py`: Excel exports and templates
- `templates/`, `static/`: pages, CSS, JavaScript

## License

Proprietary. All rights reserved. See `LICENSE`.
