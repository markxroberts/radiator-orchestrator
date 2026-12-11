"""Read-only TRV response diagnostics; never participates in boiler arbitration.

Valve position is a device-reported value, not proof of mechanical movement or
heat transfer. Unknown/stale observations are never treated as actuator faults.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math


CONFIRM_SECONDS = 15 * 60
POSITION_MAX_AGE_SECONDS = 30 * 60
MIN_OPEN_PERCENT = 5.0
TARGET_TOLERANCE_C = 0.55
OPENING_DELTA_C = 0.5


def _number(value, minimum, maximum):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) and minimum <= result <= maximum else None


def _live(state):
    return state is not None and state.state not in ("unknown", "unavailable")


def _age_seconds(state, now_utc: datetime):
    """Prefer last_reported (if supplied by HA); fall back to last_updated.

    Missing timestamps mean unknown freshness, not an invented fresh report.
    A static state may not be re-reported by some Zigbee devices.
    """
    stamp = getattr(state, "last_reported", None) or getattr(state, "last_updated", None)
    if not isinstance(stamp, datetime):
        return None
    try:
        return max(0.0, (now_utc - stamp).total_seconds())
    except (TypeError, ValueError):
        return None


@dataclass
class TRVResponse:
    status: str = "disabled"
    responsive: bool = False
    confirmed_fault: bool = False
    issue: str | None = None
    issue_for_seconds: int = 0
    requested_target_c: float | None = None
    reported_target_c: float | None = None
    trv_internal_c: float | None = None
    position_pct: float | None = None
    position_age_seconds: int | None = None
    position_sensor: str | None = None
    requested_heat: bool = False
    participating: bool = False

    def attributes(self):
        return {
            "monitoring_mode": "read_only",
            "requested_heat": self.requested_heat,
            "participating_in_heating": self.participating,
            "position_sensor": self.position_sensor,
            "requested_target_c": self.requested_target_c,
            "reported_target_c": self.reported_target_c,
            "trv_internal_c": self.trv_internal_c,
            "position_pct": self.position_pct,
            "position_age_seconds": self.position_age_seconds,
            "responsive": self.responsive,
            "confirmed_fault": self.confirmed_fault,
            "issue": self.issue,
            "issue_for_seconds": self.issue_for_seconds,
            "confirmation_seconds": CONFIRM_SECONDS,
            "position_max_age_seconds": POSITION_MAX_AGE_SECONDS,
            "note": "Device-reported opening; does not confirm mechanical movement or water flow",
        }


class TRVResponseMonitor:
    """Observe valve behaviour after a room demand and TRV write decision.

    This class has no side effects and does not issue heating/relay commands.
    Issues must persist for 15 minutes. Missing/stale data is inconclusive.
    """
    def __init__(self):
        self.results: dict[str, TRVResponse] = {}
        self._candidate: dict[str, tuple[str, float]] = {}

    def observe(
        self, name: str, *,
        position_sensor: str | None,
        requested_heat: bool,
        participating: bool,
        requested_target: float | None,
        trv_internal: float | None,
        trv_state,
        position_state,
        now: float,
        now_utc: datetime,
    ) -> TRVResponse:
        result = TRVResponse(
            position_sensor=position_sensor,
            requested_heat=bool(requested_heat),
            participating=bool(participating),
            requested_target_c=_number(requested_target, 5, 30),
            trv_internal_c=_number(trv_internal, -10, 65),
        )

        def clear(status: str, responsive=False):
            self._candidate.pop(name, None)
            result.status = status
            result.responsive = responsive
            self.results[name] = result
            return result

        def candidate(kind: str, waiting: str, confirmed: str):
            previous = self._candidate.get(name)
            since = previous[1] if previous and previous[0] == kind else now
            self._candidate[name] = (kind, since)
            result.issue = kind
            result.issue_for_seconds = max(0, int(now - since))
            result.confirmed_fault = result.issue_for_seconds >= CONFIRM_SECONDS
            result.status = confirmed if result.confirmed_fault else waiting
            self.results[name] = result
            return result

        if not position_sensor:
            return clear("disabled")
        if not requested_heat or not participating or result.requested_target_c is None:
            return clear("idle")
        if not _live(trv_state):
            return candidate("trv_unavailable", "confirming_trv_unavailable", "trv_unavailable")
        result.reported_target_c = _number(
            trv_state.attributes.get("temperature"), 5, 45
        )
        if not _live(position_state):
            return clear("position_unavailable")
        result.position_pct = _number(position_state.state, 0, 100)
        if result.position_pct is None:
            return clear("position_invalid")
        age = _age_seconds(position_state, now_utc)
        result.position_age_seconds = int(age) if age is not None else None
        if age is None:
            return clear("position_freshness_unknown")
        if age > POSITION_MAX_AGE_SECONDS:
            return clear("position_stale")

        result.responsive = result.position_pct > MIN_OPEN_PERCENT
        if result.reported_target_c is None:
            return clear("trv_target_unknown", responsive=result.responsive)
        if abs(result.reported_target_c - result.requested_target_c) > TARGET_TOLERANCE_C:
            result.responsive = bool(result.responsive)
            return candidate(
                "setpoint_mismatch", "confirming_setpoint_mismatch", "setpoint_mismatch"
            )
        # The TRV may legitimately be closed if its local temperature is
        # already at the setpoint, even while the external sensor is cold.
        if result.trv_internal_c is not None and (
            result.requested_target_c < result.trv_internal_c + OPENING_DELTA_C
        ):
            return clear("trv_locally_satisfied", responsive=result.responsive)
        if result.responsive:
            return clear("open", responsive=True)
        if result.trv_internal_c is None:
            return clear("trv_temperature_unknown")
        return candidate(
            "closed_despite_command", "confirming_closed", "valve_unresponsive"
        )
