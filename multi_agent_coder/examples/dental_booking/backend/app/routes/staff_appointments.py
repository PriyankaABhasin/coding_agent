from fastapi import APIRouter, status, Depends
from app.errors import HTTPException
from app.services.appointments import update_appointment_service, get_appointment_by_id
from app.auth import verify_staff_api_key
from app.schemas import AppointmentUpdate, StaffAppointmentUpdateResponse, ErrorResponse

router = APIRouter(prefix="/staff", tags=["Staff"], dependencies=[Depends(verify_staff_api_key)])


@router.patch(
    "/appointments/{appointment_id}",
    response_model=StaffAppointmentUpdateResponse,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        401: {"model": ErrorResponse}
    }
)
def staff_update_appointment(appointment_id: int, update: AppointmentUpdate):
    try:
        appt = update_appointment_service(appointment_id, update)
        return StaffAppointmentUpdateResponse(appointment=appt)
    except ValueError as e:
        error_msg = str(e)
        if "Appointment not found" in error_msg or "New slot not found" in error_msg:
            raise HTTPException(status_code=404, detail=error_msg, code="NOT_FOUND")
        elif "fully booked" in error_msg or "blocked" in error_msg or "conflicts" in error_msg:
            raise HTTPException(status_code=409, detail=error_msg, code="SLOT_UNAVAILABLE")
        elif "Cannot change status" in error_msg or "invalid status transition" in error_msg.lower():
            raise HTTPException(status_code=422, detail=error_msg, code="INVALID_TRANSITION")
        elif "Cannot set both" in error_msg:
            raise HTTPException(status_code=400, detail=error_msg, code="VALIDATION_ERROR")
        else:
            raise HTTPException(status_code=400, detail=error_msg, code="VALIDATION_ERROR")
