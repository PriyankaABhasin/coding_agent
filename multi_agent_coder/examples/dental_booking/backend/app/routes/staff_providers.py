from fastapi import APIRouter, status, Depends
from app.errors import HTTPException
from typing import List
from app.services.providers import create_provider_service, list_providers_service
from app.auth import verify_staff_api_key
from app.schemas import ProviderCreate, ProviderResponse, ErrorResponse

router = APIRouter(prefix="/staff", tags=["Staff"], dependencies=[Depends(verify_staff_api_key)])


@router.get(
    "/providers",
    response_model=List[ProviderResponse],
    responses={401: {"model": ErrorResponse}}
)
def staff_list_providers():
    return list_providers_service()


@router.post(
    "/providers",
    response_model=ProviderResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: {"model": ErrorResponse},
        401: {"model": ErrorResponse}
    }
)
def staff_create_provider(provider: ProviderCreate):
    try:
        return create_provider_service(provider)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e), code="VALIDATION_ERROR")
