from typing import List, Optional
from app.db import db_connection, db_transaction
from app.schemas import AppointmentCreate, AppointmentResponse, AppointmentUpdate
from datetime import datetime, timezone
import secrets


def _is_past(dt: datetime) -> bool:
    """Compare in UTC whether dt is in the past; a naive datetime is treated as UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt < datetime.now(timezone.utc)


def create_appointment(appointment: AppointmentCreate) -> AppointmentResponse:
    with db_transaction() as conn:
        cursor = conn.cursor()
        
        # Check slot exists and is bookable
        cursor.execute(
            """SELECT ts.*, p.name as provider_name 
               FROM time_slot ts
               JOIN provider p ON ts.provider_id = p.id
               WHERE ts.id = ?""",
            (appointment.time_slot_id,)
        )
        slot = cursor.fetchone()
        if not slot:
            raise ValueError("Slot not found")
        
        if slot['is_blocked']:
            raise ValueError("Slot is blocked")
        
        # Check if slot is in the past
        slot_start = datetime.fromisoformat(slot['start_at'].replace('Z', '+00:00'))
        if _is_past(slot_start):
            raise ValueError("Slot is in the past")
        
        # Count current bookings
        cursor.execute(
            "SELECT COUNT(*) as cnt FROM appointment WHERE time_slot_id = ? AND status = 'booked'",
            (appointment.time_slot_id,)
        )
        booked_count = cursor.fetchone()['cnt']
        if booked_count >= slot['max_patients']:
            raise ValueError("Slot fully booked")
        
        # Generate confirmation token
        confirmation_token = secrets.token_urlsafe(32)
        
        cursor.execute(
            """INSERT INTO appointment 
            (time_slot_id, provider_id, patient_name, patient_email, patient_phone, patient_notes, confirmation_token)
            VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                appointment.time_slot_id,
                slot['provider_id'],
                appointment.patient_name,
                appointment.patient_email,
                appointment.patient_phone,
                appointment.patient_notes,
                confirmation_token
            )
        )
        appt_id = cursor.lastrowid
        
        _result_id = appt_id

    # read back AFTER the transaction commits: another connection cannot see uncommitted rows
    return get_appointment_by_id(_result_id)


def get_appointment_by_id(appointment_id: int) -> Optional[AppointmentResponse]:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT a.*, p.name as provider_name, ts.start_at, ts.end_at, ts.service_type
               FROM appointment a
               JOIN provider p ON a.provider_id = p.id
               JOIN time_slot ts ON a.time_slot_id = ts.id
               WHERE a.id = ?""",
            (appointment_id,)
        )
        row = cursor.fetchone()
        if row:
            return _row_to_appointment_response(row)
        return None


def get_appointment_by_token(confirmation_token: str) -> Optional[AppointmentResponse]:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT a.*, p.name as provider_name, ts.start_at, ts.end_at, ts.service_type
               FROM appointment a
               JOIN provider p ON a.provider_id = p.id
               JOIN time_slot ts ON a.time_slot_id = ts.id
               WHERE a.confirmation_token = ?""",
            (confirmation_token,)
        )
        row = cursor.fetchone()
        if row:
            return _row_to_appointment_response(row)
        return None


def cancel_appointment_by_token(confirmation_token: str, patient_email: str) -> AppointmentResponse:
    with db_transaction() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM appointment WHERE confirmation_token = ?",
            (confirmation_token,)
        )
        row = cursor.fetchone()
        if not row:
            raise ValueError("Appointment not found")
        
        if row['patient_email'].lower() != patient_email.lower():
            raise ValueError("Email mismatch")
        
        if row['status'] in ('cancelled', 'completed'):
            raise ValueError("Appointment already cancelled or completed")
        
        cursor.execute(
            "UPDATE appointment SET status = 'cancelled', cancelled_at = datetime('now'), cancelled_by = 'patient' WHERE confirmation_token = ?",
            (confirmation_token,)
        )
        
        _result_id = row['id']

    # read back AFTER the transaction commits: another connection cannot see uncommitted rows
    return get_appointment_by_id(_result_id)


def update_appointment(appointment_id: int, update: AppointmentUpdate) -> AppointmentResponse:
    with db_transaction() as conn:
        cursor = conn.cursor()
        
        # Get existing appointment
        cursor.execute("SELECT * FROM appointment WHERE id = ?", (appointment_id,))
        row = cursor.fetchone()
        if not row:
            raise ValueError("Appointment not found")
        
        if update.status and update.new_slot_id:
            raise ValueError("Cannot set both status and new_slot_id")
        
        if update.status:
            # Validate status transition
            current_status = row['status']
            if current_status == 'cancelled' and update.status != 'cancelled':
                raise ValueError("Cannot change status of cancelled appointment")
            if current_status == 'completed' and update.status != 'completed':
                raise ValueError("Cannot change status of completed appointment")
            
            cursor.execute(
                "UPDATE appointment SET status = ?, cancelled_at = CASE WHEN ? = 'cancelled' THEN datetime('now') ELSE cancelled_at END, completed_at = CASE WHEN ? = 'completed' THEN datetime('now') ELSE completed_at END, cancelled_by = 'staff' WHERE id = ?",
                (update.status, update.status, update.status, appointment_id)
            )
        elif update.new_slot_id:
            # Reschedule
            # Check new slot exists and is bookable
            cursor.execute(
                """SELECT ts.*, p.name as provider_name 
                   FROM time_slot ts
                   JOIN provider p ON ts.provider_id = p.id
                   WHERE ts.id = ?""",
                (update.new_slot_id,)
            )
            new_slot = cursor.fetchone()
            if not new_slot:
                raise ValueError("New slot not found")
            
            if new_slot['is_blocked']:
                raise ValueError("New slot is blocked")
            
            # Check if new slot is in the past
            new_start = datetime.fromisoformat(new_slot['start_at'].replace('Z', '+00:00'))
            if _is_past(new_start):
                raise ValueError("New slot is in the past")
            
            # Count current bookings on new slot
            cursor.execute(
                "SELECT COUNT(*) as cnt FROM appointment WHERE time_slot_id = ? AND status = 'booked'",
                (update.new_slot_id,)
            )
            booked_count = cursor.fetchone()['cnt']
            if booked_count >= new_slot['max_patients']:
                raise ValueError("New slot fully booked")
            
            # Update appointment
            cursor.execute(
                "UPDATE appointment SET time_slot_id = ?, provider_id = ? WHERE id = ?",
                (update.new_slot_id, new_slot['provider_id'], appointment_id)
            )
        else:
            raise ValueError("No update provided")
        
        _result_id = appointment_id

    # read back AFTER the transaction commits: another connection cannot see uncommitted rows
    return get_appointment_by_id(_result_id)


def _row_to_appointment_response(row) -> AppointmentResponse:
    return AppointmentResponse(
        id=row['id'],
        confirmation_token=row['confirmation_token'],
        provider_name=row['provider_name'],
        start_at=datetime.fromisoformat(row['start_at'].replace('Z', '+00:00')),
        end_at=datetime.fromisoformat(row['end_at'].replace('Z', '+00:00')),
        service_type=row['service_type'],
        patient_name=row['patient_name'],
        patient_email=row['patient_email'],
        patient_phone=row['patient_phone'],
        patient_notes=row['patient_notes'],
        status=row['status']
    )
