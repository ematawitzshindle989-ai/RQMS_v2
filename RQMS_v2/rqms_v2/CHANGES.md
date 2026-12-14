# What changed from v1 (Updated_rqms_db-main)

Each item below answers a finding in the system audit.

## Security and login

| v1 problem | v2 fix | Where |
| --- | --- | --- |
| Sessions signed with a published default key, so anyone could forge an Admin login | App refuses to start without a random key of 32+ characters; `init_db.py` generates one | `config.py`, `rqms/__init__.py`, `init_db.py` |
| Default `admin` / `1234`, no way for Admin to change password | Seeded accounts must choose a new password at first login; every user can change theirs; policy: 8+ characters with a letter and a number, not containing the username | `rqms/security.py`, `templates/change_password.html` |
| Unlimited login attempts | 5 failures lock the account for 15 minutes; Admin can unlock; every attempt is logged | `security.attempt_login`, `auth_events` table |
| Password reset left old sessions working | `session_version` goes up on reset or deactivation; older cookies stop working | `security.current_user` |
| No idle timeout | 30 minutes of inactivity ends the session (configurable) | `IDLE_TIMEOUT_MINUTES` |
| Cross-site request forgery possible | Every POST/PUT/DELETE must send the session's CSRF token; cookie is `HttpOnly` and `SameSite=Lax` | `security.verify_csrf`, `static/js/api.js` |
| Public display API leaked names and mobile numbers | `/api/display` returns queue numbers and room names only | `queue.display` |
| Public endpoints triggered SMS and heavy work | SMS is sent only by the background worker; public endpoints only read | `sms_worker.py` |
| Raw database errors shown to users; health check public | Generic messages, details in the server log; health check needs login | `rqms/__init__.py` |
| No security headers | Content-Security-Policy, X-Frame-Options, nosniff, Referrer-Policy, no-store on pages | `rqms/__init__.py` |
| App used MySQL `root` and altered tables on every start | Schema is installed once; optional `rqms_app` account with data-only rights | `database/create_app_user.sql` |
| Flask development server on all interfaces | Waitress production server (`app.py`) | `app.py` |
| Predictable tracking code | Random 8-character claim code, required to release results | `visits.claim_code` |
| Personal data kept forever | SMS recipients masked after 90 days; tickets print first name and last initial | `outbox.mask_old_recipients`, `queue.ticket_name` |

## Queue algorithms and bugs

| v1 problem | v2 fix |
| --- | --- |
| Call Next sent the current patient back to the front (Ana, Ben, Ana, Ben) | Call Next is refused while the room is busy; "Return to queue" puts the patient at the back of their level |
| One Now Serving for the whole department | One queue and one Now Serving per room; display shows every room |
| Regular patients could wait forever behind Priority patients | Aging: after 45 minutes a Regular patient is ordered like Priority |
| Duplicate queue numbers under load; numbers never reset | Daily internal numbers and service/date counters locked with `SELECT ... FOR UPDATE`; `UNIQUE (visit_date, queue_code)`; codes restart per service and day (for example `R-1205-001`) |
| Complete/Skip/Recall worked from any status (Complete wiped released results) | One table of allowed status changes; every update checks the current status in its `WHERE` clause |
| Whole-row saves overwrote other users' changes | Targeted `UPDATE`s inside transactions; lock order room then visit; automatic retry on deadlock |
| Earlier days' patients stayed at the top | Unfinished visits older than 12 hours close automatically |
| Move Up/Down rewrote registration times | Removed; registration and first-call times are never rewritten |
| "Serving" status never used | Start exam sets Serving; exam time is measured |
| Reminder only at exactly 6th place, never retried | Reminder when 5 or fewer are ahead, once per visit (database-enforced), with retries |
| Emergency notice only to Regular patients, department-wide only | Notices to all non-emergency waiting patients of the affected room (or department); case closes itself when the emergency patient is done |
| Mark Ready ignored "send SMS" | Mark Ready can queue the result SMS |
| Result SMS said "YOUR TURN" | Clear result-ready wording; at most 160 characters, plain ASCII |
| Activity log matched shifts by date only | Matches the author's own shift |
| Automatic SMS were logged as staff actions | Automatic work is logged as "system" |

## SMS hardware

| v1 problem | v2 fix |
| --- | --- |
| COM3 opened for every SMS from many web requests at once ("Access is denied") | One long-lived connection owned by one background worker, guarded by a lock |
| Web pages waited up to 30 s per SMS | Pages only queue messages; the worker sends them |
| Echo could confuse the reply check | Echo off (`ATE0`); success requires `+CMGS:` then `OK` |
| Accented letters became `?` | Converted to plain letters (n for ñ) |
| Any 10-15 digit number accepted | Philippine mobile numbers only, stored as `+639XXXXXXXXX` |

## Voice and printing

| v1 problem | v2 fix |
| --- | --- |
| Voice played on the staff PC only, after an alert was closed | Display screen announces each call (chime + voice, twice); optional on staff PCs; no blocking alerts |
| "please proceed to room Room 1" | "Now serving R, 0, 0, 7. Please proceed to X-Ray Room 1." |
| Ticket printed via `document.write` | Printable ticket and release slip pages sized for 58 mm paper; kiosk printing documented |

## Database

New `rqms_v2` schema: patients separated from visits, foreign keys for rooms and exams, ENUMs for every status,
an SMS outbox with unique dedupe keys, emergency cases per room, result release table, sign-in log,
schema version check, reporting views, and a data dictionary in `database/README.md`.

## Removed

- Root-level v1 files (`index.html`, `dashboard.html`, `display.html`, `js/`, `css/`) with plaintext passwords.
- The unused Move Up/Down API.
