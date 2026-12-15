"""Configuration. Secrets come from the environment, never from this file."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# A random key per process means sessions reset on restart, which is fine
# for local use and avoids ever shipping a fixed key.
SECRET_KEY = os.environ.get("CLINIC_SECRET_KEY") or os.urandom(32)

DATABASE = os.environ.get("CLINIC_DATABASE", str(BASE_DIR / "clinic.db"))
REPORTS_DIR = os.environ.get("CLINIC_REPORTS_DIR", str(BASE_DIR / "reports"))

# Password for the initial "admin" user; no admin user is created without it.
ADMIN_PASSWORD = os.environ.get("CLINIC_ADMIN_PASSWORD")
