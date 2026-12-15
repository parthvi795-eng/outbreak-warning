# Vector-Borne Disease Watch: dengue and malaria early warning (Gujarat)

Forecasts weekly dengue and malaria cases for Gujarat's 33 districts one week ahead and classifies each district
as Low, Medium or High risk. Flask, MySQL (XAMPP), Bootstrap grid, Chart.js, Select2, Flatpickr.
Models are trained with statsmodels and scikit-learn (in Colab, or from the Training page) and served in Flask
from exported coefficients using plain Python.

**Data status:** weather is real (Open-Meteo). Case counts are synthetic until real IDSP counts are loaded
(see "Using real case data"). Scores on synthetic data are not evidence of real-world accuracy.

## Setup (Windows, PowerShell)

```powershell
py -3.12 -m venv venv312
venv312\Scripts\activate
pip install -r requirements.txt
```

`.env` in the project root:

```
SECRET_KEY=change-me
DB_USER=root
DB_PASSWORD=
DB_HOST=127.0.0.1
DB_PORT=3306
DB_NAME=outbreak_ews
ADMIN_SECRET_TOKEN=<output of: python -c "import secrets; print(secrets.token_urlsafe(32))">
```

Start MySQL in the XAMPP Control Panel, then:

```powershell
$env:Path += ";C:\xampp\mysql\bin"
mysql -u root -e "source sql/schema.sql"
mysql -u root -e "source sql/seed_districts.sql"
```

## Run order (first time)

```powershell
python pipeline\01_fetch_weather.py          # real weather, resumable
python pipeline\02_make_synthetic_cases.py   # skip if you have a real cases_raw.csv
python pipeline\03_clean.py                  # writes data\processed\*.csv and cleaning_report.txt
python pipeline\04_load_mysql.py             # loads weather and cases, sets per-district thresholds
python pipeline\05_baseline_forecast.py      # baseline forecasts so the dashboard has data
```

Then get trained models, either way:

- **From the UI:** open `/admin/train`, enter the admin token, choose the dates and click Start retraining.
- **From Colab:** upload `cases_clean.csv` and `weather_clean.csv`, run all cells, copy `model_*.json` and
  `metrics.json` into `ml\artifacts` and `forecasts_model.csv` into `data\processed`.

```powershell
python pipeline\06_load_model.py             # trained forecasts, thresholds and metrics into MySQL
python ml\predict.py                         # prints MATCH for both diseases
python run.py                                # http://127.0.0.1:5000
python -m pytest -q
```

## Pages

| Page | Purpose |
|---|---|
| Dashboard | Status, risk map, alerts, trend vs. forecast, rainfall lag, model performance |
| Forecast | One district: forecast vs. actual, probabilities, rainfall, backtest ledger |
| Checklist | Enter recent cases and weather, get a forecast and risk level (saved to History) |
| History | Filter, page, inspect and export saved assessments as CSV |
| About | Data sources, method, limitations, model metrics |
| Training | Token-protected retraining with safety checks, backups and history |

## Retraining from the UI

- Needs `ADMIN_SECRET_TOKEN` (16+ characters). Five wrong tries lock that IP for 15 minutes.
- Training runs in a subprocess and writes to a staging folder. The new model replaces the old one only if it passes
  the checks (finite coefficients, 33 thresholds, pure-Python parity, MAE not far worse than repeating last week).
- Old files are backed up to `ml\artifacts\backups` (last 5 kept) and restored automatically if the MySQL load fails.
- If Application Control blocks statsmodels or scikit-learn, the page says so. Train in Colab instead.

## Using real case data

1. Put the counts in `data\raw\cases_raw.csv` with columns `district,disease,year,epi_week,cases,source`
   (`disease` is `dengue` or `malaria`; ISO year and week; `source` such as `IDSP`).
2. Do not run script 02 (it refuses to overwrite an existing file without `--force`).
3. Run `03_clean.py`, then `04_load_mysql.py`, then retrain from the Training page (or Colab).
4. The SYNTHETIC flag disappears automatically when no row has `source = SYNTHETIC`.

The training end date is stored in each model file (`train_end`), so the Checklist's district-level feature follows
whatever window the model was trained with.

## Notes

- `data\raw`, `.env`, `ml\artifacts\_staging` and `ml\artifacts\backups` are git-ignored.
- This is decision support. Confirm alerts in the field before acting.