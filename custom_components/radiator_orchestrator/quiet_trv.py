"""Conservative bedroom TRV command coalescing during sleep hours.

This module never changes HeatFlow heat demand, safety gating or targets.
It only postpones minor repeated thermostat setpoint *writes* when safe.
"""
from __future__ import annotations

import math

QUIET_UPDATE_MIN_SECONDS = 20 * 60
QUIET_CLOSED_RETRY_SECONDS = 30 * 60
QUIET_MINOR_DELTA_C = 1.5


def sleep_window(now_minute: int, bedtime_minute: int, rise_minute: int) -> bool:
    """True across midnight, ending at the configured rising time."""
    if bedtime_minute == rise_minute:
        return False
    if bedtime_minute > rise_minute:
        return now_minute >= bedtime_minute or now_minute < rise_minute
    return bedtime_minute <= now_minute < rise_minute


def defer_quiet_write(
    *, desired: float, reported: float | None,
    last_command: float | None, since_last_seconds: float | None,
    room_temperature: float | None, trv_temperature: float | None
) -> tuple[bool, str]:
    """Defer only safe, non-urgent overnight *retries* or tiny adjustments.

    First bedtime closure, new preheat opening, returning to OFF, frost heat,
    and a command inadequate for the valve's local temperature are immediate.
    Do not postpone when the reported climate setpoint diverges from the last
    command, unless this is a transient repeat of the frost-closed target.
    """
    if last_command is None or since_last_seconds is None:
        return False, "first_command"
    if not all(math.isfinite(x) for x in (desired, last_command, since_last_seconds)):
        return False, "invalid_command"
    if desired <= 5.5:
        if last_command <= 5.5 and since_last_seconds < QUIET_CLOSED_RETRY_SECONDS:
            return True, "closed_retry_deferred"
        return False, "close_now"
    if desired <= 12 or (room_temperature is not None and room_temperature < 12):
        return False, "frost_or_cold_room"
    if reported is None or not math.isfinite(reported):
        return False, "reported_unknown"
    if reported <= 6 or last_command <= 6:
        return False, "preheat_open_now"
    if abs(reported - last_command) >= 0.55:
        return False, "external_or_unacknowledged_change"
    if trv_temperature is not None and trv_temperature + 0.5 >= reported:
        return False, "local_trv_may_close"
    if (since_last_seconds < QUIET_UPDATE_MIN_SECONDS
            and abs(desired - reported) < QUIET_MINOR_DELTA_C):
        return True, "minor_pre_rise_update_deferred"
    return False, "adjustment_allowed"
