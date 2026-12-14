-- SQLite mirror of database/rqms_v2.sql, used ONLY by the automated tests.
-- Same tables, columns and rules; ENUMs become CHECK constraints.
-- tests/test_schema_parity.py fails if the two files drift apart.

CREATE TABLE schema_version (
  version INTEGER NOT NULL PRIMARY KEY,
  applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  description TEXT NOT NULL
);

CREATE TABLE users (
  user_id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  full_name TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'Staff' CHECK (role IN ('Admin','Staff')),
  is_active INTEGER NOT NULL DEFAULT 1,
  must_change_password INTEGER NOT NULL DEFAULT 1,
  session_version INTEGER NOT NULL DEFAULT 1,
  failed_login_count INTEGER NOT NULL DEFAULT 0,
  locked_until DATETIME NULL,
  last_login_at DATETIME NULL,
  password_changed_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE services (
  service_id INTEGER PRIMARY KEY AUTOINCREMENT,
  service_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE rooms (
  room_id INTEGER PRIMARY KEY AUTOINCREMENT,
  room_name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  default_service_id INTEGER NULL REFERENCES services (service_id) ON DELETE SET NULL,
  display_order INTEGER NOT NULL DEFAULT 0,
  is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE patients (
  patient_id INTEGER PRIMARY KEY AUTOINCREMENT,
  hospital_no TEXT NULL UNIQUE,
  full_name TEXT NOT NULL,
  birth_date DATE NULL,
  mobile_no TEXT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE queue_counters (
  counter_date DATE NOT NULL PRIMARY KEY,
  last_number INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE service_queue_counters (
  counter_date DATE NOT NULL,
  service_id INTEGER NOT NULL REFERENCES services (service_id) ON DELETE CASCADE,
  last_number INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (counter_date, service_id)
);

CREATE TABLE visits (
  visit_id INTEGER PRIMARY KEY AUTOINCREMENT,
  visit_date DATE NOT NULL,
  queue_no INTEGER NOT NULL,
  queue_code TEXT NOT NULL,
  patient_id INTEGER NOT NULL REFERENCES patients (patient_id),
  service_id INTEGER NOT NULL REFERENCES services (service_id),
  room_id INTEGER NOT NULL REFERENCES rooms (room_id),
  priority TEXT NOT NULL DEFAULT 'Regular' CHECK (priority IN ('Emergency','Priority','Regular')),
  priority_reason TEXT NULL,
  status TEXT NOT NULL DEFAULT 'Waiting'
    CHECK (status IN ('Waiting','On Hold','Called','Serving','Completed','Skipped','Cancelled')),
  status_note TEXT NULL,
  sms_opt_in INTEGER NOT NULL DEFAULT 0,
  sms_consent_at DATETIME NULL,
  claim_code TEXT NOT NULL UNIQUE,
  ahead_at_registration INTEGER NOT NULL DEFAULT 0,
  queue_time DATETIME NOT NULL,
  registered_at DATETIME NOT NULL,
  registered_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  first_called_at DATETIME NULL,
  last_called_at DATETIME NULL,
  call_count INTEGER NOT NULL DEFAULT 0,
  called_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  serving_started_at DATETIME NULL,
  completed_at DATETIME NULL,
  completed_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  closed_at DATETIME NULL,
  reminder_queued_at DATETIME NULL,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (visit_date, queue_no),
  UNIQUE (visit_date, queue_code)
);

CREATE TABLE exam_results (
  result_id INTEGER PRIMARY KEY AUTOINCREMENT,
  visit_id INTEGER NOT NULL UNIQUE REFERENCES visits (visit_id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'Processing' CHECK (status IN ('Processing','Ready for Release','Released')),
  processing_at DATETIME NOT NULL,
  ready_at DATETIME NULL,
  ready_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  released_at DATETIME NULL,
  released_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  released_to TEXT NULL,
  release_verification TEXT NULL CHECK (release_verification IN ('Claim code','Valid ID')),
  remarks TEXT NULL
);

CREATE TABLE emergency_cases (
  emergency_id INTEGER PRIMARY KEY AUTOINCREMENT,
  room_id INTEGER NULL REFERENCES rooms (room_id),
  trigger_visit_id INTEGER NULL REFERENCES visits (visit_id) ON DELETE SET NULL,
  activated_at DATETIME NOT NULL,
  activated_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  deactivated_at DATETIME NULL,
  deactivated_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  end_reason TEXT NULL
);

CREATE TABLE sms_outbox (
  sms_id INTEGER PRIMARY KEY AUTOINCREMENT,
  visit_id INTEGER NULL REFERENCES visits (visit_id) ON DELETE SET NULL,
  recipient TEXT NOT NULL,
  message_type TEXT NOT NULL
    CHECK (message_type IN ('Patient Called','Emergency Notice','Queue Reminder','Result Ready','Test Message')),
  message TEXT NOT NULL CHECK (length(message) <= 160),
  dedupe_key TEXT NULL UNIQUE,
  send_priority INTEGER NOT NULL DEFAULT 5,
  status TEXT NOT NULL DEFAULT 'Queued'
    CHECK (status IN ('Queued','Sending','Sent','Simulated','Failed','Cancelled')),
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at DATETIME NOT NULL,
  last_error TEXT NULL,
  created_at DATETIME NOT NULL,
  created_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  sent_at DATETIME NULL
);

CREATE TABLE staff_assignments (
  assignment_id INTEGER PRIMARY KEY AUTOINCREMENT,
  assignment_date DATE NOT NULL,
  shift_name TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users (user_id) ON DELETE CASCADE,
  room_id INTEGER NULL REFERENCES rooms (room_id) ON DELETE SET NULL,
  assigned_by INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  updated_at DATETIME NOT NULL,
  UNIQUE (assignment_date, shift_name, user_id)
);

CREATE TABLE activity_logs (
  log_id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at DATETIME NOT NULL,
  user_id INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  actor_username TEXT NOT NULL,
  actor_full_name TEXT NOT NULL,
  activity_type TEXT NOT NULL,
  description TEXT NOT NULL CHECK (length(description) <= 255),
  visit_id INTEGER NULL REFERENCES visits (visit_id) ON DELETE SET NULL,
  queue_code TEXT NULL,
  ip_address TEXT NULL
);

CREATE TABLE auth_events (
  event_id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at DATETIME NOT NULL,
  user_id INTEGER NULL REFERENCES users (user_id) ON DELETE SET NULL,
  username_attempted TEXT NOT NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('Login','Logout','Login Failed','Account Locked',
    'Password Changed','Password Reset','Session Expired')),
  ip_address TEXT NULL,
  user_agent TEXT NULL
);

CREATE TABLE app_locks (
  lock_name TEXT NOT NULL PRIMARY KEY
);

CREATE VIEW v_visit_details AS
SELECT
  v.visit_id, v.visit_date, v.queue_no, v.queue_code,
  v.patient_id, p.full_name AS patient_name, p.hospital_no, p.birth_date, p.mobile_no,
  v.service_id, s.service_name,
  v.room_id, r.room_name,
  v.priority, v.priority_reason, v.status, v.status_note,
  v.sms_opt_in, v.claim_code, v.ahead_at_registration,
  v.queue_time, v.registered_at, v.registered_by,
  v.first_called_at, v.last_called_at, v.call_count, v.called_by,
  v.serving_started_at, v.completed_at, v.completed_by, v.closed_at,
  v.reminder_queued_at,
  er.status AS result_status, er.ready_at AS result_ready_at,
  er.released_at AS result_released_at, er.released_to AS result_released_to,
  er.release_verification AS result_release_verification
FROM visits v
JOIN patients p ON p.patient_id = v.patient_id
JOIN services s ON s.service_id = v.service_id
JOIN rooms r ON r.room_id = v.room_id
LEFT JOIN exam_results er ON er.visit_id = v.visit_id;

CREATE VIEW v_daily_summary AS
SELECT
  visit_date,
  COUNT(*) AS registered,
  SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS completed,
  SUM(CASE WHEN status = 'Skipped' THEN 1 ELSE 0 END) AS no_show,
  SUM(CASE WHEN status = 'Cancelled' THEN 1 ELSE 0 END) AS cancelled,
  SUM(CASE WHEN status IN ('Waiting','On Hold','Called','Serving') THEN 1 ELSE 0 END) AS still_open,
  SUM(CASE WHEN priority = 'Emergency' THEN 1 ELSE 0 END) AS emergency_cases
FROM visits
GROUP BY visit_date;

CREATE VIEW v_monthly_totals AS
SELECT
  YEAR(visit_date) AS report_year,
  MONTH(visit_date) AS report_month,
  COUNT(*) AS total_visits,
  SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS completed
FROM visits
GROUP BY YEAR(visit_date), MONTH(visit_date);

INSERT INTO schema_version (version, applied_at, description) VALUES (3, CURRENT_TIMESTAMP, 'Service-specific date-based queue numbers');
INSERT INTO app_locks (lock_name) VALUES ('emergency');
INSERT INTO services (service_id, service_name) VALUES
  (1, 'X-Ray'), (2, 'Ultrasound'), (3, 'CT Scan'), (4, 'MRI'), (5, 'Mammography'), (6, 'Fluoroscopy');
INSERT INTO rooms (room_id, room_name, default_service_id, display_order) VALUES
  (1, 'X-Ray Room 1', 1, 1), (2, 'X-Ray Room 2', 1, 2), (3, 'Ultrasound Room', 2, 3),
  (4, 'CT Scan Room', 3, 4), (5, 'MRI Room', 4, 5), (6, 'Mammography Room', 5, 6), (7, 'Fluoroscopy Room', 6, 7);
