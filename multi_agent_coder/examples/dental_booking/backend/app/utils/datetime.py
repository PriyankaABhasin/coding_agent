from datetime import datetime, timedelta
from typing import List, Tuple
import re


def parse_rrule(rrule_str: str) -> dict:
    """Parse a simple RRULE string. Supports FREQ=DAILY/WEEKLY, BYDAY, INTERVAL, COUNT, UNTIL.
    Returns a dict with parsed components."""
    # This is a simplified parser for common patterns.
    # For production, consider using dateutil.rrule.
    rule = {
        'freq': None,
        'interval': 1,
        'byday': None,
        'count': None,
        'until': None
    }
    parts = rrule_str.split(';')
    for part in parts:
        if '=' not in part:
            continue
        key, value = part.split('=', 1)
        key = key.upper()
        if key == 'FREQ':
            rule['freq'] = value.upper()
        elif key == 'INTERVAL':
            rule['interval'] = int(value)
        elif key == 'BYDAY':
            rule['byday'] = [d.upper() for d in value.split(',')]
        elif key == 'COUNT':
            rule['count'] = int(value)
        elif key == 'UNTIL':
            # UNTIL is in UTC format like 20241231T235959Z
            rule['until'] = datetime.strptime(value, '%Y%m%dT%H%M%SZ')
    return rule


def expand_recurrence(
    start: datetime,
    end: datetime,
    rrule_str: str,
    recurrence_end: datetime
) -> List[Tuple[datetime, datetime]]:
    """Generate occurrences for a recurring slot.
    Returns list of (occurrence_start, occurrence_end).
    Does not include the original start/end (that's the parent).
    """
    rule = parse_rrule(rrule_str)
    freq = rule['freq']
    interval = rule['interval']
    byday = rule['byday']
    count = rule['count']
    until = rule['until']
    
    # Determine effective end
    effective_end = recurrence_end
    if until and until < effective_end:
        effective_end = until
    
    occurrences = []
    current = start
    generated = 0
    
    if freq == 'DAILY':
        while current < effective_end:
            current += timedelta(days=interval)
            if current >= effective_end:
                break
            occurrences.append((current, current + (end - start)))
            generated += 1
            if count and generated >= count:
                break
    elif freq == 'WEEKLY':
        # BYDAY specifies which days of week (MO, TU, WE, TH, FR, SA, SU)
        # If BYDAY not specified, use the start day's weekday.
        if not byday:
            byday = [start.strftime('%a').upper()[:2]]
        
        # Map day abbreviations to weekday numbers (Monday=0)
        day_map = {'MO':0, 'TU':1, 'WE':2, 'TH':3, 'FR':4, 'SA':5, 'SU':6}
        target_weekdays = [day_map[d] for d in byday]
        
        # Start from the first occurrence after the parent start
        # We'll iterate week by week
        week_start = start - timedelta(days=start.weekday())  # Monday of start week
        # We need to generate occurrences for each week
        # This is a simplified implementation; for full RRULE support use dateutil.
        # We'll just generate for each week until effective_end.
        current_week = week_start
        while current_week < effective_end:
            for wd in target_weekdays:
                occ_start = current_week + timedelta(days=wd)
                if occ_start <= start:
                    continue  # skip the parent slot
                if occ_start >= effective_end:
                    break
                occurrences.append((occ_start, occ_start + (end - start)))
                generated += 1
                if count and generated >= count:
                    break
            if count and generated >= count:
                break
            current_week += timedelta(weeks=interval)
    else:
        raise ValueError(f"Unsupported frequency: {freq}")
    
    return occurrences


def align_slot_start(dt: datetime, slot_minutes: int = 15) -> datetime:
    """Align datetime to nearest slot_minutes interval."""
    minute = dt.minute
    remainder = minute % slot_minutes
    if remainder != 0:
        dt = dt + timedelta(minutes=slot_minutes - remainder)
        dt = dt.replace(second=0, microsecond=0)
    return dt
