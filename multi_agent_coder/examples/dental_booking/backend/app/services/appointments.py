from typing import Optional
from app.repositories.appointments import (
    create_appointment,
    get_appointment_by_id,
    get_appointment_by_token,
    cancel_appointment_by_token,
    update_appointment
)
from app.schemas import AppointmentCreate, AppointmentResponse, AppointmentUpdate


def book_appointment(appointment: AppointmentCreate) -> AppointmentResponse:
    return create_appointment(appointment)


def get_appointment_by_token_service(confirmation_token: str) -> AppointmentResponse:
    appt = get_appointment_by_token(confirmation_token)
    if not appt:
        raise ValueError("Appointment not found")
    return appt


def cancel_appointment_service(confirmation_token: str, patient_email: str) -> AppointmentResponse:
    return cancel_appointment_by_token(confirmation_token, patient_email)


def update_appointment_service(appointment_id: int, update: AppointmentUpdate) -> AppointmentResponse:
    appt = get_appointment_by_id(appointment_id)
    if not appt:
        raise ValueError("Appointment not found")
    return update_appointment(appointment_id, update)
