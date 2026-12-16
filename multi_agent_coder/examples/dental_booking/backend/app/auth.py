from fastapi import Header, status
from app.errors import HTTPException
from app.config import get_settings


def verify_staff_api_key(x_api_key: str = Header(..., alias="X-API-Key")) -> None:
    settings = get_settings()
    if x_api_key != settings.staff_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
            code="UNAUTHORIZED"
        )
