import sqlite3
import os
from contextlib import contextmanager
from app.config import get_settings


def get_db_path() -> str:
    settings = get_settings()
    path = settings.database_path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def init_db() -> None:
    """Initialize database schema."""
    with db_connection() as conn:
        cursor = conn.cursor()
        # Enable WAL mode for better concurrency
        cursor.execute("PRAGMA journal_mode=WAL;")
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS provider (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            role TEXT NOT NULL,
            color TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );
        """)
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS time_slot (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_id INTEGER NOT NULL,
            start_at TEXT NOT NULL,
            end_at TEXT NOT NULL,
            service_type TEXT NOT NULL,
            is_recurring INTEGER NOT NULL DEFAULT 0,
            recurrence_rule TEXT,
            recurrence_end TEXT,
            is_blocked INTEGER NOT NULL DEFAULT 0,
            max_patients INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (provider_id) REFERENCES provider(id) ON DELETE CASCADE
        );
        """)
        
        cursor.execute("""
        CREATE TABLE IF NOT EXISTS appointment (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time_slot_id INTEGER NOT NULL,
            provider_id INTEGER NOT NULL,
            patient_name TEXT NOT NULL,
            patient_email TEXT NOT NULL,
            patient_phone TEXT NOT NULL,
            patient_notes TEXT,
            status TEXT NOT NULL DEFAULT 'booked',
            confirmation_token TEXT NOT NULL UNIQUE,
            booked_at TEXT NOT NULL DEFAULT (datetime('now')),
            cancelled_at TEXT,
            cancelled_by TEXT,
            completed_at TEXT,
            FOREIGN KEY (time_slot_id) REFERENCES time_slot(id) ON DELETE CASCADE,
            FOREIGN KEY (provider_id) REFERENCES provider(id) ON DELETE CASCADE
        );
        """)
        
        # Indexes
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_time_slot_start_provider ON time_slot(start_at, provider_id);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_appointment_token ON appointment(confirmation_token);")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_appointment_slot ON appointment(time_slot_id);")
        
        conn.commit()


@contextmanager
def db_connection():
    """Context manager for database connections."""
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def db_transaction():
    """Context manager for database transactions."""
    with db_connection() as conn:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
