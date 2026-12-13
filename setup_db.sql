-- setup_db.sql
-- Creates the database, the one table, and a limited database user.
--
-- HOW TO USE (on your server):
--   1. Copy this file to your home folder so your password never lands in the project:
--        cp setup_db.sql ~/setup_db_private.sql
--   2. Open the copy and replace PASTE_YOUR_PASSWORD_HERE with your password:
--        nano ~/setup_db_private.sql
--   3. Run it as the MariaDB admin:
--        sudo mariadb < ~/setup_db_private.sql
--   4. Delete the copy:
--        rm ~/setup_db_private.sql
--
-- Safe to run more than once: every statement uses IF NOT EXISTS.

CREATE DATABASE IF NOT EXISTS econ
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE econ;

-- One row = one value of one series on one date.
-- The PRIMARY KEY (series_code, obs_date) does two jobs:
--   1. It stops duplicate rows (each series can have only one value per date).
--   2. It is an index, so looking up a series by date is fast: O(log N) instead of
--      reading the whole table, O(N).
CREATE TABLE IF NOT EXISTS observations (
  series_code VARCHAR(20)    NOT NULL,           -- e.g. DGS10, BTC-USD
  obs_date    DATE           NOT NULL,           -- the date the value is for
  value       DECIMAL(20,6)  NOT NULL,           -- the number itself
  source      VARCHAR(10)    NOT NULL,           -- 'fred' or 'yahoo'
  fetched_at  TIMESTAMP      NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (series_code, obs_date),
  -- A second index for queries that filter by date across all series
  -- (export_json.py does this when it pulls chart history).
  INDEX idx_obs_date (obs_date)
);

-- A user that can ONLY read and write rows in the econ database, and can only
-- connect from this machine. It cannot drop tables, create users, or see other
-- databases. This is the "least privilege" rule.
CREATE USER IF NOT EXISTS 'econ_user'@'localhost' IDENTIFIED BY 'PASTE_YOUR_PASSWORD_HERE';
GRANT SELECT, INSERT, UPDATE ON econ.* TO 'econ_user'@'localhost';
FLUSH PRIVILEGES;
