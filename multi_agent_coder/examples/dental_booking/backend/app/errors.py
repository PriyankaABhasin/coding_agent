from fastapi import HTTPException as _HTTPException


class HTTPException(_HTTPException):
    """FastAPI's HTTPException plus the machine-readable `code` used in the documented error shape."""

    def __init__(self, status_code: int, detail=None, code: str | None = None, headers=None):
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.code = code
