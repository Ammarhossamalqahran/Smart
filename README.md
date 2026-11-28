# SmartAttend

Lecture attendance for universities. A doctor starts a live session, students type a rotating six-digit code (or scan a rotating QR code) on their phones, and the doctor sees the roster fill in live and downloads it as Excel.

Flask + SQLite, polling only (no websockets, no background scheduler). Built to run as a single instance, for example on Fly.io.

| Home | Student check-in | Doctor dashboard |
| --- | --- | --- |
| ![Home page](docs/screenshots/home-desktop.png) | ![Student dashboard](docs/screenshots/student-dashboard-desktop.png) | ![Doctor dashboard](docs/screenshots/doctor-dashboard-desktop.png) |

Two doctors, each seeing only their own course (Biology on the left, Chemistry on the right):

![Two doctors with separate dashboards](docs/screenshots/two-doctors-scoped.png)

The administrator adds doctors and sees each starter password once (demo data):

![Administrator doctor accounts panel](docs/screenshots/admin-doctor-accounts.png)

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

**Doctors (one subject each)**
- Each doctor account has its own subject and course code. Every lecture a doctor starts uses that course code, and each lecture has its own rotating codes.
- A doctor sees and manages only their own lectures: the list, live roster, check-in code, QR code, Excel export and "End session". Another doctor's lecture returns "not found".
- Accounts are created by the administrator in the dashboard (no server access needed). The optional ways are a single-use invite code (`python app.py --create-invite "Dr. Sara"`, the doctor then also enters a course code) and the bulk script `seed_accounts.py`. Accounts created by the administrator or the script must change their starter password on first sign-in.
- Start a lecture with a title and duration (the form offers 30 minutes to 4 hours, the server accepts 1 to 480 minutes). Lectures close themselves when the time is up, or the doctor can end one early.
- Live roster that refreshes every 3 seconds, with present and registered counts and a countdown.
- The six-digit code rotates every 10 seconds. The QR code rotates every 3 seconds and is hidden behind "Show QR code as an alternative". Both are HMAC-based.
- Download the lecture's attendance as Excel (attendance sheet and summary sheet).
- "Change password" button on the dashboard: a doctor can change their own password at any time (current password required), not only at first sign-in.
- Optional browser notification and sound alert when a student checks in.

**Administrator (staff access code)**
- Signing in to the doctor portal with the email left blank and `SMARTATTEND_DOCTOR_PASSWORD` gives the administrator view. It sees every doctor's lectures.
- Doctor accounts panel: add a doctor (name, subject, course code, email, optional bus), see the list with status and lecture count, reset a password, disable or enable an account, delete an account. A random starter password is generated and shown once, only to the administrator. A disabled or deleted doctor loses access immediately. Deleting keeps the doctor's lectures; only the administrator can see them afterwards.
- Only the administrator can import the approved student roster (Excel template, up to 5,000 rows; it replaces the whole roster and keeps registered students' emails in sync) and manage the doctor-to-bus list (add, import and export as Excel).

**Security measures that exist in the code**
- CSRF protection on every form and API call (Flask-WTF).
- Passwords hashed with Werkzeug. HttpOnly, SameSite=Lax session cookies, optional Secure flag, 12 hour sessions.
- Rate limits: 3 failed sign-ins per minute per account, 20 per minute per IP, and 5 wrong check-in codes per minute per student and lecture. These counters live in memory, so they reset on restart and only work with a single worker.
- Roster and bus list are administrator-only. Doctors cannot read each other's lectures.
- The app refuses to start with `SMARTATTEND_COOKIE_SECURE=1` and no `SMARTATTEND_SECRET_KEY`.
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

1. Sign in as the administrator and add the doctors in the "Doctor accounts" panel (send each starter password to the doctor privately). Optional alternatives: an invite (`python app.py --create-invite "Dr. Sara"`) or in bulk: copy `seed_accounts.example.json` to `seed_accounts.json` (it is gitignored), fill in names, subjects, course codes, emails and generated starter passwords, run `python seed_accounts.py seed_accounts.json`, then delete the file.
2. Sign in to the doctor portal (staff password with the email blank, or a doctor account).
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

Deploy steps:

```bash
fly secrets set SMARTATTEND_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
fly secrets set SMARTATTEND_DOCTOR_PASSWORD="<long random staff access code>"
fly deploy
```

Normally you add doctors in the administrator dashboard and need none of this. Optional bulk seeding: upload your private `seed_accounts.json` (for example with `fly ssh sftp shell`), run `fly ssh console -C "python seed_accounts.py /data/seed_accounts.json"`, then delete the file from the server.

Run a single machine with one volume. The Docker image starts Gunicorn with 1 worker and 8 threads. SQLite and the in-memory rate limits both assume one process.

## Known limits

- Student signup checks the roster, not mailbox ownership. There is no email verification or SSO.
- Starter passwords are shown once on the administrator's screen (kept in the administrator's signed session cookie until the page is shown) and must be passed to the doctor privately. The staff access code is one shared secret with no per-person audit trail (staff sign-ins are only logged).
- A check-in code can be told to someone outside the room. There is no location or device check.
- Rate limits are in memory, so they reset on restart.
- The Docker image runs as root.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

The tests cover doctor scoping, administrator-only pages, the forced password change, roster email sync, bad input handling and the seed script. They do not cover the camera/QR scanner or Excel layout.

## Project layout

- `app.py`: routes, auth, rate limits, roster import, check-in logic
- `models.py`: SQLAlchemy models
- `security.py`: rotating HMAC codes and QR tokens
- `seed_accounts.py`: bulk-create doctor accounts from a private JSON file
- `tests/`: pytest suite
- `export_excel.py`: Excel exports and templates
- `templates/`, `static/`: pages, CSS, JavaScript

## License

Proprietary. All rights reserved. See `LICENSE`.
