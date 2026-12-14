-- =====================================================================
-- Optional but recommended: a least-privilege MySQL account for the app.
-- Run AFTER rqms_v2.sql, in phpMyAdmin's SQL tab, as root.
-- 1. Replace BOTH passwords below with your own strong password.
-- 2. Put the same values in .env:  MYSQL_USER=rqms_app  MYSQL_PASSWORD=...
-- The app can then read and write data but cannot drop or alter tables.
-- =====================================================================

CREATE USER IF NOT EXISTS 'rqms_app'@'localhost' IDENTIFIED BY 'Change-This-Password-1';
CREATE USER IF NOT EXISTS 'rqms_app'@'127.0.0.1' IDENTIFIED BY 'Change-This-Password-1';

GRANT SELECT, INSERT, UPDATE, DELETE ON `rqms_v2`.* TO 'rqms_app'@'localhost';
GRANT SELECT, INSERT, UPDATE, DELETE ON `rqms_v2`.* TO 'rqms_app'@'127.0.0.1';

FLUSH PRIVILEGES;

-- Also give the XAMPP root account a password (Security tab in phpMyAdmin,
-- or: ALTER USER 'root'@'localhost' IDENTIFIED BY 'your-root-password';)
-- and update phpMyAdmin's config.inc.php if you do.
