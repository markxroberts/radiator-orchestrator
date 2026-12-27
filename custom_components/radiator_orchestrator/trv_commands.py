"""Device-resolution-aware TRV setpoints with conservative write coalescing."""
from __future__ import annotations
import math


def finite(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError, OverflowError):
        return None


def command_step(trv_state):
    """Home Assistant climate target_temp_step; legacy 0.5C if unknown."""
    step = finite((getattr(trv_state, "attributes", {}) or {}).get("target_temp_step"))
    return step if step is not None and 0.1 <= step <= 2.0 else 0.5


def quantize_target(target, trv_state, *, opening_margin=False):
    """Round onto the device's setpoint grid, within 5..30C and device limits.

    With an active TRV sensor compensation, round *up* so the required
    opening margin isn't lost to whole-degree TRV quantization.
    """
    attrs = getattr(trv_state, "attributes", {}) or {}
    step = command_step(trv_state)
    origin = finite(attrs.get("min_temp"))
    origin = origin if origin is not None else 0.0
    low = max(5.0, origin)
    maximum = finite(attrs.get("max_temp"))
    high = min(30.0, maximum if maximum is not None else 30.0)
    desired = finite(target)
    if desired is None or high < low:
        return None  # cannot safely command a valve
    desired = max(low, min(high, desired))
    units = (desired - origin) / step
    selected = (math.ceil(units - 1e-9) if opening_margin
                else math.floor(units + 0.5 + 1e-9))
    first = math.ceil((low - origin) / step - 1e-9)
    last = math.floor((high - origin) / step + 1e-9)
    if first > last:
        return None  # inconsistent metadata: skip rather than send off-grid
    selected = max(first, min(last, selected))
    return round(origin + selected * step, 3)


def reported_matches(desired, reported, step):
    value = finite(reported)
    return (desired is not None and value is not None and
            abs(desired - value) <= max(0.08, step * 0.20))


def defer_small_adjustment(*, desired, reported, last_command,
                           since_last_seconds, step, measured, target,
                           trv_internal, protected, minimum_seconds=300):
    """Never defer initial opening, closing, sizable demand or comfort events.

    Only minor one-step PID nudges in a nearly satisfied room with a clearly
    open TRV and acknowledged previous setpoint may wait up to 5 minutes.
    """
    if protected:
        return False
    vals = (desired, reported, last_command, since_last_seconds, step,
            measured, target, trv_internal)
    if any(v is None or not isinstance(v, (float, int)) or not math.isfinite(v)
           for v in vals):
        return False
    if since_last_seconds < 0 or since_last_seconds >= minimum_seconds:
        return False
    if desired <= 6 or reported <= 6 or last_command <= 6 or measured < 12:
        return False
    # A falsely low target (e.g. before initial evaluation) must not make
    # a cold or over-satisfied room qualify for write smoothing.
    if not -0.25 <= target - measured <= 0.65 or reported - trv_internal < 1.0:
        return False
    if not reported_matches(last_command, reported, step):
        return False  # external change/unacknowledged original setpoint
    delta = abs(desired - reported)
    return 0.08 < delta <= step + 0.02
