from typing import List, Tuple
from app.repositories.time_slots import (
    create_time_slot,
    get_time_slot,
    list_slots_for_range,
    list_available_slots,
    update_time_slot,
    delete_time_slot
)
from app.schemas import TimeSlotCreate, TimeSlotUpdate, TimeSlotResponse
from datetime import datetime


def create_slot_service(slot: TimeSlotCreate) -> Tuple[int, List[int]]:
    return create_time_slot(slot)


def get_slot_service(slot_id: int) -> TimeSlotResponse:
    slot = get_time_slot(slot_id)
    if not slot:
        raise ValueError("Slot not found")
    return slot


def list_slots_service(
    from_date: datetime,
    to_date: datetime,
    provider_id: int = None,
    include_blocked: bool = True
) -> List[TimeSlotResponse]:
    return list_slots_for_range(from_date, to_date, provider_id, include_blocked=include_blocked)


def list_available_slots_service(
    from_date: datetime,
    to_date: datetime,
    provider_id: int = None,
    service_type: str = None
) -> List[TimeSlotResponse]:
    return list_available_slots(from_date, to_date, provider_id, service_type)


def update_slot_service(slot_id: int, update: TimeSlotUpdate) -> TimeSlotResponse:
    return update_time_slot(slot_id, update)


def delete_slot_service(slot_id: int, delete_series: bool = False) -> int:
    return delete_time_slot(slot_id, delete_series)
