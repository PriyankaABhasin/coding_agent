from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, Field, EmailStr, validator
import re


class ProviderBase(BaseModel):
    name: str = Field(..., max_length=100)
    role: str = Field(..., max_length=50)
    color: Optional[str] = Field(None, max_length=7, pattern=r'^#[0-9A-Fa-f]{6}$')
    is_active: bool = True


class ProviderCreate(ProviderBase):
    pass


class ProviderResponse(ProviderBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True


class TimeSlotBase(BaseModel):
    provider_id: int
    start_at: datetime
    end_at: datetime
    service_type: str = Field(..., max_length=100)
    is_recurring: bool = False
    recurrence_rule: Optional[str] = Field(None, max_length=200)
    recurrence_end: Optional[datetime] = None
    is_blocked: bool = False
    max_patients: int = Field(1, ge=1)

    @validator('end_at')
    def end_after_start(cls, v, values):
        if 'start_at' in values and v <= values['start_at']:
            raise ValueError('end_at must be after start_at')
        return v

    @validator('recurrence_rule')
    def recurrence_requires_rule(cls, v, values):
        if values.get('is_recurring') and not v:
            raise ValueError('recurrence_rule is required when is_recurring is true')
        return v

    @validator('recurrence_end')
    def recurrence_requires_end(cls, v, values):
        if values.get('is_recurring') and not v:
            raise ValueError('recurrence_end is required when is_recurring is true')
        return v


class TimeSlotCreate(TimeSlotBase):
    pass


class TimeSlotUpdate(BaseModel):
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    service_type: Optional[str] = Field(None, max_length=100)
    is_blocked: Optional[bool] = None
    max_patients: Optional[int] = Field(None, ge=1)


class TimeSlotResponse(BaseModel):
    id: int
    provider_id: int
    provider_name: str
    provider_role: str
    start_at: datetime
    end_at: datetime
    service_type: str
    is_recurring: bool
    recurrence_rule: Optional[str]
    recurrence_end: Optional[datetime]
    is_blocked: bool
    max_patients: int
    booked_count: int = 0
    appointments: List['AppointmentBrief'] = []
    available_spots: int = 0

    class Config:
        from_attributes = True


class AppointmentBase(BaseModel):
    time_slot_id: int
    patient_name: str = Field(..., max_length=150)
    patient_email: EmailStr
    patient_phone: str = Field(..., max_length=30)
    patient_notes: Optional[str] = Field(None, max_length=1000)


class AppointmentCreate(AppointmentBase):
    pass


class AppointmentUpdate(BaseModel):
    status: Optional[str] = Field(None, pattern='^(cancelled|completed|no_show)$')
    new_slot_id: Optional[int] = None


class AppointmentBrief(BaseModel):
    id: int
    patient_name: str
    patient_email: str
    status: str
    confirmation_token: str

    class Config:
        from_attributes = True


class AppointmentResponse(BaseModel):
    id: int
    confirmation_token: str
    provider_name: str
    start_at: datetime
    end_at: datetime
    service_type: str
    patient_name: str
    patient_email: str
    patient_phone: str
    patient_notes: Optional[str]
    status: str

    class Config:
        from_attributes = True


class AvailabilityQuery(BaseModel):
    from_date: datetime = Field(..., alias='from')
    to_date: datetime = Field(..., alias='to')
    provider_id: Optional[int] = None
    service_type: Optional[str] = None


class AvailabilityResponse(BaseModel):
    slots: List[TimeSlotResponse]


class BookingResponse(BaseModel):
    appointment: AppointmentResponse


class CancelResponse(BaseModel):
    message: str
    appointment_id: int


class SlotsCreatedResponse(BaseModel):
    slots_created: int
    slot_ids: List[int]


class SlotUpdateResponse(BaseModel):
    message: str
    slot_id: int


class SlotDeleteResponse(BaseModel):
    message: str
    deleted_count: int


class StaffAppointmentUpdateResponse(BaseModel):
    appointment: AppointmentResponse


class ErrorResponse(BaseModel):
    detail: str
    code: str


# Forward reference resolution
TimeSlotResponse.update_forward_refs()
