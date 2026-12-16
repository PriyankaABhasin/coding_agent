from typing import List, Optional
from app.db import db_connection, db_transaction
from app.schemas import ProviderCreate, ProviderResponse
from datetime import datetime


def create_provider(provider: ProviderCreate) -> ProviderResponse:
    with db_transaction() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """INSERT INTO provider (name, role, color, is_active) VALUES (?, ?, ?, ?)""",
            (provider.name, provider.role, provider.color, 1 if provider.is_active else 0)
        )
        provider_id = cursor.lastrowid
        cursor.execute("SELECT * FROM provider WHERE id = ?", (provider_id,))
        row = cursor.fetchone()
        return _row_to_provider(row)


def get_provider(provider_id: int) -> Optional[ProviderResponse]:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM provider WHERE id = ?", (provider_id,))
        row = cursor.fetchone()
        if row:
            return _row_to_provider(row)
        return None


def list_providers() -> List[ProviderResponse]:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM provider ORDER BY name")
        rows = cursor.fetchall()
        return [_row_to_provider(row) for row in rows]


def _row_to_provider(row) -> ProviderResponse:
    return ProviderResponse(
        id=row['id'],
        name=row['name'],
        role=row['role'],
        color=row['color'],
        is_active=bool(row['is_active']),
        created_at=datetime.fromisoformat(row['created_at'].replace('Z', '+00:00'))
    )
