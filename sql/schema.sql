CREATE DATABASE IF NOT EXISTS outbreak_ews
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE outbreak_ews;

-- drop in dependency order so the script can be re-run safely
DROP TABLE IF EXISTS prediction_history;
DROP TABLE IF EXISTS alerts;
DROP TABLE IF EXISTS forecasts;
DROP TABLE IF EXISTS model_runs;
DROP TABLE IF EXISTS risk_thresholds;
DROP TABLE IF EXISTS weather_weekly;
DROP TABLE IF EXISTS cases_weekly;
DROP TABLE IF EXISTS districts;

CREATE TABLE districts (
  id          SMALLINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  name        VARCHAR(60) NOT NULL,
  short_name  VARCHAR(14) NOT NULL,
  state       VARCHAR(40) NOT NULL DEFAULT 'Gujarat',
  grid_row    TINYINT UNSIGNED NOT NULL,
  grid_col    TINYINT UNSIGNED NOT NULL,
  population  INT UNSIGNED NULL,
  UNIQUE KEY uq_district (state, name)
) ENGINE=InnoDB;

CREATE TABLE cases_weekly (
  id           INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  district_id  SMALLINT UNSIGNED NOT NULL,
  disease      ENUM('dengue','malaria') NOT NULL,
  year         SMALLINT UNSIGNED NOT NULL,
  epi_week     TINYINT UNSIGNED NOT NULL,
  week_start   DATE NOT NULL,
  cases        INT UNSIGNED NOT NULL DEFAULT 0,
  source       VARCHAR(40) NULL,                -- 'IDSP' or 'state bulletin'
  UNIQUE KEY uq_case (district_id, disease, year, epi_week),
  KEY ix_case_week (disease, week_start),
  CONSTRAINT fk_case_district FOREIGN KEY (district_id) REFERENCES districts(id)
) ENGINE=InnoDB;

CREATE TABLE weather_weekly (
  id            INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  district_id   SMALLINT UNSIGNED NOT NULL,
  year          SMALLINT UNSIGNED NOT NULL,
  epi_week      TINYINT UNSIGNED NOT NULL,
  week_start    DATE NOT NULL,
  rainfall_mm   DECIMAL(7,2) NULL,
  temp_avg_c    DECIMAL(5,2) NULL,
  temp_min_c    DECIMAL(5,2) NULL,
  temp_max_c    DECIMAL(5,2) NULL,
  humidity_pct  DECIMAL(5,2) NULL,
  UNIQUE KEY uq_weather (district_id, year, epi_week),
  KEY ix_weather_week (week_start),
  CONSTRAINT fk_weather_district FOREIGN KEY (district_id) REFERENCES districts(id)
) ENGINE=InnoDB;

CREATE TABLE risk_thresholds (
  district_id  SMALLINT UNSIGNED NOT NULL,
  disease      ENUM('dengue','malaria') NOT NULL,
  medium_min   INT UNSIGNED NOT NULL,           -- forecast >= this  -> Medium
  high_min     INT UNSIGNED NOT NULL,           -- forecast >= this  -> High
  updated_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (district_id, disease),
  CONSTRAINT fk_thr_district FOREIGN KEY (district_id) REFERENCES districts(id)
) ENGINE=InnoDB;

CREATE TABLE model_runs (
  id            INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  disease       ENUM('dengue','malaria') NOT NULL,
  model_name    VARCHAR(60) NOT NULL,           -- e.g. 'NegBinomial', 'RandomForest'
  purpose       ENUM('forecast','classifier') NOT NULL,
  trained_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  train_from    DATE NULL,
  train_to      DATE NULL,
  test_from     DATE NULL,
  test_to       DATE NULL,
  mae           DECIMAL(10,3) NULL,
  rmse          DECIMAL(10,3) NULL,
  accuracy      DECIMAL(5,4) NULL,
  metrics_json  LONGTEXT NULL,                  -- confusion matrix, CV scores
  is_active     TINYINT(1) NOT NULL DEFAULT 0,
  KEY ix_run_active (disease, purpose, is_active)
) ENGINE=InnoDB;

CREATE TABLE forecasts (
  id               INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  district_id      SMALLINT UNSIGNED NOT NULL,
  disease          ENUM('dengue','malaria') NOT NULL,
  year             SMALLINT UNSIGNED NOT NULL,
  epi_week         TINYINT UNSIGNED NOT NULL,   -- the week being forecast
  week_start       DATE NOT NULL,
  predicted_cases  DECIMAL(10,2) NOT NULL,
  risk_level       ENUM('low','med','high') NOT NULL,
  prob_low         DECIMAL(5,4) NULL,
  prob_med         DECIMAL(5,4) NULL,
  prob_high        DECIMAL(5,4) NULL,
  model_run_id     INT UNSIGNED NULL,
  generated_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_fc (district_id, disease, year, epi_week, model_run_id),
  KEY ix_fc_week (disease, week_start),
  CONSTRAINT fk_fc_district FOREIGN KEY (district_id) REFERENCES districts(id),
  CONSTRAINT fk_fc_run FOREIGN KEY (model_run_id) REFERENCES model_runs(id)
) ENGINE=InnoDB;

CREATE TABLE alerts (
  id              INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  district_id     SMALLINT UNSIGNED NOT NULL,
  disease         ENUM('dengue','malaria') NOT NULL,
  year            SMALLINT UNSIGNED NOT NULL,
  epi_week        TINYINT UNSIGNED NOT NULL,
  level           ENUM('med','high') NOT NULL,
  forecast_cases  DECIMAL(10,2) NOT NULL,
  change_pct      DECIMAL(7,2) NULL,
  message         VARCHAR(255) NULL,
  status          ENUM('open','acknowledged','closed') NOT NULL DEFAULT 'open',
  created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_alert (district_id, disease, year, epi_week),
  KEY ix_alert_status (status, created_at),
  CONSTRAINT fk_alert_district FOREIGN KEY (district_id) REFERENCES districts(id)
) ENGINE=InnoDB;

CREATE TABLE prediction_history (
  id                INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  district_id       SMALLINT UNSIGNED NOT NULL,
  disease           ENUM('dengue','malaria') NOT NULL,
  rainfall_mm       DECIMAL(7,2) NULL,
  temp_avg_c        DECIMAL(5,2) NULL,
  humidity_pct      DECIMAL(5,2) NULL,
  last_week_cases   INT UNSIGNED NULL,
  inputs_json       LONGTEXT NULL,              -- full feature vector sent to the model
  predicted_cases   DECIMAL(10,2) NOT NULL,
  risk_level        ENUM('low','med','high') NOT NULL,
  prob_low          DECIMAL(5,4) NULL,
  prob_med          DECIMAL(5,4) NULL,
  prob_high         DECIMAL(5,4) NULL,
  model_run_id      INT UNSIGNED NULL,
  note              VARCHAR(255) NULL,
  KEY ix_hist_time (created_at),
  KEY ix_hist_filter (disease, risk_level),
  CONSTRAINT fk_hist_district FOREIGN KEY (district_id) REFERENCES districts(id),
  CONSTRAINT fk_hist_run FOREIGN KEY (model_run_id) REFERENCES model_runs(id)
) ENGINE=InnoDB;