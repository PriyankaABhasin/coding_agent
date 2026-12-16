from fastapi import APIRouter, Query, status
from app.errors import HTTPException
from datetime import datetime
from app.services.slots import list_available_slots_service
from app.schemas import AvailabilityResponse, ErrorResponse

router = APIRouter(prefix="", tags=["Patient"])


@router.get(
    "/availability",
    response_model=AvailabilityResponse,
    responses={
        400: {"model": ErrorResponse},
        404: {"model": ErrorResponse}
    }
)
def get_availability(
    from_date: str = Query(..., alias="from", description="Start date (YYYY-MM-DD)"),
    to_date: str = Query(..., alias="to", description="End date (YYYY-MM-DD)"),
    provider_id: int = Query(None, description="Filter by provider"),
    service_type: str = Query(None, description="Filter by service type")
):
    try:
        from_dt = datetime.fromisoformat(from_date)
        to_dt = datetime.fromisoformat(to_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.", code="INVALID_DATE")
    
    if from_dt > to_dt:
        raise HTTPException(status_code=400, detail="from_date must be before to_date", code="INVALID_RANGE")
    
    # Convert to datetime at start of day and end of day
    from_dt = from_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    to_dt = to_dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    
    slots = list_available_slots_service(from_dt, to_dt, provider_id, service_type)
    return AvailabilityResponse(slots=slots)
