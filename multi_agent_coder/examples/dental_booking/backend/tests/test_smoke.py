"""End-to-end smoke test: staff publish slots, a patient books, double-booking is refused, the patient cancels."""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("STAFF_API_KEY", "k")
    from app.config import get_settings
    get_settings.cache_clear()
    from fastapi.testclient import TestClient
    from app.main import create_app
    with TestClient(create_app()) as c:
        yield c


STAFF = {"X-API-Key": "k"}
PATIENT = {"patient_name": "Asha", "patient_email": "asha@example.com", "patient_phone": "+911234567890"}


def slot_times(day=2, hour=9):
    d = (datetime.now(timezone.utc) + timedelta(days=day)).replace(hour=hour, minute=0, second=0, microsecond=0)
    return d.strftime("%Y-%m-%dT%H:%M:%SZ"), (d + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_slot(client, **kw):
    pid = client.post("/staff/providers", json={"name": "Dr. Rao", "role": "dentist"}, headers=STAFF).json()["id"]
    s, e = slot_times(**kw)
    r = client.post("/staff/slots", json={"provider_id": pid, "start_at": s, "end_at": e, "service_type": "checkup"}, headers=STAFF)
    assert r.status_code == 201, r.text
    return r.json()["slot_ids"][0], s


def avail(client):
    f = (datetime.now(timezone.utc)).strftime("%Y-%m-%dT00:00:00Z")
    t = (datetime.now(timezone.utc) + timedelta(days=10)).strftime("%Y-%m-%dT00:00:00Z")
    return client.get("/availability", params={"from": f, "to": t}).json()["slots"]


def test_staff_endpoints_need_the_key(client):
    assert client.get("/staff/providers", headers={"X-API-Key": "wrong"}).status_code == 401


def test_book_double_book_cancel(client):
    slot_id, _ = make_slot(client)
    assert [s["id"] for s in avail(client)] == [slot_id]
    r = client.post("/appointments", json={"time_slot_id": slot_id, **PATIENT})
    assert r.status_code == 201, r.text
    token = r.json()["appointment"]["confirmation_token"]
    assert avail(client) == []
    r2 = client.post("/appointments", json={"time_slot_id": slot_id, **PATIENT, "patient_name": "Bob"})
    assert r2.status_code == 409 and r2.json()["code"] == "SLOT_UNAVAILABLE"
    assert client.get(f"/appointments/{token}").json()["status"] == "booked"
    bad = client.request("DELETE", f"/appointments/{token}", json={"patient_email": "evil@example.com"})
    assert bad.status_code == 400
    ok = client.request("DELETE", f"/appointments/{token}", json={"patient_email": PATIENT["patient_email"]})
    assert ok.status_code == 200
    assert [s["id"] for s in avail(client)] == [slot_id]


def test_overlapping_slots_and_unknown_slot(client):
    make_slot(client)
    s, e = slot_times()
    r = client.post("/staff/slots", json={"provider_id": 1, "start_at": s, "end_at": e, "service_type": "x"}, headers=STAFF)
    assert r.status_code == 409 and r.json()["code"] == "OVERLAP"
    assert client.post("/appointments", json={"time_slot_id": 999, **PATIENT}).status_code == 404


def test_staff_can_reschedule_and_complete(client):
    slot_id, _ = make_slot(client)
    s, e = slot_times(hour=11)
    slot2 = client.post("/staff/slots", json={"provider_id": 1, "start_at": s, "end_at": e, "service_type": "x"}, headers=STAFF).json()["slot_ids"][0]
    appt = client.post("/appointments", json={"time_slot_id": slot_id, **PATIENT}).json()["appointment"]["id"]
    assert client.patch(f"/staff/appointments/{appt}", json={"new_slot_id": slot2}, headers=STAFF).status_code == 200
    assert client.patch(f"/staff/appointments/{appt}", json={"status": "completed"}, headers=STAFF).status_code == 200
