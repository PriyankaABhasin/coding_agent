from fastapi import APIRouter, Query, status, Depends
from app.errors import HTTPException
from datetime import datetime
from typing import List, Optional
from app.services.slots import (
    list_slots_service,
    create_slot_service,
    update_slot_service,
    delete_slot_service
)
from app.auth import verify_staff_api_key
from app.schemas import (
    TimeSlotCreate,
    TimeSlotUpdate,
    TimeSlotResponse,
    SlotsCreatedResponse,
    SlotUpdateResponse,
    SlotDeleteResponse,
    ErrorResponse
)

router = APIRouter(prefix="/staff", tags=["Staff"], dependencies=[Depends(verify_staff_api_key)])


@router.get(
    "/slots",
    response_model=List[TimeSlotResponse],
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}}
)
def staff_list_slots(
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    provider_id: Optional[int] = Query(None),
    include_blocked: bool = Query(True)
):
    try:
        from_dt = datetime.fromisoformat(from_date)
        to_dt = datetime.fromisoformat(to_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.", code="INVALID_DATE")
    
    if from_dt > to_dt:
        raise HTTPException(status_code=400, detail="from_date must be before to_date", code="INVALID_RANGE")
    
    from_dt = from_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    to_dt = to_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    
    slots = list_slots_service(from_dt, to_dt, provider_id, include_blocked)
    return slots


@router.post(
    "/slots",
    response_model=SlotsCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        401: {"model": ErrorResponse}
    }
)
def staff_create_slot(slot: TimeSlotCreate):
    try:
        parent_id, created_ids = create_slot_service(slot)
        return SlotsCreatedResponse(slots_created=len(created_ids), slot_ids=created_ids)
    except ValueError as e:
        error_msg = str(e)
        if "Provider not found" in error_msg:
            raise HTTPException(status_code=404, detail=error_msg, code="PROVIDER_NOT_FOUND")
        elif "Overlapping" in error_msg:
            raise HTTPException(status_code=409, detail=error_msg, code="OVERLAP")
        elif "Invalid recurrence rule" in error_msg or "recurrence_rule is required" in error_msg or "recurrence_end is required" in error_msg:
            raise HTTPException(status_code=400, detail=error_msg, code="VALIDATION_ERROR")
        else:
            raise HTTPException(status_code=400, detail=error_msg, code="VALIDATION_ERROR")


@router.patch(
    "/slots/{slot_id}",
    response_model=SlotUpdateResponse,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        401: {"model": ErrorResponse}
    }
)
def staff_update_slot(slot_id: int, update: TimeSlotUpdate):
    try:
        slot = update_slot_service(slot_id, update)
        return SlotUpdateResponse(message="Slot updated", slot_id=slot.id)
    except ValueError as e:
        error_msg = str(e)
        if "Slot not found" in error_msg:
            raise HTTPException(status_code=404, detail=error_msg, code="SLOT_NOT_FOUND")
        elif "Overlapping" in error_msg:
            raise HTTPException(status_code=409, detail=error_msg, code="OVERLAP")
        elif "cannot modify recurring" in error_msg:
            raise HTTPException(status_code=422, detail=error_msg, code="RECURRING_IMMUTABLE")
        else:
            raise HTTPException(status_code=400, detail=error_msg, code="VALIDATION_ERROR")


@router.delete(
    "/slots/{slot_id}",
    response_model=SlotDeleteResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        401: {"model": ErrorResponse}
    }
)
def staff_delete_slot(slot_id: int, delete_series: bool = Query(False)):
    try:
        deleted = delete_slot_service(slot_id, delete_series)
        return SlotDeleteResponse(message="Slot(s) deleted", deleted_count=deleted)
    except ValueError as e:
        error_msg = str(e)
        if "Slot not found" in error_msg:
            raise HTTPException(status_code=404, detail=error_msg, code="SLOT_NOT_FOUND")
        elif "booked appointments" in error_msg:
            raise HTTPException(status_code=409, detail=error_msg, code="HAS_BOOKINGS")
        else:
            raise HTTPException(status_code=400, detail=error_msg, code="VALIDATION_ERROR")
