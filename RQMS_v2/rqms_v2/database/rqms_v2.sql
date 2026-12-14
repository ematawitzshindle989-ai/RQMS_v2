-- =====================================================================
-- RQMS v2 - Radiology Queue Management and Patient Notification System
-- St. Paul Hospital, Radiology Department
--
-- Target: XAMPP (MariaDB 10.4 or newer) or MySQL 8.0 or newer.
-- Import:  phpMyAdmin > Import > choose this file > Go
--     or:  python init_db.py   (also creates .env secrets and admin password)
--
-- Creates a NEW database named rqms_v2. The old rqms_db is not touched.
-- Initial accounts (both must change their password at first login):
--   admin / Admin@2026      staff / Staff@2026
-- =====================================================================

CREATE DATABASE IF NOT EXISTS `rqms_v2`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE `rqms_v2`;

-- ---------------------------------------------------------------------
-- schema_version: lets the app refuse to start on an outdated schema
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_version (
  version      INT UNSIGNED NOT NULL,
  applied_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  description  VARCHAR(200) NOT NULL,
  PRIMARY KEY (version)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- users: Admin and Staff accounts
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
  user_id               INT UNSIGNED     NOT NULL AUTO_INCREMENT,
  username              VARCHAR(50)      NOT NULL,
  password_hash         VARCHAR(255)     NOT NULL,
  full_name             VARCHAR(100)     NOT NULL,
  role                  ENUM('Admin','Staff') NOT NULL DEFAULT 'Staff',
  is_active             TINYINT(1)       NOT NULL DEFAULT 1,
  must_change_password  TINYINT(1)       NOT NULL DEFAULT 1,
  session_version       INT UNSIGNED     NOT NULL DEFAULT 1,
  failed_login_count    TINYINT UNSIGNED NOT NULL DEFAULT 0,
  locked_until          DATETIME         NULL,
  last_login_at         DATETIME         NULL,
  password_changed_at   DATETIME         NULL,
  created_at            DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at            DATETIME         NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id),
  UNIQUE KEY uq_users_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- services: radiology examinations offered (X-Ray, CT Scan, ...)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS services (
  service_id    SMALLINT UNSIGNED NOT NULL AUTO_INCREMENT,
  service_name  VARCHAR(50)       NOT NULL,
  is_active     TINYINT(1)        NOT NULL DEFAULT 1,
  PRIMARY KEY (service_id),
  UNIQUE KEY uq_services_name (service_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- rooms: each room has its own queue and its own "Now Serving"
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rooms (
  room_id             SMALLINT UNSIGNED NOT NULL AUTO_INCREMENT,
  room_name           VARCHAR(50)       NOT NULL,
  default_service_id  SMALLINT UNSIGNED NULL,
  display_order       SMALLINT          NOT NULL DEFAULT 0,
  is_active           TINYINT(1)        NOT NULL DEFAULT 1,
  PRIMARY KEY (room_id),
  UNIQUE KEY uq_rooms_name (room_name),
  KEY idx_rooms_service (default_service_id),
  CONSTRAINT fk_rooms_service FOREIGN KEY (default_service_id)
    REFERENCES services (service_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- patients: one row per person (re-used when a hospital number repeats)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS patients (
  patient_id   INT UNSIGNED NOT NULL AUTO_INCREMENT,
  hospital_no  VARCHAR(30)  NULL,
  full_name    VARCHAR(100) NOT NULL,
  birth_date   DATE         NULL,
  mobile_no    VARCHAR(16)  NULL COMMENT 'E.164 format, e.g. +639171234567',
  created_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at   DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (patient_id),
  UNIQUE KEY uq_patients_hospital_no (hospital_no),
  KEY idx_patients_name (full_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- queue_counters: one row per day; locked while a queue number is taken,
-- so two registrations can never get the same number
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS queue_counters (
  counter_date  DATE         NOT NULL,
  last_number   INT UNSIGNED NOT NULL DEFAULT 0,
  PRIMARY KEY (counter_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- service_queue_counters: one sequence per service and registration date
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS service_queue_counters (
  counter_date  DATE         NOT NULL,
  service_id    SMALLINT UNSIGNED NOT NULL,
  last_number   INT UNSIGNED NOT NULL DEFAULT 0,
  PRIMARY KEY (counter_date, service_id),
  KEY idx_service_queue_counter_service (service_id),
  CONSTRAINT fk_service_queue_counter_service FOREIGN KEY (service_id)
    REFERENCES services (service_id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- visits: one row per queue ticket (a patient's visit to Radiology)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS visits (
  visit_id               INT UNSIGNED      NOT NULL AUTO_INCREMENT,
  visit_date             DATE              NOT NULL,
  queue_no               INT UNSIGNED      NOT NULL COMMENT 'Restarts at 1 every day',
  queue_code             VARCHAR(24)       NOT NULL COMMENT 'Printed number, e.g. R-1205-001',
  patient_id             INT UNSIGNED      NOT NULL,
  service_id             SMALLINT UNSIGNED NOT NULL,
  room_id                SMALLINT UNSIGNED NOT NULL,
  priority               ENUM('Emergency','Priority','Regular') NOT NULL DEFAULT 'Regular',
  priority_reason        VARCHAR(60)       NULL COMMENT 'Senior citizen, PWD, Pregnant, ...',
  status                 ENUM('Waiting','On Hold','Called','Serving','Completed','Skipped','Cancelled')
                                           NOT NULL DEFAULT 'Waiting',
  status_note            VARCHAR(160)      NULL,
  sms_opt_in             TINYINT(1)        NOT NULL DEFAULT 0,
  sms_consent_at         DATETIME          NULL,
  claim_code             CHAR(8)           NOT NULL COMMENT 'Printed on the ticket, required to claim results',
  ahead_at_registration  SMALLINT UNSIGNED NOT NULL DEFAULT 0,
  queue_time             DATETIME          NOT NULL COMMENT 'Ordering time, reset when sent back to the queue',
  registered_at          DATETIME          NOT NULL,
  registered_by          INT UNSIGNED      NULL,
  first_called_at        DATETIME          NULL COMMENT 'Never cleared, used for waiting-time reports',
  last_called_at         DATETIME          NULL,
  call_count             TINYINT UNSIGNED  NOT NULL DEFAULT 0,
  called_by              INT UNSIGNED      NULL,
  serving_started_at     DATETIME          NULL,
  completed_at           DATETIME          NULL,
  completed_by           INT UNSIGNED      NULL,
  closed_at              DATETIME          NULL COMMENT 'When skipped or cancelled',
  reminder_queued_at     DATETIME          NULL,
  updated_at             DATETIME          NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (visit_id),
  UNIQUE KEY uq_visits_day_number (visit_date, queue_no),
  UNIQUE KEY uq_visits_day_code (visit_date, queue_code),
  UNIQUE KEY uq_visits_claim_code (claim_code),
  KEY idx_visits_queue (status, room_id, queue_time),
  KEY idx_visits_date (visit_date, status),
  KEY idx_visits_registered (registered_at),
  KEY idx_visits_patient (patient_id),
  KEY idx_visits_service (service_id),
  KEY idx_visits_room (room_id),
  KEY idx_visits_registered_by (registered_by),
  KEY idx_visits_called_by (called_by),
  KEY idx_visits_completed_by (completed_by),
  CONSTRAINT fk_visits_patient       FOREIGN KEY (patient_id)    REFERENCES patients (patient_id),
  CONSTRAINT fk_visits_service       FOREIGN KEY (service_id)    REFERENCES services (service_id),
  CONSTRAINT fk_visits_room          FOREIGN KEY (room_id)       REFERENCES rooms (room_id),
  CONSTRAINT fk_visits_registered_by FOREIGN KEY (registered_by) REFERENCES users (user_id) ON DELETE SET NULL,
  CONSTRAINT fk_visits_called_by     FOREIGN KEY (called_by)     REFERENCES users (user_id) ON DELETE SET NULL,
  CONSTRAINT fk_visits_completed_by  FOREIGN KEY (completed_by)  REFERENCES users (user_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- exam_results: result release tracking, one row per completed visit
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS exam_results (
  result_id             INT UNSIGNED NOT NULL AUTO_INCREMENT,
  visit_id              INT UNSIGNED NOT NULL,
  status                ENUM('Processing','Ready for Release','Released') NOT NULL DEFAULT 'Processing',
  processing_at         DATETIME     NOT NULL,
  ready_at              DATETIME     NULL,
  ready_by              INT UNSIGNED NULL,
  released_at           DATETIME     NULL,
  released_by           INT UNSIGNED NULL,
  released_to           VARCHAR(100) NULL COMMENT 'Name of the person who claimed the result',
  release_verification  ENUM('Claim code','Valid ID') NULL,
  remarks               VARCHAR(255) NULL,
  PRIMARY KEY (result_id),
  UNIQUE KEY uq_results_visit (visit_id),
  KEY idx_results_status (status, ready_at),
  KEY idx_results_ready_by (ready_by),
  KEY idx_results_released_by (released_by),
  CONSTRAINT fk_results_visit       FOREIGN KEY (visit_id)    REFERENCES visits (visit_id) ON DELETE CASCADE,
  CONSTRAINT fk_results_ready_by    FOREIGN KEY (ready_by)    REFERENCES users (user_id) ON DELETE SET NULL,
  CONSTRAINT fk_results_released_by FOREIGN KEY (released_by) REFERENCES users (user_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- emergency_cases: room_id NULL = whole department
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS emergency_cases (
  emergency_id      INT UNSIGNED      NOT NULL AUTO_INCREMENT,
  room_id           SMALLINT UNSIGNED NULL,
  trigger_visit_id  INT UNSIGNED      NULL COMMENT 'Emergency patient whose completion ends the case',
  activated_at      DATETIME          NOT NULL,
  activated_by      INT UNSIGNED      NULL,
  deactivated_at    DATETIME          NULL,
  deactivated_by    INT UNSIGNED      NULL,
  end_reason        VARCHAR(100)      NULL,
  PRIMARY KEY (emergency_id),
  KEY idx_emergency_open (deactivated_at, room_id),
  KEY idx_emergency_room (room_id),
  KEY idx_emergency_visit (trigger_visit_id),
  KEY idx_emergency_activated_by (activated_by),
  KEY idx_emergency_deactivated_by (deactivated_by),
  CONSTRAINT fk_emergency_room           FOREIGN KEY (room_id)          REFERENCES rooms (room_id),
  CONSTRAINT fk_emergency_visit          FOREIGN KEY (trigger_visit_id) REFERENCES visits (visit_id) ON DELETE SET NULL,
  CONSTRAINT fk_emergency_activated_by   FOREIGN KEY (activated_by)     REFERENCES users (user_id) ON DELETE SET NULL,
  CONSTRAINT fk_emergency_deactivated_by FOREIGN KEY (deactivated_by)   REFERENCES users (user_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- sms_outbox: every SMS is queued here and sent by ONE background worker.
-- dedupe_key is UNIQUE, so a reminder or notice can only be queued once.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sms_outbox (
  sms_id           INT UNSIGNED     NOT NULL AUTO_INCREMENT,
  visit_id         INT UNSIGNED     NULL,
  recipient        VARCHAR(16)      NOT NULL,
  message_type     ENUM('Patient Called','Emergency Notice','Queue Reminder','Result Ready','Test Message') NOT NULL,
  message          VARCHAR(160)     NOT NULL,
  dedupe_key       VARCHAR(64)      NULL,
  send_priority    TINYINT UNSIGNED NOT NULL DEFAULT 5 COMMENT '1 = send first',
  status           ENUM('Queued','Sending','Sent','Simulated','Failed','Cancelled') NOT NULL DEFAULT 'Queued',
  attempts         TINYINT UNSIGNED NOT NULL DEFAULT 0,
  next_attempt_at  DATETIME         NOT NULL,
  last_error       VARCHAR(255)     NULL,
  created_at       DATETIME         NOT NULL,
  created_by       INT UNSIGNED     NULL COMMENT 'NULL = queued automatically by the system',
  sent_at          DATETIME         NULL,
  PRIMARY KEY (sms_id),
  UNIQUE KEY uq_sms_dedupe (dedupe_key),
  KEY idx_sms_due (status, next_attempt_at, send_priority),
  KEY idx_sms_visit (visit_id),
  KEY idx_sms_created (created_at),
  KEY idx_sms_created_by (created_by),
  CONSTRAINT fk_sms_visit      FOREIGN KEY (visit_id)   REFERENCES visits (visit_id) ON DELETE SET NULL,
  CONSTRAINT fk_sms_created_by FOREIGN KEY (created_by) REFERENCES users (user_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- staff_assignments: who works which shift (and room) on a date
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS staff_assignments (
  assignment_id    INT UNSIGNED      NOT NULL AUTO_INCREMENT,
  assignment_date  DATE              NOT NULL,
  shift_name       VARCHAR(40)       NOT NULL,
  user_id          INT UNSIGNED      NOT NULL,
  room_id          SMALLINT UNSIGNED NULL,
  assigned_by      INT UNSIGNED      NULL,
  updated_at       DATETIME          NOT NULL,
  PRIMARY KEY (assignment_id),
  UNIQUE KEY uq_assignment (assignment_date, shift_name, user_id),
  KEY idx_assignment_user (user_id, assignment_date),
  KEY idx_assignment_room (room_id),
  KEY idx_assignment_by (assigned_by),
  CONSTRAINT fk_assignment_user FOREIGN KEY (user_id)     REFERENCES users (user_id) ON DELETE CASCADE,
  CONSTRAINT fk_assignment_room FOREIGN KEY (room_id)     REFERENCES rooms (room_id) ON DELETE SET NULL,
  CONSTRAINT fk_assignment_by   FOREIGN KEY (assigned_by) REFERENCES users (user_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- activity_logs: read-only audit trail. Username and name are copied so
-- the history survives if an account is deleted. actor 'system' = automatic.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS activity_logs (
  log_id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  created_at       DATETIME        NOT NULL,
  user_id          INT UNSIGNED    NULL,
  actor_username   VARCHAR(50)     NOT NULL,
  actor_full_name  VARCHAR(100)    NOT NULL,
  activity_type    VARCHAR(40)     NOT NULL,
  description      VARCHAR(255)    NOT NULL,
  visit_id         INT UNSIGNED    NULL,
  queue_code       VARCHAR(12)     NULL,
  ip_address       VARCHAR(45)     NULL,
  PRIMARY KEY (log_id),
  KEY idx_activity_created (created_at),
  KEY idx_activity_user (user_id, created_at),
  KEY idx_activity_type (activity_type, created_at),
  KEY idx_activity_visit (visit_id),
  CONSTRAINT fk_activity_user  FOREIGN KEY (user_id)  REFERENCES users (user_id) ON DELETE SET NULL,
  CONSTRAINT fk_activity_visit FOREIGN KEY (visit_id) REFERENCES visits (visit_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- auth_events: logins, failed logins, lockouts, password changes
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS auth_events (
  event_id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  created_at          DATETIME        NOT NULL,
  user_id             INT UNSIGNED    NULL,
  username_attempted  VARCHAR(50)     NOT NULL,
  event_type          ENUM('Login','Logout','Login Failed','Account Locked','Password Changed',
                           'Password Reset','Session Expired') NOT NULL,
  ip_address          VARCHAR(45)     NULL,
  user_agent          VARCHAR(255)    NULL,
  PRIMARY KEY (event_id),
  KEY idx_auth_created (created_at),
  KEY idx_auth_user (user_id, created_at),
  CONSTRAINT fk_auth_user FOREIGN KEY (user_id) REFERENCES users (user_id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------
-- app_locks: rows locked with SELECT ... FOR UPDATE to serialize
-- department-wide actions (for example emergency activation)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS app_locks (
  lock_name  VARCHAR(40) NOT NULL,
  PRIMARY KEY (lock_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- =====================================================================
-- Views (handy in phpMyAdmin and used by the reports)
-- =====================================================================

CREATE OR REPLACE VIEW v_visit_details AS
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

CREATE OR REPLACE VIEW v_daily_summary AS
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

CREATE OR REPLACE VIEW v_monthly_totals AS
SELECT
  YEAR(visit_date) AS report_year,
  MONTH(visit_date) AS report_month,
  COUNT(*) AS total_visits,
  SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS completed
FROM visits
GROUP BY YEAR(visit_date), MONTH(visit_date);

-- =====================================================================
-- Seed data
-- =====================================================================

INSERT IGNORE INTO schema_version (version, applied_at, description)
VALUES (2, CURRENT_TIMESTAMP, 'RQMS v2 initial schema');
INSERT IGNORE INTO schema_version (version, applied_at, description)
VALUES (3, CURRENT_TIMESTAMP, 'Service-specific date-based queue numbers');

INSERT IGNORE INTO app_locks (lock_name) VALUES ('emergency');

-- Passwords: admin = Admin@2026, staff = Staff@2026 (scrypt hashes).
-- must_change_password = 1 forces a new password at first login.
INSERT IGNORE INTO users
  (user_id, username, password_hash, full_name, role, is_active, must_change_password)
VALUES
  (1, 'admin', 'scrypt:32768:8:1$C1nHjRVom9P0l7n3$f1a01bf6b2b927797703a845744351f489251fca4765f0de51afb716e90965d479de04dce9842b3bf6f4b6d04db63808de7b463d13b956fd18ef2a9454cb67fb',
   'Maria Santos', 'Admin', 1, 1),
  (2, 'staff', 'scrypt:32768:8:1$Pppqv6DcCBpFUb0e$d698448edcf94d407ffc3b0b3c0cd7e6f414a9193a89735c465cd649857e96e69bc76d3b2452a624f2a79cda395a81397c41dc32985957449c335e8cc8989f0e',
   'Juan Dela Cruz', 'Staff', 1, 1);

INSERT IGNORE INTO services (service_id, service_name) VALUES
  (1, 'X-Ray'),
  (2, 'Ultrasound'),
  (3, 'CT Scan'),
  (4, 'MRI'),
  (5, 'Mammography'),
  (6, 'Fluoroscopy');

INSERT IGNORE INTO rooms (room_id, room_name, default_service_id, display_order) VALUES
  (1, 'X-Ray Room 1', 1, 1),
  (2, 'X-Ray Room 2', 1, 2),
  (3, 'Ultrasound Room', 2, 3),
  (4, 'CT Scan Room', 3, 4),
  (5, 'MRI Room', 4, 5),
  (6, 'Mammography Room', 5, 6),
  (7, 'Fluoroscopy Room', 6, 7);
