# Dental clinic booking: generated example

Produced by the multi-agent coder from the brief *"A booking app for a small dental clinic: patients pick a time slot, staff manage the calendar"*
(architect + backend agents, model `nvidia/nemotron-3-ultra-550b-a55b:free` via OpenRouter, stack pinned to FastAPI + SQLite, raw SQL).
`architecture.md` / `architecture.json` are the architect's spec; `backend/` is the generated code **after the fixes below**.

## Run it

```bash
cd backend
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
export STAFF_API_KEY=choose-a-secret                    # PowerShell: $env:STAFF_API_KEY = "choose-a-secret"
uvicorn app.main:app --reload
```

Open http://localhost:8000/docs and try it. Staff endpoints need the header `X-API-Key: <STAFF_API_KEY>`. Typical flow:

1. `POST /staff/providers` `{"name": "Dr. Rao", "role": "dentist"}`
2. `POST /staff/slots` `{"provider_id": 1, "start_at": "2026-12-18T09:00:00Z", "end_at": "2026-12-18T09:30:00Z", "service_type": "checkup"}`
3. `GET /availability?from=2026-12-18T00:00:00Z&to=2026-12-19T00:00:00Z` (patients)
4. `POST /appointments` `{"time_slot_id": 1, "patient_name": "...", "patient_email": "...", "patient_phone": "..."}` returns a `confirmation_token`
5. `DELETE /appointments/{token}` with body `{"patient_email": "..."}` cancels it.

Tests: `pip install pytest httpx && python -m pytest tests`.

## What the generated code got wrong (fixed by hand here)

The first run crashed on every booking. A model-written backend was never executed by the pipeline, which is why these got through:

1. `requirements.txt` pinned versions with no wheels for current Python (pydantic 2.7.0), and omitted `email-validator` although `EmailStr` is used. Relaxed the pins and added `pydantic[email]`.
2. Booking compared a timezone-aware slot time with naive `datetime.utcnow()` -> `TypeError` on every booking. Added `_is_past()`.
3. About 30 `HTTPException(..., code="...")` calls: FastAPI's class has no `code` argument, so every error path became a 500. Added `app/errors.py` plus a handler returning the documented `{detail, code}`.
4. Booking, cancelling and staff updates read the row back through a second SQLite connection before the transaction committed (returned nothing, so the booking was saved but the request failed). Reads now happen after commit.

## Known gaps

- Staff endpoints called without the `X-API-Key` header return 422 (missing header), not 401.
- A slot with a *completed* appointment can be deleted (only `booked` ones block deletion).
- Auth is a single shared API key; there is no per-staff login, no reminders/notifications, and no frontend.
