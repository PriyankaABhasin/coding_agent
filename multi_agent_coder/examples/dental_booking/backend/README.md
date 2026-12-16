# Dental Clinic Booking System

A lightweight booking application where patients select available time slots for dental appointments and clinic staff manage the calendar.

## Stack
- Python 3.11
- FastAPI
- SQLite (stdlib sqlite3, raw SQL, no ORM)
- Uvicorn

## Setup
1. Create a virtual environment: `python -m venv .venv && source .venv/bin/activate`
2. Install dependencies: `pip install -r requirements.txt`
3. Set environment variables (see Configuration).
4. Run the server: `uvicorn app.main:app --reload`

## Configuration
Environment variables (can be set in a `.env` file):
- `DATABASE_PATH` - Path to SQLite database file (default: `./data/clinic.db`)
- `STAFF_API_KEY` - API key for staff endpoints (required)
- `CLINIC_TIMEZONE` - Clinic local timezone (default: `UTC`)
- `CORS_ORIGINS` - Comma-separated list of allowed CORS origins (default: `http://localhost:3000`)

## API Endpoints
### Patient
- `GET /availability` - List available time slots
- `POST /appointments` - Book a slot
- `GET /appointments/{confirmation_token}` - View appointment details
- `DELETE /appointments/{confirmation_token}` - Cancel appointment

### Staff (require `X-API-Key` header)
- `GET /staff/slots` - List all slots with booking info
- `POST /staff/slots` - Create slot(s)
- `PATCH /staff/slots/{slot_id}` - Update a slot
- `DELETE /staff/slots/{slot_id}` - Delete a slot
- `PATCH /staff/appointments/{appointment_id}` - Update appointment status or reschedule
- `GET /staff/providers` - List providers
- `POST /staff/providers` - Create provider

## Database
Schema is initialized on startup. Tables: `provider`, `time_slot`, `appointment`.
Indexes on `time_slot(start_at, provider_id)`, `appointment(confirmation_token)`, `appointment(time_slot_id)`.
SQLite runs in WAL mode for better concurrency.

## Authentication
- Staff: API key via `X-API-Key` header (validated against `STAFF_API_KEY` env var).
- Patient: Confirmation token (cryptographically random) returned on booking.

## Error Responses
All errors follow: `{ "detail": "message", "code": "ERROR_CODE" }`
