from fastapi import APIRouter, status, Body
from app.errors import HTTPException
from app.services.appointments import book_appointment, get_appointment_by_token_service, cancel_appointment_service
from app.schemas import AppointmentCreate, AppointmentResponse, BookingResponse, CancelResponse, ErrorResponse

router = APIRouter(prefix="", tags=["Patient"])


@router.post(
    "/appointments",
    response_model=BookingResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse}
    }
)
def create_appointment(appointment: AppointmentCreate):
    try:
        appt = book_appointment(appointment)
        return BookingResponse(appointment=appt)
    except ValueError as e:
        error_msg = str(e)
        if "Slot not found" in error_msg:
            raise HTTPException(status_code=404, detail=error_msg, code="SLOT_NOT_FOUND")
        elif "fully booked" in error_msg or "blocked" in error_msg:
            raise HTTPException(status_code=409, detail=error_msg, code="SLOT_UNAVAILABLE")
        elif "past" in error_msg:
            raise HTTPException(status_code=422, detail=error_msg, code="SLOT_IN_PAST")
        else:
            raise HTTPException(status_code=400, detail=error_msg, code="VALIDATION_ERROR")


@router.get(
    "/appointments/{confirmation_token}",
    response_model=AppointmentResponse,
    responses={404: {"model": ErrorResponse}}
)
def get_appointment(confirmation_token: str):
    try:
        appt = get_appointment_by_token_service(confirmation_token)
        return appt
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e), code="APPOINTMENT_NOT_FOUND")


@router.delete(
    "/appointments/{confirmation_token}",
    response_model=CancelResponse,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse}
    }
)
def cancel_appointment(confirmation_token: str, patient_email: str = Body(..., embed=True)):
    try:
        appt = cancel_appointment_service(confirmation_token, patient_email)
        return CancelResponse(message="Appointment cancelled", appointment_id=appt.id)
    except ValueError as e:
        error_msg = str(e)
        if "not found" in error_msg:
            raise HTTPException(status_code=404, detail=error_msg, code="APPOINTMENT_NOT_FOUND")
        elif "Email mismatch" in error_msg:
            raise HTTPException(status_code=400, detail=error_msg, code="EMAIL_MISMATCH")
        elif "already cancelled or completed" in error_msg:
            raise HTTPException(status_code=409, detail=error_msg, code="ALREADY_CANCELLED")
        else:
            raise HTTPException(status_code=400, detail=error_msg, code="VALIDATION_ERROR")
