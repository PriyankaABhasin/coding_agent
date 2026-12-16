# Dental Clinic Booking System

A lightweight booking application where patients select available time slots for dental appointments and clinic staff manage the calendar (create slots, view bookings, cancel/reschedule). Built with FastAPI and raw SQLite.

**Stack:** Python 3.11, FastAPI, SQLite (stdlib sqlite3, raw SQL, no ORM), Uvicorn

## Requirements
- Patients can view available time slots for a given date range
- Patients can book an available slot by providing name, email, phone, and optional notes
- Patients receive a booking confirmation with appointment details
- Patients can cancel their own booking using a confirmation token
- Staff can create single or recurring time slots for specific providers
- Staff can view all appointments (booked and available) for a date range
- Staff can cancel or reschedule any appointment
- Staff can block out time (unavailable) for a provider
- No double-booking: a slot can only be booked by one patient
- Slots have a provider (dentist/hygienist), start time, end time, and service type
- Appointments store patient contact info and status (booked, cancelled, completed, no-show)

## User flows
1. Patient flow: View availability → Select slot → Enter details → Confirm booking → Receive confirmation token
2. Patient cancellation: Enter confirmation token + email → View booking → Confirm cancellation
3. Staff flow: Login → View calendar (day/week) → Create/edit/delete slots → View patient bookings → Cancel/reschedule appointments → Block provider time

## Components
- **api**: FastAPI application factory, routing, middleware, dependency injection for DB connection
- **db**: SQLite connection management, schema initialization, raw SQL query helpers, transaction handling
- **schemas**: Pydantic models for request/response validation and serialization
- **services.slots**: Business logic for slot CRUD, recurrence expansion, availability queries, conflict detection
- **services.appointments**: Booking, cancellation, rescheduling, status transitions, confirmation token generation/validation
- **services.providers**: Provider (dentist/hygienist) CRUD and schedule association
- **auth**: Simple staff authentication via API key header; patient auth via confirmation token
- **utils.datetime**: Timezone-aware datetime parsing, formatting, recurrence rule handling (weekly/daily), slot alignment

## Data entities
### provider
- `id`: integer, primary key, autoincrement
- `name`: string, not null, max 100
- `role`: string, not null, max 50 (e.g., 'dentist', 'hygienist')
- `color`: string, nullable, max 7 (hex color for calendar UI)
- `is_active`: boolean, not null, default 1
- `created_at`: datetime, not null, default CURRENT_TIMESTAMP
- relation: time_slot: one-to-many
- relation: appointment: one-to-many
### time_slot
- `id`: integer, primary key, autoincrement
- `provider_id`: integer, not null, foreign key to provider(id)
- `start_at`: datetime, not null, timezone-aware (UTC stored)
- `end_at`: datetime, not null, timezone-aware (UTC stored)
- `service_type`: string, not null, max 100 (e.g., 'cleaning', 'checkup', 'filling')
- `is_recurring`: boolean, not null, default 0
- `recurrence_rule`: string, nullable, max 200 (RRULE string, e.g., 'FREQ=WEEKLY;BYDAY=MO,WE,FR')
- `recurrence_end`: datetime, nullable (when recurring series ends)
- `is_blocked`: boolean, not null, default 0 (staff-blocked time, not bookable)
- `max_patients`: integer, not null, default 1
- `created_at`: datetime, not null, default CURRENT_TIMESTAMP
- relation: provider: many-to-one
- relation: appointment: one-to-many
### appointment
- `id`: integer, primary key, autoincrement
- `time_slot_id`: integer, not null, foreign key to time_slot(id)
- `provider_id`: integer, not null, foreign key to provider(id) (denormalized for queries)
- `patient_name`: string, not null, max 150
- `patient_email`: string, not null, max 255
- `patient_phone`: string, not null, max 30
- `patient_notes`: text, nullable
- `status`: string, not null, max 20, default 'booked' (booked, cancelled, completed, no_show)
- `confirmation_token`: string, not null, unique, max 64 (URL-safe token for patient self-service)
- `booked_at`: datetime, not null, default CURRENT_TIMESTAMP
- `cancelled_at`: datetime, nullable
- `cancelled_by`: string, nullable, max 20 (patient|staff)
- `completed_at`: datetime, nullable
- relation: time_slot: many-to-one
- relation: provider: many-to-one

## API endpoints
- `GET /availability`: List available (bookable) time slots for a date range, optionally filtered by provider and service type (public)
- `POST /appointments`: Book an available time slot (public)
- `GET /appointments/{confirmation_token}`: Retrieve appointment details by confirmation token (patient self-service) (public)
- `DELETE /appointments/{confirmation_token}`: Cancel appointment by confirmation token (patient self-service) (public)
- `GET /staff/slots`: Staff: list all time slots (bookable, booked, blocked) for a date range with booking counts
- `POST /staff/slots`: Staff: create a time slot (single or recurring)
- `PATCH /staff/slots/{slot_id}`: Staff: update a time slot (non-recurring only; for recurring, delete and recreate)
- `DELETE /staff/slots/{slot_id}`: Staff: delete a time slot (cascades to future recurring instances if recurring parent)
- `PATCH /staff/appointments/{appointment_id}`: Staff: update appointment status (cancel, complete, mark no-show) or reschedule to another slot
- `GET /staff/providers`: Staff: list all providers
- `POST /staff/providers`: Staff: create a provider

## Non-functional
- All datetime values stored in UTC, returned in ISO 8601 with timezone offset
- SQLite database file path configurable via environment variable (default: ./data/clinic.db)
- API key for staff endpoints passed via 'X-API-Key' header, validated against env var STAFF_API_KEY
- Confirmation tokens are cryptographically random (secrets.token_urlsafe(32))
- Database schema initialized on startup via CREATE TABLE IF NOT EXISTS
- Indexes on time_slot(start_at, provider_id), appointment(confirmation_token), appointment(time_slot_id)
- Concurrency: SQLite WAL mode enabled; FastAPI runs single-process (no horizontal scaling needed for small clinic)
- Input validation via Pydantic v2 on all request bodies and query params
- Error responses follow consistent shape: { "detail": "message", "code": "ERROR_CODE" }
- CORS enabled for local frontend development (configurable origins)
- Request logging via middleware (method, path, status, duration)

## Open questions
- Should patients be able to reschedule their own booking (not just cancel)?
- Are there multiple clinic locations, or just one?
- Should the system send email/SMS confirmations and reminders? If so, via what provider?
- Is there a need for patient accounts (login/password) or is token-based sufficient?
- What timezone should the clinic operate in? (Default assumption: clinic local timezone, stored as UTC)
- Are there different appointment durations per service type, or is slot length flexible?
- Should staff be able to add/edit patient notes on an appointment?
- Is there a need for waitlist functionality when slots are full?
- Should recurring slots support exceptions (skip specific dates)?
- What is the retention policy for cancelled/completed appointments?
