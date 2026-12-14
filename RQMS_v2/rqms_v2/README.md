# RQMS v2: Radiology Queue Management and Patient Notification System

St. Paul Hospital, Radiology Department. Python Flask + MySQL (XAMPP) + HTML/CSS/JavaScript, on Windows,
with a SIM800C GSM modem for SMS, a speaker for voice calls and a 58 mm thermal printer for tickets and slips.

## What it does

- **Registration** prints a service-specific daily queue code (for example `R-1205-001` for X-ray or
  `U-1205-001` for Ultrasound), room, patients ahead and result claim code.
- **One queue per room.** Staff pick their room and press **Call next**. The next patient is chosen by priority
  (Emergency, then Priority, then Regular), with **aging**: a Regular patient who has waited 45 minutes is treated
  like a Priority patient, so nobody waits forever.
- **Display screen** for the waiting area shows "Now serving" for every room, announces active emergencies by service, shows service availability and upcoming patients by room queue, and **speaks each call** with a chime.
- **SMS** (optional, with the patient's consent): reminder when 5 patients are ahead, "please proceed" when called,
  emergency delay notices, and "result ready". All SMS go through an outbox and one background sender, with retries.
- **Results**: Processing, then Ready for release (optional SMS), then Released. Release requires the claim code
  printed on the ticket or a valid ID, and prints a release slip.
- **Reports**: daily waiting and exam times by room, exam and priority; monthly patient totals (Admin).
- **Administration**: staff accounts, shifts, rooms and exams, SMS log and test, activity log, sign-in log.

## Requirements

- Windows 10 or 11
- Python 3.10 or newer (python.org, tick "Add python.exe to PATH")
- XAMPP 8.x (its MySQL is MariaDB 10.4+) or MySQL 8.0+
- Google Chrome or Microsoft Edge
- Optional hardware: SIM800C USB GSM modem with a SIM card, speakers on the display PC, 58 mm thermal printer

## Set up (first time)

Open **XAMPP Control Panel** and start **MySQL** (Apache is not needed). Then, in the project folder:

```bat
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python init_db.py
```

`init_db.py` creates `.env` with a random secret key, creates the `rqms_v2` database, and offers to set the
Admin password. Add `--demo` to load sample patients for a demonstration: `python init_db.py --demo`.

**Updating an existing installation:** run `python init_db.py` once after updating the project files. This
applies schema version 3 without dropping the database or rewriting historical queue codes; do not use `--reset`.

**Using phpMyAdmin instead:** open http://localhost/phpmyadmin, click **Import**, choose
`database/rqms_v2.sql`, click **Go**, then run `python init_db.py --secret` to create `.env`.

**Recommended:** run `database/create_app_user.sql` in phpMyAdmin (change the password inside first) and put
`MYSQL_USER=rqms_app` and its password in `.env`, so the app does not use `root`.

Your old `rqms_db` database is not changed. Drop it in phpMyAdmin when you no longer need it.

## Run

```bat
venv\Scripts\activate
python app.py
```

Open http://127.0.0.1:5000. The console also prints the address other PCs on the network should use.

First logins (each must choose a new password straight away):

| Username | Starting password | Role |
| --- | --- | --- |
| `admin` | `Admin@2026` | Admin |
| `staff` | `Staff@2026` | Staff |

## Hardware

### SIM800C (SMS)

1. Plug in the modem and find its port in **Device Manager > Ports (COM & LPT)**, for example `COM3`.
2. In `.env`: `SMS_MODE=sim800c` and `SIM800C_PORT=COM3` (keep `simulation` until the modem works).
3. Restart `app.py`, open **Admin > SMS** and send a test SMS. The page shows the port, signal strength (0 to 31)
   and the last error. Close Arduino IDE, PuTTY or anything else that might hold the port.

Only patients whose consent box was ticked receive SMS. "Sent" means the network accepted the message.

### Display screen and speaker

On the waiting-area PC open `http://SERVER-IP:5000/display`. The display polls the database-backed queue every
three seconds, so emergency notices and upcoming patients update automatically. Click **Start display** once
(browsers only allow sound after a click) to enable voice announcements. For a kiosk that starts by itself, create a shortcut:

```
"C:\Program Files\Google\Chrome\Application\chrome.exe" --kiosk --autoplay-policy=no-user-gesture-required "http://SERVER-IP:5000/display?autostart=1"
```

Staff can also tick **Announce calls on this PC** on the queue page to hear calls on their own speakers.

### 58 mm thermal printer

Install the printer driver and set it as the **Windows default printer**. Tickets print when a patient is
registered and release slips print when a result is released. To print without the print dialog, start Chrome
or Edge with `--kiosk-printing`. Reports print from the **Print** button on the Reports page (any printer).

## How the queue decides who is next

For the selected room, among patients with status *Waiting*:

1. Emergency first, then Priority, then Regular.
2. A Regular patient who has waited `AGING_MINUTES` (default 45) counts as Priority.
3. Within the same level, whoever entered the line first (`queue_time`) goes first.

A room serves one patient at a time: **Call next** is disabled until the current patient is completed, marked
no-show, or returned to the queue (which puts them at the back of their level). Every rule lives in
`rqms/queue.py`; settings are in `.env`.

## Tests

The tests run without MySQL or hardware (they use an SQLite copy of the schema):

```bat
python -m unittest discover -s tests -t .
```

## Project structure

```
app.py                 start the server (Waitress)
config.py              settings from .env
init_db.py             set up .env and the database
database/              MySQL schema, app user script, data dictionary (README.md)
rqms/
  __init__.py          app factory, security headers, error pages
  db.py                connection pool, transactions, deadlock retry
  security.py          login, lockout, sessions, CSRF, access checks
  queue.py             queue algorithm, status rules, reminders, emergencies, display data
  results.py           result release
  reports.py           daily and monthly reports
  accounts.py          staff, shifts, rooms/services, audit queries
  outbox.py            SMS outbox (queue, retry, masking)
  sms.py               SMS text and SIM800C driver
  sms_worker.py        background sender
  routes_pages.py      HTML pages
  routes_api.py        JSON API
templates/             pages and printable slips
static/                CSS, JavaScript, images
tests/                 automated tests
```

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `FLASK_SECRET_KEY is missing or uses a published default` | Run `python init_db.py --secret`. |
| `Cannot connect to MySQL` | Start MySQL in XAMPP; check `MYSQL_*` in `.env`. |
| `Database 'rqms_v2' is not initialised` | Run `python init_db.py` or import `database/rqms_v2.sql`. |
| Ticket does not print | Allow pop-ups for the RQMS address; check the default printer. |
| No sound on the display | Click **Start display**; check the PC volume and that Windows has an English voice installed. |
| SMS stays *Queued* or *Failed* | Admin > SMS shows the error; check the port, SIM, signal and `SMS_MODE`. |
| Account locked | Wait 15 minutes, or an Admin clicks **Unlock** in Admin > Accounts. |
