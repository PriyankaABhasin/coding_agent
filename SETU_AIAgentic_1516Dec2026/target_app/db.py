"""SQLite access: one connection per request, schema and demo data."""

import sqlite3

from flask import g
from werkzeug.security import generate_password_hash

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS patients (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    dob TEXT NOT NULL,
    email TEXT,
    diagnosis TEXT,
    notes TEXT
);
"""

# Fictional people only.
DEMO_PATIENTS = [
    ("Ada Example", "1980-04-12", "ada@example.test", "A01.0", "Follow-up in 6 weeks"),
    ("Ben Sample", "1975-09-30", "ben@example.test", "B12.1", "Allergic to penicillin"),
    ("Cleo Placeholder", "1992-01-05", "cleo@example.test", "C07.2", ""),
]


def connect():
    conn = sqlite3.connect(config.DATABASE)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def get_db():
    if "db" not in g:
        g.db = connect()
    return g.db


def close_db(exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_app(app):
    app.teardown_appcontext(close_db)


def init_db():
    """Create the admin user (if a password is configured) and demo patients."""
    conn = connect()
    if config.ADMIN_PASSWORD and not conn.execute("SELECT 1 FROM users").fetchone():
        conn.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?)",
            ("admin", generate_password_hash(config.ADMIN_PASSWORD)),
        )
    if not conn.execute("SELECT 1 FROM patients").fetchone():
        conn.executemany(
            "INSERT INTO patients (name, dob, email, diagnosis, notes) VALUES (?, ?, ?, ?, ?)",
            DEMO_PATIENTS,
        )
    conn.commit()
    conn.close()
