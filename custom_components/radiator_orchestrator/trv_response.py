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
# Heating effectiveness is a *suggestion*, not a verified valve fault.
HEAT_PROGRESS_WINDOW_SECONDS = 60 * 60
MIN_CONFIRMED_CH_RUNTIME_SECONDS = 20 * 60
HEAT_PROGRESS_MIN_DEFICIT_C = 0.8
HEAT_PROGRESS_MIN_RISE_C = 0.2
ROOM_TEMPERATURE_MAX_AGE_SECONDS = 30 * 60
MAX_SAMPLE_GAP_SECONDS = 300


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
    target_reported: bool = False
    valve_status: str = "not_evaluated"
    room_temperature_c: float | None = None
    room_target_c: float | None = None
    temperature_rise_c: float | None = None
    confirmed_ch_seconds: int = 0
    observation_seconds: int = 0
    heating_progress_status: str = "not_evaluated"

    def attributes(self):
        return {
            "monitoring_mode": "read_only",
            "requested_heat": self.requested_heat,
            "participating_in_heating": self.participating,
            "target_reported": self.target_reported,
            "valve_status": self.valve_status,
            "room_temperature_c": self.room_temperature_c,
            "room_target_c": self.room_target_c,
            "temperature_rise_c": self.temperature_rise_c,
            "confirmed_ch_seconds": self.confirmed_ch_seconds,
            "observation_seconds": self.observation_seconds,
            "heating_progress_status": self.heating_progress_status,
            "heating_window_required_seconds": HEAT_PROGRESS_WINDOW_SECONDS,
            "minimum_confirmed_ch_seconds": MIN_CONFIRMED_CH_RUNTIME_SECONDS,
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
            "note": "Matching TRV target may be optimistic; reported position does not prove physical movement; lack of warming is not a confirmed actuator fault",
        }


@dataclass
class _HeatingWindow:
    since: float
    last_at: float
    last_ch_firing: bool
    initial_temp: float
    peak_temp: float
    initial_target: float
    confirmed_ch_seconds: float = 0.0


class TRVResponseMonitor:
    """Observe valve behaviour after a room demand and TRV write decision.

    This class has no side effects and does not issue heating/relay commands.
    Issues must persist for 15 minutes. Missing/stale data is inconclusive.
    """
    def __init__(self):
        self.results: dict[str, TRVResponse] = {}
        self._candidate: dict[str, tuple[str, float]] = {}
        self._heat_windows: dict[str, _HeatingWindow] = {}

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
            result.valve_status = status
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
            result.valve_status = result.status
            self.results[name] = result
            return result

        if not requested_heat or not participating or result.requested_target_c is None:
            return clear("idle")
        if not _live(trv_state):
            return candidate("trv_unavailable", "confirming_trv_unavailable", "trv_unavailable")
        result.reported_target_c = _number(
            trv_state.attributes.get("temperature"), 5, 45
        )
        result.target_reported = (
            result.reported_target_c is not None
            and abs(result.reported_target_c - result.requested_target_c) <= TARGET_TOLERANCE_C
        )
        # Climate integrations may optimistically echo commands. A matching
        # target is evidence of an HA *reported* setpoint, not motor movement.
        if not position_sensor:
            if result.reported_target_c is None:
                return clear("trv_target_unknown")
            if not result.target_reported:
                return candidate("setpoint_mismatch", "confirming_setpoint_mismatch",
                                 "setpoint_mismatch")
            if result.trv_internal_c is not None and (
                result.requested_target_c < result.trv_internal_c + OPENING_DELTA_C
            ):
                return clear("trv_locally_satisfied")
            return clear("target_reported")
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


    def assess_heating(
        self, name: str, *,
        room_temperature: float | None,
        room_target: float | None,
        room_temperature_state,
        ch_firing: bool,
        ch_telemetry_available: bool,
        now: float,
        now_utc: datetime,
    ) -> TRVResponse:
        """Evaluate a cold room only after 60m of demand and >=20m confirmed CH.

        The output is a *possible ineffective heating* warning, never a valve
        fault. Do not infer performance from boiler relay demand or DHW firing.
        """
        result = self.results[name]
        result.room_temperature_c = _number(room_temperature, -30, 60)
        result.room_target_c = _number(room_target, 5, 35)

        def skip(status):
            self._heat_windows.pop(name, None)
            result.heating_progress_status = status
            return result

        if not result.requested_heat or not result.participating:
            return skip("idle")
        if result.status not in ("target_reported", "open"):
            # Missing, closed, mismatched or locally satisfied valves already
            # have their own more specific diagnostic.
            return skip("command_or_valve_unverified")
        if (result.room_temperature_c is None or result.room_target_c is None
                or not _live(room_temperature_state)):
            return skip("room_temperature_unavailable")
        age = _age_seconds(room_temperature_state, now_utc)
        if age is None or age > ROOM_TEMPERATURE_MAX_AGE_SECONDS:
            return skip("room_temperature_stale")
        if not ch_telemetry_available:
            return skip("ch_telemetry_unavailable")
        if result.room_target_c - result.room_temperature_c < HEAT_PROGRESS_MIN_DEFICIT_C:
            return skip("near_target")
        # A thermostat with no position measurement and no internal temp
        # cannot establish whether the local valve has enough opening margin.
        if (result.position_sensor is None and
                (result.trv_internal_c is None or
                 result.requested_target_c is None or
                 result.requested_target_c < result.trv_internal_c + OPENING_DELTA_C)):
            return skip("opening_margin_unverified")

        window = self._heat_windows.get(name)
        if (window is None or now <= window.last_at
                or now - window.last_at > MAX_SAMPLE_GAP_SECONDS
                or abs(window.initial_target - result.room_target_c) > 0.4):
            window = _HeatingWindow(
                since=now, last_at=now,
                last_ch_firing=bool(ch_firing),
                initial_temp=result.room_temperature_c,
                peak_temp=result.room_temperature_c,
                initial_target=result.room_target_c,
            )
            self._heat_windows[name] = window
        else:
            delta = max(0.0, now - window.last_at)
            if window.last_ch_firing:
                # Observed flame and CH state at the last tick. As HeatFlow
                # also watches their state changes, this approximates firing
                # time without counting DHW or off-relay demand as heat.
                window.confirmed_ch_seconds += delta
            window.last_at = now
            window.last_ch_firing = bool(ch_firing)
            window.peak_temp = max(window.peak_temp, result.room_temperature_c)

        result.confirmed_ch_seconds = int(window.confirmed_ch_seconds)
        result.observation_seconds = int(max(0, now - window.since))
        result.temperature_rise_c = round(
            window.peak_temp - window.initial_temp, 2
        )
        if result.observation_seconds < HEAT_PROGRESS_WINDOW_SECONDS:
            result.heating_progress_status = "observing"
        elif result.confirmed_ch_seconds < MIN_CONFIRMED_CH_RUNTIME_SECONDS:
            result.heating_progress_status = "insufficient_ch_runtime"
        elif result.temperature_rise_c >= HEAT_PROGRESS_MIN_RISE_C:
            result.heating_progress_status = "warming"
            # Begin a new observation window after demonstrated progress.
            self._heat_windows[name] = _HeatingWindow(
                since=now, last_at=now, last_ch_firing=bool(ch_firing),
                initial_temp=result.room_temperature_c,
                peak_temp=result.room_temperature_c,
                initial_target=result.room_target_c,
            )
        else:
            result.heating_progress_status = "possible_ineffective_heating"
            # Keep the physical/command status as an attribute: warning
            # reflects comfort progress, not a motor failure diagnosis.
            result.status = "possible_ineffective_heating"
        return result
