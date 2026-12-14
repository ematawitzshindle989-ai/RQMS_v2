# RQMS v2 database (`rqms_v2`)

MySQL-compatible schema for XAMPP (MariaDB 10.4 or newer) or MySQL 8.0 or newer.
All tables use InnoDB (transactions, row locks, foreign keys) and `utf8mb4`.

| File | Purpose |
| --- | --- |
| `rqms_v2.sql` | Creates the database, 15 tables, 3 views and starting data. Import it in phpMyAdmin or run `python init_db.py`. |
| `create_app_user.sql` | Optional: a least-privilege account (`rqms_app`) that can read and write data but cannot alter or drop tables. |

## Entity relationship diagram

```mermaid
erDiagram
    users ||--o{ visits : "registers / calls / completes"
    users ||--o{ staff_assignments : "works"
    users ||--o{ activity_logs : "performs"
    users ||--o{ auth_events : "signs in"
    patients ||--o{ visits : "has"
    services ||--o{ visits : "exam"
    services ||--o{ rooms : "default exam"
    services ||--o{ service_queue_counters : "sequence"
    rooms ||--o{ visits : "queue"
    rooms ||--o{ emergency_cases : "affected room"
    rooms ||--o{ staff_assignments : "assigned room"
    visits ||--o| exam_results : "result"
    visits ||--o{ sms_outbox : "messages"
    visits ||--o| emergency_cases : "triggers"
    visits ||--o{ activity_logs : "about"
    queue_counters ||..o{ visits : "daily internal ordering number"
    service_queue_counters ||..o{ visits : "service/date queue number"
```

## Tables

| Table | One row per | Key rules |
| --- | --- | --- |
| `users` | Admin or Staff account | `username` unique; `password_hash` is scrypt; `must_change_password` forces a new password at first login; `session_version` goes up on password reset or deactivation so old sessions stop working; `failed_login_count` + `locked_until` lock the account after 5 bad passwords. |
| `patients` | Person | `hospital_no` unique when given, so a returning patient reuses the same row; `mobile_no` stored as `+639XXXXXXXXX`. |
| `services` | Exam type (X-Ray, CT Scan ...) | Name unique; switch off instead of deleting. |
| `rooms` | Exam room, each with its own queue | `default_service_id` lets registration pick the room automatically; `display_order` sets the order on screens. |
| `queue_counters` | Day | Keeps the internal daily ordering number unique with a row lock. |
| `service_queue_counters` | Service and date | Composite primary key `(counter_date, service_id)`; `last_number` is incremented under `SELECT ... FOR UPDATE`, independently for each service and date. |
| `visits` | Queue ticket | `UNIQUE (visit_date, queue_no)` and `UNIQUE (visit_date, queue_code)`; public code format is `prefix-MMDD-sequence`; `visit_date` remains the original registration date; `status` limited to the 7 queue states; `claim_code` (8 characters, unique) proves the claimant at result release; `queue_time` orders the line and is reset only when a patient is sent back; `registered_at` and `first_called_at` are never rewritten, so waiting-time reports stay true. |
| `exam_results` | Completed visit | `Processing` -> `Ready for Release` -> `Released`; records who claimed it and how they were verified. |
| `emergency_cases` | Emergency incident | `room_id` NULL means the whole department; `trigger_visit_id` closes the case automatically when that emergency patient is done. |
| `sms_outbox` | SMS | Every SMS is queued here and sent by one background worker. `dedupe_key` is unique, so a reminder or notice can never be queued twice. Failed messages retry up to 3 times. Recipients older than 90 days are masked. |
| `staff_assignments` | Staff member on a shift on a date | `UNIQUE (assignment_date, shift_name, user_id)`; optional room. |
| `activity_logs` | Audited action | Copies the actor's username and name, so history survives account deletion; `actor_username = 'system'` for automatic work. |
| `auth_events` | Login, failed login, lockout, password change | For security reviews. |
| `app_locks` | Named lock | Row locked to serialise department-wide actions (emergency activation). |
| `schema_version` | Applied schema version | The app refuses to start on an older schema. |

## Views

| View | Shows |
| --- | --- |
| `v_visit_details` | Each visit with patient, exam, room and result status joined in. Used by the app and handy in phpMyAdmin. |
| `v_daily_summary` | Per day: registered, completed, no-shows, cancelled, still open, emergencies. |
| `v_monthly_totals` | Per month: visits and completed exams. |

## Visit status rules

When updating an existing installation, run `python init_db.py` once with MySQL running.
This applies schema version 3 and creates the service/date counter and queue-code unique index
without resetting the database or rewriting historical queue codes.

```
Waiting --call--> Called --start--> Serving --complete--> Completed
   |                |  \--complete-------------------------^
   |                |--skip (no-show)--> Skipped --requeue--> Waiting
   |                |--requeue (back of the line)--> Waiting
   |--hold--> On Hold --resume--> Waiting
Waiting / On Hold / Called / Skipped --cancel--> Cancelled
```

Every change runs as `UPDATE visits SET status = new WHERE visit_id = ? AND status = expected`.
If someone else changed the visit first, no row matches and the user is asked to refresh.

## Useful queries for the paper

```sql
-- Average waiting minutes per day (registration to first call)
SELECT visit_date, ROUND(AVG(TIMESTAMPDIFF(SECOND, registered_at, first_called_at)) / 60, 1) AS avg_wait_min
FROM visits WHERE first_called_at IS NOT NULL GROUP BY visit_date ORDER BY visit_date DESC;

-- SMS delivery by type
SELECT message_type, status, COUNT(*) FROM sms_outbox GROUP BY message_type, status;

-- Results still waiting to be claimed
SELECT d.queue_code, d.patient_name, d.result_ready_at
FROM v_visit_details d WHERE d.result_status = 'Ready for Release' ORDER BY d.result_ready_at;
```
