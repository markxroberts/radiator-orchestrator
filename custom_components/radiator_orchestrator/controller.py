"""Safety-conscious boiler arbitration and per-room PID controller."""
from __future__ import annotations
import asyncio
import logging
from collections import deque
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from homeassistant.util import dt as dt_util
from homeassistant.const import ATTR_ENTITY_ID, STATE_ON, STATE_OFF
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from .const import *
from .pid import PID, clamp
from .trv_compensation import read_trv_temperature, trv_boosted_setpoint
from .trv_response import TRVResponseMonitor
from .quiet_trv import sleep_window, defer_quiet_write
from .trv_commands import (
    command_step, quantize_target, reported_matches, defer_small_adjustment,
)
from .dhw_logic import OccupancyHotWater
from .ems_monitor import EMSMonitor
from .low_demand import LowDemandGate
from .flow_temperature import FlowTemperatureController
from .selected_burner_power import SelectedBurnerPowerController
from .mild_weather import MildWeatherController
from .performance import PerformanceMeters
from .cycle_monitor import cycle_source, binary_state
from .demand_grace import retained_call_seconds
from .linked_heating import morning_window, evening_window, preheat_allowance, preheat_authorisation

_LOGGER = logging.getLogger(__name__)


def temperature(state):
    try:
        if state is None or state.state in ("unknown", "unavailable"):
            return None
        val = float(state.state)
        return val if -30 < val < 60 else None
    except (ValueError, TypeError):
        return None


@dataclass
class Room:
    conf: dict
    pid: PID
    mode: str = "heat"
    demand: bool = False
    output: float = 0.0
    measured: float | None = None
    effective_target: float = 0.0
    blocked_reason: str | None = None
    last_write: float | None = None
    last_tick: float = field(default_factory=time.monotonic)
    last_occupancy: float | None = None
    schedule_phase: str = "manual"
    target_reason: str = "not_evaluated"
    demand_reason: str = "not_evaluated"
    effective_primary: bool = False
    linked_occupied: tuple[str, ...] = ()
    linked_heating: tuple[str, ...] = ()
    linked_preheat_minutes: int = 0
    linked_preheat_method: str = "not_applicable"
    trv_target: float = 5.0
    trv_internal_temperature: float | None = None
    trv_base_target: float = 5.0
    trv_compensation_status: str = "disabled"
    trv_compensation_applied: bool = False
    last_write_target: float | None = None
    trv_quantized_target: float = 5.0
    trv_step_c: float = 0.5
    trv_step_aligned_skips: int = 0
    trv_smoothing_deferrals: int = 0
    trv_last_write_decision: str = "not_evaluated"
    quiet_night_deferred_writes: int = 0
    quiet_night_deferred_episodes: int = 0
    quiet_defer_key: tuple | None = None
    quiet_night_last_reason: str = "not_evaluated"
    morning_preheat_minutes: int = 0
    morning_preheat_method: str = "not_applicable"
    morning_preheat_trigger: str = "not_configured"
    morning_preheat_status: str = "not_configured"
    evening_preheat_minutes: int = 0
    evening_preheat_method: str = "not_applicable"
    evening_preheat_status: str = "not_configured"
    evening_preheat_trigger: str = "not_configured"
    evening_ready_time: str = "20:00"
    manual_override_target: float | None = None
    manual_override_until: float | None = None
    last_occupancy_state: str | None = None
    temperature_source: str = "primary"
    fallback_temperature_since: float | None = None
    holiday_return_authorisation: str = "not_in_return_window"
    work_return_authorisation: str = "not_in_work_return_window"
    # Track only fully valid observations; never persist these across restarts.
    last_valid_sensor_at: float | None = None
    last_valid_sensor_target: float | None = None
    sensor_grace_reason: str | None = None
    sensor_grace_remaining_seconds: int = 0
    # Kept across evaluations for hysteresis; reset if actual demand cools.
    weather_adjusted: bool = False
    weather_reduction_c: float = 0.0
    weather_original_target_c: float | None = None


class HeatingController:
    def __init__(self, hass: HomeAssistant, entry, settings: dict):
        self.hass = hass
        self.entry = entry
        self.settings = settings
        self.ems = EMSMonitor(settings)
        self.low_demand = LowDemandGate()
        self.trv_response = TRVResponseMonitor()
        self.performance = PerformanceMeters(hass, entry.entry_id)
        self.mild_weather = MildWeatherController()
        self.mild_weather.apply_settings(settings)
        self.flow_temperature = FlowTemperatureController(self)
        self.selected_burner_power = SelectedBurnerPowerController(self)
        self._last_flow_protected = True
        self.low_demand_raw_request = False
        self.rooms = {x["name"]: Room(x, PID(x["kp"],x["ki"],x["kd"])) for x in settings.get(CONF_ROOMS,[]) if x.get("room_type") != "hot_water_only"}
        self.hot_water_rooms = [x for x in settings.get(CONF_ROOMS, []) if x.get("room_type") == "hot_water_only"]
        self.learning = {}
        self.history = deque(maxlen=300)
        self._diagnostic_snapshot = None
        self._history_dirty = False
        self._last_history_save = 0.0
        self.history_store = Store(hass, 1, f"{DOMAIN}_{entry.entry_id}_diagnostics")
        self.last_observation = {}
        self.preheat_minutes = 0
        self.preheat_source = "fixed"
        self.house_absence_started = None
        self.raw_house_present = True
        # Distinguish the first observed state after startup/reload from an
        # actual home->away transition while HeatFlow is running. Only the
        # latter is entitled to the absence grace period.
        self._presence_observed = False
        self.hot_water_occupancy_requested = False
        self._dhw = OccupancyHotWater()
        self.hot_water_requested = False
        self.hot_water_relay_on = None
        self.hot_water_reason = "not_yet_evaluated"
        self.hot_water_decision = None
        self.away = False
        self.summer = False
        self.hot_water = False
        self.calibration_paused = False
        self.house_present = True
        self.preheating = False
        # Home Assistant reads sensor properties during platform registration,
        # before async_evaluate is called by async_setup_entry. Initialise all
        # diagnostics here so the first state write cannot raise AttributeError.
        self.work_preheating = False
        self.work_return_status = "not_evaluated"
        self.morning_preheating = False
        self.evening_preheating = False
        self.holiday_active = False
        self.holiday_return_preheating = False
        self.holiday_return_holding = False
        self.holiday_return_status = "not_configured"
        self.holiday_return_at = None
        self.boiler_requested = False
        self.boiler_on = False
        self.last_transition = time.monotonic() - 7200
        self.lock = asyncio.Lock()
        self.listeners = []
        self.store = Store(hass, 1, f"{DOMAIN}_{entry.entry_id}")

    async def async_initialize(self):
        try:
            await self.performance.initialize()
        except Exception:
            _LOGGER.exception("Performance history unavailable; heating control unaffected")
        await self.flow_temperature.initialize()
        await self.selected_burner_power.initialize()
        saved = await self.store.async_load() or {}
        history_data = await self.history_store.async_load() or {}
        self.history.extend(history_data.get("events", [])[-300:])
        self.learning = saved.get("learning", {})
        self.away = bool(saved.get("away",False))
        self.summer = bool(saved.get("summer",False))
        self.hot_water = bool(saved.get("hot_water",False))
        for name, room in self.rooms.items():
            previous = saved.get("rooms",{}).get(name,{})
            room.conf["target"] = float(previous.get("target",room.conf["target"]))
            room.mode = previous.get("mode","heat")
        current = self.hass.states.get(self.settings[CONF_HEAT_SWITCH])
        self.boiler_on = current is not None and current.state == STATE_ON
        # Controller takes over existing relay state; enforce min on/off interval conservatively.
        self.last_transition = time.monotonic()

    async def save(self):
        await self.store.async_save({"away":self.away,"summer":self.summer,"hot_water":self.hot_water,
            "rooms":{n:{"target":r.conf["target"],"mode":r.mode} for n,r in self.rooms.items()},
            "learning": self.learning})

    def _history_event(self, kind, message, *, room=None, details=None):
        """Record a bounded, non-periodic diagnostic event; no arbitrary entity IDs."""
        event = {"time": dt_util.utcnow().isoformat(), "type": kind,
                 "message": message}
        if room is not None:
            event["room"] = room
        if details:
            event["details"] = details
        self.history.append(event)
        self._history_dirty = True

    def _record_changes(self):
        """Only emit events on meaningful state transitions, never on each tick."""
        snapshot = {
            "house_present": self.house_present,
            "preheating": self.preheating,
            "work_return_status": self.work_return_status,
            "morning_preheating": self.morning_preheating,
            "evening_preheating": self.evening_preheating,
            "holiday_active": self.holiday_active,
            "holiday_return_preheating": self.holiday_return_preheating,
            "holiday_return_holding": self.holiday_return_holding,
            "holiday_return_status": self.holiday_return_status,
            "boiler_requested": self.boiler_requested,
            "low_demand_status": self.low_demand.status,
            "low_demand_suppressed": self.low_demand.suppressed,
            "mild_weather_status": self.mild_weather.status,
            "mild_weather_adjusted_rooms": tuple(self.mild_weather.adjusted_rooms),
            "boiler_requesting_rooms": tuple(name for name, room in self.rooms.items()
                                              if room.demand and room.effective_primary),
            "boiler_on": self.boiler_on,
            "occupancy_dhw": self.hot_water_occupancy_requested,
            "hot_water_requested": self.hot_water_requested,
            "hot_water_relay_on": self.hot_water_relay_on,
            "hot_water_reason": self.hot_water_reason,
            "hot_water_rooms_requesting": tuple(self.hot_water_decision.requesting_rooms) if self.hot_water_decision else (),
            "hot_water_rooms_timed_out": tuple(self.hot_water_decision.timed_out_rooms) if self.hot_water_decision else (),
            "calibration_paused": self.calibration_paused,
            "preheat_source": self.preheat_source,
        }
        for name, room in self.rooms.items():
            snapshot[f"room:{name}"] = (
                room.blocked_reason or ("requesting heat" if room.demand else "target satisfied"),
                room.schedule_phase,
                room.target_reason,
                room.demand_reason,
                room.linked_occupied,
                room.linked_heating,
                room.effective_primary,
                room.morning_preheat_status,
                room.morning_preheat_trigger,
                room.evening_preheat_status,
                room.evening_preheat_trigger,
                room.holiday_return_authorisation,
                room.work_return_authorisation,
                room.trv_compensation_status,
                room.manual_override_target,
                round(room.effective_target, 2),
                room.demand,
                room.sensor_grace_reason,
            )
        previous = self._diagnostic_snapshot
        self._diagnostic_snapshot = snapshot
        if previous is None:
            self._history_event("startup", "Controller diagnostic tracking started",
                                details={"rooms": len(self.rooms)})
            return
        for key, value in snapshot.items():
            if previous.get(key) == value:
                continue
            if key.startswith("room:"):
                name = key[5:]
                room = self.rooms[name]
                self._history_event("room", f"{name}: {value[0]} ({value[1]})",
                    room=name, details={"temperature_c": room.measured,
                    "target_c": round(room.effective_target, 2),
                    "primary": bool(room.conf.get("primary", True)),
                    "effective_primary": room.effective_primary,
                    "target_reason": room.target_reason,
                    "demand_reason": room.demand_reason,
                    "sensor_grace_reason": room.sensor_grace_reason,
                    "sensor_grace_remaining_seconds": room.sensor_grace_remaining_seconds,
                    "linked_occupied": list(room.linked_occupied),
                    "linked_heating": list(room.linked_heating),
                    "morning_preheat_status": room.morning_preheat_status,
                    "morning_preheat_trigger": room.morning_preheat_trigger,
                    "evening_preheat_status": room.evening_preheat_status,
                    "evening_preheat_trigger": room.evening_preheat_trigger,
                    "evening_preheat_lead_minutes": room.evening_preheat_minutes,
                    "holiday_return_authorisation": room.holiday_return_authorisation,
                    "work_return_authorisation": room.work_return_authorisation,
                    "trv_compensation_status": room.trv_compensation_status,
                    "trv_internal_temperature_c": room.trv_internal_temperature,
                    "trv_setpoint_c": room.trv_target,
                    "temporary_override_c": room.manual_override_target,
                    "mild_weather_original_target_c": room.weather_original_target_c,
                    "mild_weather_reduction_c": room.weather_reduction_c})
            else:
                details = {"previous": previous.get(key)}
                if key.startswith("boiler"):
                    details.update({"calling_rooms": [name for name, room in self.rooms.items()
                                   if room.demand and room.effective_primary],
                                    "minimum_on_s": int(self.settings.get(CONF_MIN_ON, DEFAULT_MIN_ON)),
                                    "minimum_off_s": int(self.settings.get(CONF_MIN_OFF, DEFAULT_MIN_OFF)),
                                    "relay_confirmed_on": self.boiler_on})
                if key.startswith("hot_water") or key == "occupancy_dhw":
                    details.update({"manual": self.hot_water,
                                    "occupancy_enabled": bool(self.settings.get("occupancy_hot_water", False)),
                                    "active_rooms": list(self.hot_water_decision.active_rooms) if self.hot_water_decision else [],
                                    "qualified_rooms": list(self.hot_water_decision.qualified_rooms) if self.hot_water_decision else [],
                                    "requesting_rooms": list(self.hot_water_decision.requesting_rooms) if self.hot_water_decision else [],
                                    "timed_out_rooms": list(self.hot_water_decision.timed_out_rooms) if self.hot_water_decision else [],
                                    "hot_water_switch": self.settings.get(CONF_HOT_WATER_SWITCH)})
                self._history_event("controller", f"{key.replace('_', ' ')}: {value}",
                                    details=details)

    async def _save_history_if_due(self, now):
        if self._history_dirty and now - self._last_history_save >= 60:
            await self.history_store.async_save({"events": list(self.history)})
            self._history_dirty = False
            self._last_history_save = now

    async def async_flush_history(self):
        try:
            await self.performance.flush()
        except Exception:
            _LOGGER.exception("Performance history save failed; heating control unaffected")
        if self._history_dirty:
            await self.history_store.async_save({"events": list(self.history)})
            self._history_dirty = False

    def subscribe(self, callback):
        self.listeners.append(callback)
        return lambda: self.listeners.remove(callback) if callback in self.listeners else None

    def publish(self):
        recorder = getattr(self, "ch_cycle_recorder", None)
        if recorder is not None:
            # Track actual elapsed HeatFlow request/relay time for the
            # recorder's starts-per-demand-hour denominator. Read-only.
            recorder.observe_controller()
        for callback in tuple(self.listeners):
            callback()

    async def async_event(self, event):
        await self.async_evaluate()

    async def async_tick(self, _):
        await self.async_evaluate()

    async def async_renew_ems_requests(self, _):
        """Renew expiring HT3 requests without rerunning rooms/PID every 20s.

        Serialized with the normal evaluation so a stale low-load flow
        target cannot be renewed during an updated comfort/DHW decision.
        """
        async with self.lock:
            now = time.monotonic()
            try:
                await self.flow_temperature.evaluate(
                    now, protected=self._last_flow_protected)
            except Exception:
                self.flow_temperature.fault = "renewal_controller_error"
                self.flow_temperature.status = "renewal_controller_error"
                _LOGGER.exception("Flow command renewal suspended")
            try:
                self._observe_flow_performance(now)
            except Exception:
                _LOGGER.exception("Cycle-flow diagnostics failed; heating control unaffected")
            try:
                await self.selected_burner_power.evaluate(now)
            except Exception:
                self.selected_burner_power.fault = "renewal_controller_error"
                self.selected_burner_power.status = "renewal_controller_error"
                _LOGGER.exception("Burner selected-power renewal suspended")
            self.publish()

    async def set_mode(self, name, mode):
        self.rooms[name].mode = mode
        self.rooms[name].pid.reset()
        await self.save()
        await self.async_evaluate()

    async def set_target(self, name, target):
        room = self.rooms[name]
        target = clamp(float(target), 5, 30)
        if self.settings.get("enable_schedule", False):
            # A climate-card adjustment is temporary. Do not change the
            # scheduled helpers or the room's persisted manual target.
            room.manual_override_target = target
            duration = max(30, min(480, int(self.settings.get("manual_override_minutes", 120))))
            room.manual_override_until = time.monotonic() + duration * 60
            self._history_event("override", f"{name}: temporary target {target:.1f} °C",
                                room=name, details={"temperature_c": target})
        else:
            room.conf["target"] = target
            await self.save()
        await self.async_evaluate()

    async def set_global(self, key, value):
        setattr(self,key,bool(value))
        await self.save()
        await self.async_evaluate()

    def _room_temperature(self, room, now):
        """Opt-in backup after 2 minutes of continuous primary unavailability.

        The primary sensor is always preferred on recovery. Never invent a
        fallback source or trust very old backup temperature reports.
        """
        primary = self.hass.states.get(room.conf["temperature"])
        measured = temperature(primary)
        if measured is not None:
            room.fallback_temperature_since = None
            room.temperature_source = "primary"
            return measured
        if room.fallback_temperature_since is None:
            room.fallback_temperature_since = now
        room.temperature_source = "unavailable"
        fallback_entity = room.conf.get("temperature_fallback")
        if not fallback_entity or now - room.fallback_temperature_since < 120:
            return None
        backup = self.hass.states.get(fallback_entity)
        value = temperature(backup)
        if value is None:
            return None
        stamp = (getattr(backup, "last_reported", None)
                 or getattr(backup, "last_updated", None))
        if stamp is None:
            return None
        try:
            age = (dt_util.utcnow() - stamp).total_seconds()
        except (ValueError, TypeError):
            return None
        if age < -60 or age > 7200:
            return None
        room.temperature_source = "fallback"
        return value

    def _helper(self, key, default):
        entity = self.settings.get(key)
        state = self.hass.states.get(entity) if entity else None
        if state is None or state.state in ("unknown", "unavailable"):
            return default
        return state.state

    def _minutes(self, key, default):
        raw = str(self._helper(key, default))
        try:
            h, m, *_ = (int(v) for v in raw.split(":"))
            if not 0 <= h <= 23 or not 0 <= m <= 59:
                return self._minutes_default(default)
            return h * 60 + m
        except (TypeError, ValueError):
            return self._minutes_default(default)

    @staticmethod
    def _minutes_default(value):
        h,m = map(int,value.split(":"))
        return h*60+m

    def _enabled(self, entity):
        state = self.hass.states.get(entity) if entity else None
        return state is not None and state.state == STATE_ON

    def _presence(self):
        """Person entities use 'home', not 'on'; guest overrides win."""
        if self._enabled(self.settings.get("guest_override")):
            return True
        configured = False
        present = False
        entity = self.settings.get("house_occupancy")
        if entity:
            configured = True
            present |= self._enabled(entity)
        for person in self.settings.get("people", []):
            configured = True
            state = self.hass.states.get(person)
            present |= state is not None and state.state == "home"
        # Without configured occupancy tracking, preserve v0.2.2 behaviour.
        return present if configured else True

    def _return_preheat_room_authorisation(self, room):
        """Authorise holiday/work return preheat without gating ordinary rooms.

        Only explicitly listed guest bedrooms require their own occupancy ON.
        A bathroom linked exclusively to unoccupied guest bedrooms is likewise
        excluded, but an ordinary linked bedroom qualifies it. An empty house
        must NOT prevent preheating ordinary bedrooms, living areas or bathrooms.
        """
        guests = set(self.settings.get("holiday_guest_bedrooms") or [])
        conf = room.conf
        name = conf["name"]
        if conf.get("room_type") == "bedroom" and name in guests:
            entity = conf.get("occupancy")
            if not entity:
                return False, "guest_occupancy_not_configured"
            state = self.hass.states.get(entity)
            if state is None or state.state not in (STATE_ON, STATE_OFF):
                return False, "guest_occupancy_unavailable"
            return (True, "guest_occupied") if state.state == STATE_ON else (False, "guest_unoccupied")
        if conf.get("room_type") == "bathroom" and conf.get("linked_rooms"):
            linked = self._linked_rooms(room)
            if linked:
                if any(self._return_preheat_room_authorisation(r)[0] for r in linked):
                    return True, ("linked_room_qualifies" if any(
                        r.conf.get("room_type", "living") == "living" for r in linked)
                        else "linked_bedroom_qualifies")
                return False, "linked_guest_bedrooms_unoccupied"
        return True, "unrestricted"

    def _holiday_return_room_authorisation(self, room):
        """Compatibility for holiday-return diagnostics and existing tests."""
        allowed, reason = self._return_preheat_room_authorisation(room)
        return allowed, ("holiday_return_unrestricted" if reason == "unrestricted" else reason)

    def _bedroom_comfort_target(self, phase):
        """Resolve the morning/evening helper, with legacy helper fallback."""
        from .config_flow import SCHEDULE_TARGETS
        fallback = self._helper("bedroom_target", SCHEDULE_TARGETS["bedroom_target"])
        key = "bedroom_morning_target" if phase == "morning" else "bedroom_evening_target"
        raw = self._helper(key, fallback)
        try:
            return clamp(float(raw), 5, 30)
        except (TypeError, ValueError):
            try:
                return clamp(float(fallback), 5, 30)
            except (TypeError, ValueError):
                return SCHEDULE_TARGETS["bedroom_target"]

    def _return_comfort_target(self, room):
        """Occupied comfort target for return, regardless of weekday daytime setback.

        Without scheduling, preserve the room's configured manual target.
        """
        if not self.settings.get("enable_schedule", False):
            return clamp(float(room.conf["target"]), 5, 30)
        from .config_flow import SCHEDULE_TARGETS
        kind = room.conf.get("room_type", "living")
        if kind == "bedroom":
            return self._bedroom_comfort_target("evening")
        key = {"bathroom": "bathroom_evening_target"}.get(kind, "evening_target")
        try:
            return clamp(float(self._helper(key, SCHEDULE_TARGETS[key])), 5, 30)
        except (ValueError, TypeError):
            return float(SCHEDULE_TARGETS[key])

    def _preheat_minutes(self):
        temp = temperature(self.hass.states.get(self.settings.get("outdoor_temperature")))
        base = int(self.settings.get("preheat_base_minutes", 90))
        extra = float(self.settings.get("preheat_extra_minutes_per_degree", 8))
        reference = float(self.settings.get("preheat_reference_c", 15))
        allowance = base + max(0, reference - temp) * extra if temp is not None else base
        self.preheat_source = "outdoor_fallback"
        if self.settings.get("adaptive_preheat") and temp is not None:
            estimates = []
            for name, room in self.rooms.items():
                record = self.learning.get(name, {})
                # The same guest-room exclusion applies to both holiday and
                # work return. Unused guest bedrooms must not inflate the
                # adaptive lead time for the whole house.
                if (not room.conf.get("primary") or record.get("samples", 0) < 3
                        or not self._return_preheat_room_authorisation(room)[0]):
                    continue
                # Ignore rates learned far from the current outside conditions.
                if abs(temp - record.get("outside", temp)) > 12:
                    continue
                rate = max(0.05, float(record.get("rate", 0)))
                current = temperature(self.hass.states.get(room.conf.get("temperature")))
                if current is not None:
                    estimates.append(max(0, (self._return_comfort_target(room) - current) / rate * 60))
            if estimates:
                allowance = max(estimates) + int(self.settings.get("preheat_target_margin_minutes", 15))
                self.preheat_source = "learned"
        self.preheat_minutes = max(0, min(int(self.settings.get("max_preheat_minutes", 360)), int(allowance)))
        return self.preheat_minutes


    def _work_return_window_state(self, now_local, at_home_holiday):
        """Explain why scheduled work-return preheat is active or blocked.

        This runs on each evaluation so a user can diagnose a failure
        remotely, even before the work-return time window begins.
        """
        if not self.settings.get("enable_schedule", False):
            return False, "schedule_disabled"
        workday_entity = self.settings.get("workday")
        if workday_entity:
            state = self.hass.states.get(workday_entity)
            if state is None or state.state not in (STATE_ON, STATE_OFF):
                return False, "workday_unavailable"
        if not self._is_workday():
            return False, "not_workday"
        if at_home_holiday:
            return False, "holiday_at_home"
        if self.holiday_active:
            return False, "holiday_active"
        if self.house_present:
            return False, "house_present"
        if self.away:
            return False, "away_mode_enabled"
        if self.summer:
            return False, "summer_heating_off"
        evening = self._minutes("weekday_evening", "17:00")
        minute = now_local.hour * 60 + now_local.minute
        lead_minutes = self._preheat_minutes()
        if minute >= evening:
            return False, "after_return_time"
        if minute < evening - lead_minutes:
            return False, "before_preheat_window"
        return True, "active"

    def _occupied_with_delay(self, now):
        raw = self._presence()
        self.raw_house_present = raw
        delay = max(0.0, float(self.settings.get("absence_delay_minutes", 10))) * 60
        if not self._presence_observed:
            # On reload, Home Assistant can already know the house is away.
            # That is NOT a newly observed departure, so don't invent a
            # ten-minute grace window that suppresses work-return preheat.
            self._presence_observed = True
            self.house_absence_started = None if raw else now - delay
            return raw
        if raw:
            self.house_absence_started = None
            return True
        if self.house_absence_started is None:
            self.house_absence_started = now
        return (now - self.house_absence_started) < delay

    def _observe_heating(self, room, now, outside):
        """EMA of measured warming rate; only valid when boiler genuinely on.

        Ignore pauses, radiator shutdown, open windows and external-sensor gaps.
        Heating rates are conservative, clamped and require three samples.
        """
        name = room.conf["name"]
        valid = (room.measured is not None and outside is not None
                 and self.boiler_on and room.demand and not room.blocked_reason
                 and (room.effective_primary or self.boiler_requested)
                 and not self.calibration_paused and not self.holiday_active
                 and not self.away and not self.summer)
        if not valid:
            self.last_observation.pop(name, None)
            return
        prior = self.last_observation.get(name)
        if prior is None:
            self.last_observation[name] = (now, room.measured)
            return
        elapsed = now - prior[0]
        if elapsed < 240:
            return
        self.last_observation[name] = (now, room.measured)
        delta = room.measured - prior[1]
        if not (elapsed <= 1200 and 0.05 <= delta <= 1.5):
            return
        rate = 3600 * delta / elapsed
        if not 0.1 <= rate <= 8:
            return
        old = self.learning.get(name, {})
        self.learning[name] = {
            **old,  # keep morning-readiness learning while heating-rate EMA updates
            "rate": round((0.8 * old["rate"] + 0.2 * rate) if "rate" in old else rate, 3),
            "outside": round((0.8 * old["outside"] + 0.2 * outside) if "outside" in old else outside, 2),
            "samples": min(5000, int(old.get("samples", 0)) + 1),
        }

    def _record_morning_readiness(self):
        """Learn a bounded lead-time correction from authorised morning rooms.

        Only one observation per room/local date, during the first 10 minutes
        after scheduled rise. This is feedback, not a boiler control decision.
        """
        if (not self.settings.get("enable_schedule", False)
                or not self.house_present or not self.raw_house_present or self.away
                or self.holiday_active or self.summer):
            return False
        local = dt_util.now()
        minute = local.hour * 60 + local.minute
        if not 0 <= minute - self._rising_minute() <= 10:
            return False
        changed = False
        for room in self.rooms.values():
            conf = room.conf
            if room.mode == "off" or room.measured is None:
                continue
            configured = bool(conf.get("morning_preheat", False))
            linked = (conf.get("room_type") == "bathroom"
                      and bool(conf.get("linked_morning_preheat", False)))
            authorised = (
                configured and room.morning_preheat_status == "active_morning_hold"
            ) or (linked and room.target_reason == "linked_morning_hold")
            if not authorised:
                continue
            if room.blocked_reason in ("window_open", "window_unavailable",
                                       "temperature_unavailable"):
                continue
            name = conf["name"]
            record = dict(self.learning.get(name, {}))
            today = local.date().isoformat()
            if record.get("morning_readiness_date") == today:
                continue
            goal = (self._bathroom_morning_target() if linked
                    else self._morning_target(room))
            error = round(goal - room.measured, 2)
            try:
                old = max(0, min(45, int(record.get("morning_miss_minutes", 0))))
            except (ValueError, TypeError, OverflowError):
                old = 0
            if error > 0.5:
                new = min(45, old + min(12, max(5, round(error * 7))))
                reason = "below_target_at_rise"
            elif error < -0.3:
                new = max(0, old - 3)
                reason = "comfort_met_early"
            else:
                new = old
                reason = "comfort_near_target"
            record.update(
                morning_miss_minutes=new,
                morning_readiness_date=today,
                morning_readiness_error_c=error,
                morning_readiness_status=reason,
            )
            self.learning[name] = record
            changed = True
            self._history_event(
                "morning_readiness",
                f"{name}: {reason}; error {error:+.2f} °C; lead correction {new} min",
                room=name,
                details={"error_c": error, "correction_minutes": new},
            )
        return changed

    def _observe_flow_performance(self, now):
        """Observe cycle-aware selected-flow activity without changing EMS."""
        m = self.flow_temperature
        record = m.record or {}
        selected = bool(
            m.cycle_assist_active and not m.recovering and not m.fault
            and record.get("selected") is not None
            and m.baseline is not None
            and record["selected"] < m.baseline
            and m.actual is not None
            and abs(m.actual - record["selected"]) <= 0.1
            and m.status in (
                "modulating", "modulating_renewed", "modulating_waiting_renewal"
            )
        )
        self.performance.observe_flow(
            now, eligible=m.cycle_assist_active, selected=selected,
        )

    def _holiday_window(self):
        """Return (on_holiday, warming_before_return, holding_for_arrival).

        input_datetime contains local wall-clock date/time. Compare timestamps to
        remain accurate over daylight-saving changes; never infer a return date
        from a time-only helper.
        """
        self.holiday_return_at = None
        if not self._enabled(self.settings.get("holiday_enable")):
            self.holiday_return_status = "holiday_switch_off"
            return False, False, False
        entity = self.settings.get("holiday_return")
        state = self.hass.states.get(entity) if entity else None
        if state is None or state.state in ("unknown", "unavailable"):
            self.holiday_return_status = "return_datetime_missing"
            return True, False, False
        try:
            value = datetime.fromisoformat(state.state)
            # Reject time-only and otherwise incomplete values.
            if value.tzinfo is None:
                value = value.replace(tzinfo=dt_util.get_time_zone(self.hass.config.time_zone))
            self.holiday_return_at = value.isoformat()
            seconds_until = value.timestamp() - dt_util.now().timestamp()
            before = seconds_until > 0
            allowance_seconds = self._preheat_minutes() * 60
            hold_seconds = max(0, int(self.settings.get("holiday_return_hold_minutes", 120))) * 60
            preheat = before and seconds_until <= allowance_seconds
            holding = not before and -seconds_until < hold_seconds
            if self.summer:
                self.holiday_return_status = "summer_mode_inhibits_return_heating"
                return before, False, False
            self.holiday_return_status = (
                "preheating_before_return" if preheat else
                "holding_for_arrival" if holding else
                "holiday_setback" if before else "return_window_ended"
            )
            return before, preheat, holding
        except (ValueError, TypeError, OverflowError):
            _LOGGER.warning("Holiday return must be an input_datetime with date and time")
            self.holiday_return_status = "return_datetime_invalid"
            return True, False, False

    def _is_workday(self):
        entity = self.settings.get("workday")
        if entity:
            state = self.hass.states.get(entity)
            # Missing Workday data must not be treated as a working day.
            return state is not None and state.state == STATE_ON
        return dt_util.now().weekday() < 5

    def _scheduled_target(self, room):
        """Returns (target, phase, nighttime) using HA-local time."""
        if not self.settings.get("enable_schedule", False):
            return float(room.conf["target"]), "manual", False
        from .config_flow import SCHEDULE_TIMES, SCHEDULE_TARGETS
        minute_now = dt_util.now().hour * 60 + dt_util.now().minute
        weekend = not self._is_workday() or self._enabled(self.settings.get("holiday_at_home"))
        timepoint = lambda k: self._minutes(k, SCHEDULE_TIMES[k])
        early = str(self._helper("early_start_enable", "off")) == STATE_ON and not self._enabled(self.settings.get("holiday_at_home"))
        start = timepoint("early_start_time") if early else (timepoint("weekend_rise") if weekend else timepoint("weekday_morning"))
        bedtime = timepoint("weekend_bed") if weekend else timepoint("weekday_bed")
        if minute_now < start or minute_now >= bedtime:
            return float(self.settings.get("night_frost_target", 8.0)), "night", True
        if weekend:
            phase = "morning" if minute_now < timepoint("weekday_evening") else "evening"
        elif minute_now < timepoint("weekday_work"):
            phase = "morning"
        elif minute_now < timepoint("weekday_evening"):
            phase = "day"
        else:
            phase = "evening"
        if getattr(self, "work_preheating", False) and phase == "day":
            phase = "evening"
        kind = room.conf.get("room_type", "living")
        if kind == "bathroom":
            key = {"morning":"bathroom_morning_target", "day":"bathroom_day_target", "evening":"bathroom_evening_target"}[phase]
        elif kind == "bedroom":
            if phase != "day":
                return self._bedroom_comfort_target(phase), phase, False
            key = "day_bedroom_target"
        else:
            # A living room occupied during the workday must not inherit the
            # unoccupied setback: occupancy arbitration happens later.
            key = "morning_target" if phase == "morning" else "evening_target"
        try:
            target = float(self._helper(key, SCHEDULE_TARGETS[key]))
        except (TypeError, ValueError):
            target = SCHEDULE_TARGETS[key]
        return clamp(target, 5, 30), phase, False

    def _rising_minute(self):
        """Use the same Workday, weekend and early-start helpers as schedules."""
        from .config_flow import SCHEDULE_TIMES
        at_home = self._enabled(self.settings.get("holiday_at_home"))
        weekend = not self._is_workday() or at_home
        early = self._enabled(self.settings.get("early_start_enable")) and not at_home
        key = "early_start_time" if early else ("weekend_rise" if weekend else "weekday_morning")
        return self._minutes(key, SCHEDULE_TIMES[key])

    def _early_occupancy_window(self, minute_now):
        """Morning-only occupancy exception, not a general night-time override.

        A person using a room early in the morning may heat that room before
        the scheduled rising time. The earliest allowed clock time is
        configurable; late-night activity must never defeat bedtime.
        """
        if not self.settings.get("enable_schedule", False):
            return False
        from .config_flow import SCHEDULE_TIMES
        earliest = self._minutes("early_occupancy_from", SCHEDULE_TIMES.get("early_occupancy_from", "04:00"))
        rising = self._rising_minute()
        # Both are morning wall-clock times. Do not wrap into the previous
        # evening if the configured earliest time is after rising.
        return earliest <= minute_now < rising

    def _linked_rooms(self, room):
        """Resolve only eligible links; stale names and bathroom cycles are ignored."""
        return [self.rooms[n] for n in dict.fromkeys(room.conf.get("linked_rooms", []))
                if n in self.rooms and n != room.conf["name"]
                and self.rooms[n].conf.get("room_type", "living") in ("bedroom", "living")]

    def _linked_context(self, room, minute_now, outside):
        """Compute linked room presence and scheduled morning preparation.

        A bedroom PIR is not a reliable sleeper detector. House presence can
        therefore authorise scheduled morning warming when explicitly enabled.
        Links are never a path around summer/holiday/window safety gates.
        """
        conf = room.conf
        names = [r.conf["name"] for r in self._linked_rooms(room)]
        if not names:
            return False, False, 0, "no_valid_links"
        room.linked_occupied = tuple(n for n in names if
            self._enabled(self.rooms[n].conf.get("occupancy")))
        if not self.settings.get("enable_schedule", False):
            return False, False, 0, "schedule_disabled"
        # Scheduled preheating must not depend on bedroom motion sensors.
        # An input_boolean in a linked bedroom is an explicit request to
        # preheat; while any such helper is configured, a false value must not
        # be bypassed by a generic house-presence fallback.
        bedrooms = [n for n in names if self.rooms[n].conf.get("room_type") == "bedroom"]
        linked_booleans = [self.rooms[n].conf.get("occupancy") for n in bedrooms
                           if str(self.rooms[n].conf.get("occupancy", "")).startswith("input_boolean.")]
        linked_active = bool(room.linked_occupied)
        local_boolean = str(conf.get("occupancy", "")).startswith("input_boolean.")
        if local_boolean:
            authorised = self._enabled(conf.get("occupancy"))
        else:
            authorised = linked_active or (bool(bedrooms) and not linked_booleans and bool(
                conf.get("linked_house_presence_fallback", True)))
        authorised &= self.house_present and not self.away and not self.holiday_active and not self.summer
        target = self._bathroom_morning_target()
        allowance, method = preheat_allowance(conf, room.measured, target, outside,
            self.learning.get(conf["name"]), float(self.settings.get("preheat_reference_c", 15)),
            morning=True)
        room.linked_preheat_minutes = allowance
        room.linked_preheat_method = method
        window = morning_window(minute_now, self._rising_minute(), allowance,
                                int(conf.get("linked_morning_hold_minutes", 90)))
        preparatory = authorised and bool(conf.get("linked_morning_preheat", False)) and window.preheating
        morning_hold = authorised and bool(conf.get("linked_morning_preheat", False)) and window.morning_hold
        return preparatory, morning_hold, allowance, method

    def _morning_target(self, room):
        """Morning setpoint for this type of room, from existing HA helpers."""
        from .config_flow import SCHEDULE_TARGETS
        kind = room.conf.get("room_type", "living")
        if kind == "bedroom":
            return self._bedroom_comfort_target("morning")
        key = {"bathroom": "bathroom_morning_target"}.get(kind, "morning_target")
        try:
            return clamp(float(self._helper(key, SCHEDULE_TARGETS[key])), 5, 30)
        except (TypeError, ValueError):
            return SCHEDULE_TARGETS[key]

    def _room_morning_context(self, room, minute_now, outside):
        """Evaluate a room's selected morning schedule and occupancy trigger."""
        conf = room.conf
        if not conf.get("morning_preheat", False):
            return False, False
        if not self.settings.get("enable_schedule", False):
            room.morning_preheat_status = "schedule_disabled"
            return False, False
        if self.away or self.holiday_active or self.summer:
            room.morning_preheat_status = "heating_inhibited"
            return False, False
        entity = conf.get("occupancy")
        sensor = self.hass.states.get(entity) if entity else None
        state = sensor.state if sensor else None
        authorised, trigger = preheat_authorisation(
            entity, state, self.house_present,
            bool(conf.get("morning_house_presence_fallback", True)))
        room.morning_preheat_trigger = trigger

        target = self._morning_target(room)
        estimated_conf = {
            "linked_preheat_minutes": conf.get("morning_preheat_minutes", 45),
            "linked_preheat_max_minutes": conf.get("morning_preheat_max_minutes", 180),
            "linked_extra_minutes_per_degree": conf.get("morning_extra_minutes_per_degree", 3),
        }
        allowance, method = preheat_allowance(
            estimated_conf, room.measured, target, outside,
            self.learning.get(conf["name"]),
            float(self.settings.get("preheat_reference_c", 15)),
            morning=True,
        )
        room.morning_preheat_minutes = allowance
        room.morning_preheat_method = method
        window = morning_window(minute_now, self._rising_minute(), allowance,
                                int(conf.get("morning_hold_minutes", 90)))
        if not authorised:
            room.morning_preheat_status = "not_authorised"
        elif window.preheating:
            room.morning_preheat_status = "active_preheat"
        elif window.morning_hold:
            room.morning_preheat_status = "active_morning_hold"
        else:
            room.morning_preheat_status = "outside_morning_window"
        return authorised and window.preheating, authorised and window.morning_hold


    @staticmethod
    def _clock_minute(raw: str, default: int) -> int:
        """Parse an HA time-selector value without requiring a helper."""
        try:
            hour, minute, *_ = (int(n) for n in str(raw).split(":"))
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return hour * 60 + minute
        except (TypeError, ValueError):
            pass
        return default

    def _room_evening_context(self, room, minute_now, outside, *, holiday_return_active):
        """Optional bedroom comfort before evening use.

        Regular selected bedrooms preheat while the house is occupied even
        with their local occupancy OFF. Selected guest bedrooms instead require
        their own occupancy entity ON (input_boolean is recommended).
        """
        conf = room.conf
        if conf.get("room_type") != "bedroom" or not conf.get("evening_preheat", False):
            return False, False
        if not self.settings.get("enable_schedule", False):
            room.evening_preheat_status = "schedule_disabled"
            return False, False
        if self.away or self.holiday_active or self.summer or holiday_return_active:
            room.evening_preheat_status = "heating_inhibited"
            return False, False
        if not self.house_present:
            room.evening_preheat_status = "house_absent"
            return False, False
        if room.mode == "off":
            room.evening_preheat_status = "room_off"
            return False, False
        window_entity = conf.get("window")
        if window_entity:
            window_state = self.hass.states.get(window_entity)
            if window_state is None or window_state.state not in (STATE_ON, STATE_OFF):
                room.evening_preheat_status = "window_unavailable"
                return False, False
            if window_state.state == STATE_ON:
                room.evening_preheat_status = "window_open"
                return False, False
        is_guest = conf["name"] in self.settings.get("holiday_guest_bedrooms", [])
        guest_restriction = bool(conf.get("evening_guest_requires_occupancy", True))
        if is_guest and guest_restriction:
            entity = conf.get("occupancy")
            state = self.hass.states.get(entity) if entity else None
            if not entity:
                room.evening_preheat_trigger = "guest_occupancy_not_configured"
                room.evening_preheat_status = "guest_occupancy_not_configured"
                return False, False
            if state is None or state.state not in (STATE_ON, STATE_OFF):
                room.evening_preheat_trigger = "guest_occupancy_unavailable"
                room.evening_preheat_status = "guest_occupancy_unavailable"
                return False, False
            if state.state != STATE_ON:
                room.evening_preheat_trigger = "guest_unoccupied"
                room.evening_preheat_status = "guest_unoccupied"
                return False, False
            room.evening_preheat_trigger = "guest_room_occupied"
        else:
            room.evening_preheat_trigger = ("guest_occupancy_requirement_disabled" if is_guest
                                            else "house_present_non_guest")
        from .config_flow import SCHEDULE_TIMES
        weekend = not self._is_workday() or self._enabled(self.settings.get("holiday_at_home"))
        bedtime_key = "weekend_bed" if weekend else "weekday_bed"
        bedtime = self._minutes(bedtime_key, SCHEDULE_TIMES[bedtime_key])
        ready = self._clock_minute(conf.get("evening_ready_time", "20:00"), 1200)
        room.evening_ready_time = f"{ready//60:02d}:{ready%60:02d}"
        # The ready time is a local evening time; a midnight bedtime is
        # supported, but midnight *ready* is deliberately not.
        if not (12 * 60 <= ready < 24 * 60):
            room.evening_preheat_status = "invalid_evening_ready_time"
            return False, False
        goal = self._bedroom_comfort_target("evening")
        allowance_conf = {
            "linked_preheat_minutes": conf.get("evening_preheat_minutes", 90),
            "linked_preheat_max_minutes": conf.get("evening_preheat_max_minutes", 240),
            "linked_extra_minutes_per_degree": conf.get("evening_extra_minutes_per_degree", 4),
            "linked_preheat_margin_minutes": conf.get("evening_preheat_margin_minutes", 15),
        }
        allowance, method = preheat_allowance(
            allowance_conf, room.measured, goal, outside,
            self.learning.get(conf["name"]),
            float(self.settings.get("preheat_reference_c", 15)),
        )
        room.evening_preheat_minutes = allowance
        room.evening_preheat_method = method
        # Don't permit a readiness time at or after bedtime (same calendar
        # day), as this could cause unintended overnight warming.
        if ready == bedtime or (bedtime >= 12 * 60 and ready >= bedtime):
            room.evening_preheat_status = "ready_time_not_before_bedtime"
            return False, False
        schedule = evening_window(minute_now, ready, bedtime, allowance)
        if schedule.preheating:
            room.evening_preheat_status = "active_preheat"
        elif schedule.holding:
            room.evening_preheat_status = "active_comfort_hold"
        else:
            room.evening_preheat_status = "outside_evening_window"
        return schedule.preheating, schedule.holding

    def _bathroom_morning_target(self):
        from .config_flow import SCHEDULE_TARGETS
        try:
            return clamp(float(self._helper("bathroom_morning_target",
                           SCHEDULE_TARGETS["bathroom_morning_target"])), 5, 30)
        except (ValueError, TypeError):
            return SCHEDULE_TARGETS["bathroom_morning_target"]

    @staticmethod
    def _update_room_demand(room, now, previous, nighttime):
        if room.blocked_reason:
            room.demand = False
            room.output = 0
            room.demand_reason = room.blocked_reason
            room.pid.reset()
            return
        if room.sensor_grace_reason:
            # Only reachable for a recently confirmed existing call.
            # Never calculate PID with an unavailable measurement or reset it.
            room.demand_reason = "sensor_dropout_grace_" + room.sensor_grace_reason
            return
        error = room.effective_target - room.measured
        room.demand = error > (-0.25 if room.demand else 0.25)
        room.output = (room.pid.calculate(room.effective_target, room.measured, now-previous)
                       if room.demand and not nighttime else 0)
        if not room.demand or nighttime:
            room.pid.reset()
        room.demand_reason = room.target_reason if room.demand else "temperature_satisfied"

    async def async_evaluate(self):
        async with self.lock:
            now = time.monotonic()
            self.house_present = self._occupied_with_delay(now)
            self.holiday_active, holiday_preheat, holiday_hold = self._holiday_window()
            self.holiday_return_preheating = holiday_preheat
            self.holiday_return_holding = holiday_hold
            holiday_return_active = holiday_preheat or holiday_hold
            at_home_holiday = self._enabled(self.settings.get("holiday_at_home"))
            now_local = dt_util.now()
            # Work-return preheating depends on effective absence, not merely
            # the user's location. Track the first blocking condition so the
            # status sensor can explain exactly why heat was not requested.
            work_preheat, self.work_return_status = self._work_return_window_state(
                now_local, at_home_holiday
            )
            self.work_preheating = work_preheat
            self.preheating = holiday_preheat or work_preheat
            heat_allowed = not self.summer or self.away or self.holiday_active
            self.calibration_paused = False
            # Read all room sensors first; evaluate linked rooms in a second
            # pass so configuration order cannot affect bathroom decisions.
            outside = temperature(self.hass.states.get(self.settings.get("outdoor_temperature")))
            # Uses the existing configured outdoor sensor. Default OFF, never
            # creates heating requests, and fails open if the sensor disappears.
            self.mild_weather.observe(outside, self.settings, now)
            minute_now = now_local.hour * 60 + now_local.minute
            snapshots = {}
            for room in self.rooms.values():
                conf = room.conf
                previous = room.last_tick
                room.last_tick = now
                room.measured = self._room_temperature(room, now)
                window = self.hass.states.get(conf.get("window")) if conf.get("window") else None
                occupied = self.hass.states.get(conf.get("occupancy")) if conf.get("occupancy") else None
                room.blocked_reason = None
                room.target_reason = "scheduled"
                room.linked_occupied = ()
                room.linked_heating = ()
                room.linked_preheat_minutes = 0
                room.linked_preheat_method = "not_applicable"
                room.morning_preheat_minutes = 0
                room.morning_preheat_method = "not_applicable"
                room.morning_preheat_trigger = "not_configured"
                room.morning_preheat_status = "not_configured"
                room.evening_preheat_minutes = 0
                room.evening_preheat_method = "not_applicable"
                room.evening_preheat_status = "not_configured"
                room.evening_preheat_trigger = "not_configured"
                room.evening_ready_time = str(conf.get("evening_ready_time", "20:00"))[:5]
                room.effective_primary = bool(conf.get("primary", True))
                scheduled, room.schedule_phase, nighttime = self._scheduled_target(room)
                # Motion/PIR occupancy changes should not discard an explicit
                # thermostat request. Intentional input_boolean transitions
                # still clear it.
                occ_state = occupied.state if occupied is not None else None
                if occ_state in (STATE_ON, STATE_OFF):
                    if (str(conf.get("occupancy", "")).startswith("input_boolean.")
                            and room.last_occupancy_state in (STATE_ON, STATE_OFF)
                            and occ_state != room.last_occupancy_state
                            and room.manual_override_target is not None):
                        room.manual_override_target = None
                        room.manual_override_until = None
                        self._history_event("override", f"{conf['name']}: occupancy manually changed; override ended", room=conf['name'])
                    room.last_occupancy_state = occ_state
                # The period *before rising* is also labelled nighttime.
                # Only clear a previous evening's override at actual bedtime,
                # never an early-morning manual request.
                from .config_flow import SCHEDULE_TIMES
                weekend = not self._is_workday() or self._enabled(self.settings.get("holiday_at_home"))
                bedtime_key = "weekend_bed" if weekend else "weekday_bed"
                actual_bedtime = self._minutes(bedtime_key, SCHEDULE_TIMES[bedtime_key])
                if room.manual_override_target is not None:
                    reason = None
                    if room.manual_override_until is not None and now >= room.manual_override_until:
                        reason = "duration expired"
                    elif nighttime and minute_now >= actual_bedtime:
                        reason = "bedtime"
                    if reason:
                        room.manual_override_target = None
                        room.manual_override_until = None
                        self._history_event("override", f"{conf['name']}: {reason}; override ended", room=conf['name'])
                room.holiday_return_authorisation = "not_in_return_window"
                room.work_return_authorisation = "not_in_work_return_window"
                if nighttime and not holiday_return_active:
                    self.calibration_paused = True
                if holiday_return_active:
                    # Holiday return is a deliberate comfort request even if
                    # Away remains enabled, the house is empty, or it's a weekday
                    # afternoon whose ordinary profile is a daytime setback.
                    nighttime = False
                    room.schedule_phase = ("holiday_return_preheat" if holiday_preheat
                                           else "holiday_return_hold")
                    permitted, reason = self._holiday_return_room_authorisation(room)
                    room.holiday_return_authorisation = reason
                    if permitted:
                        goal = self._return_comfort_target(room)
                        room.target_reason = ("holiday_return_preheat" if holiday_preheat
                                              else "holiday_return_hold")
                    else:
                        goal = float(self.settings.get(CONF_FROST, DEFAULT_FROST))
                        room.target_reason = "holiday_return_" + reason
                elif self.away or self.holiday_active:
                    goal = float(self.settings.get(CONF_FROST, DEFAULT_FROST))
                    room.target_reason = "holiday_minimum"
                elif self.work_preheating:
                    permitted, reason = self._return_preheat_room_authorisation(room)
                    room.work_return_authorisation = reason
                    if permitted:
                        goal = scheduled
                        room.target_reason = "work_return_preheat"
                    else:
                        # The house is still empty during work-return preheat;
                        # preserve the normal absent/frost setback for guest
                        # rooms instead of silently demanding the boiler.
                        goal = float(self.settings.get(CONF_FROST, DEFAULT_FROST))
                        room.target_reason = "work_return_" + reason
                        room.schedule_phase = "work_return_guest_excluded"
                elif occupied is not None and occupied.state == STATE_ON:
                    room.last_occupancy = now
                    goal = scheduled
                    room.target_reason = "room_occupied"
                elif conf.get("occupancy") and (occupied is None or occupied.state not in (STATE_ON, STATE_OFF)):
                    goal = min(scheduled, float(conf["unoccupied_target"]))
                    room.target_reason = "room_occupancy_unavailable_setback"
                elif conf.get("occupancy") and (room.last_occupancy is None or now-room.last_occupancy > 900):
                    goal = min(scheduled, float(conf["unoccupied_target"]))
                    room.target_reason = "room_unoccupied_setback"
                else:
                    goal = scheduled
                    room.target_reason = "occupancy_grace_period" if conf.get("occupancy") else "scheduled"
                if not self.house_present and not self.preheating and not holiday_return_active and not at_home_holiday:
                    goal = min(goal, float(self.settings.get(CONF_FROST, DEFAULT_FROST)))
                    room.target_reason = "house_absent_setback"

                # Occupancy can bring forward heating for the *occupied room*
                # during the early-morning window, without changing other
                # rooms or overriding the previous evening's bedtime. Bedroom
                # occupancy input_booleans often remain on while asleep, so
                # this option defaults off for bedrooms, on for living rooms
                # and bathrooms. It is independent of scheduled preheating.
                early_allowed = conf.get(
                    "early_occupancy_heating",
                    conf.get("room_type", "living") in ("living", "bathroom"),
                )
                if (nighttime and early_allowed and occupied is not None
                        and occupied.state == STATE_ON and self._early_occupancy_window(minute_now)
                        and not self.away and not self.holiday_active and not self.summer
                        and room.mode != "off"):
                    goal = self._morning_target(room)
                    room.target_reason = "early_occupied_morning"
                    room.schedule_phase = "early_occupied_morning"
                    nighttime = False

                # Any selected bedroom, living room or bathroom can warm
                # before rising. For input_boolean occupancy this is permitted
                # only while that room's boolean is ON.
                morning_pre, morning_hold = self._room_morning_context(
                    room, minute_now, outside)
                if (morning_pre or morning_hold) and not holiday_return_active:
                    goal = max(goal, self._morning_target(room))
                    room.target_reason = ("morning_room_preheat" if morning_pre
                                          else "morning_room_hold")
                    if morning_pre:
                        room.schedule_phase = "morning_room_preheat"
                    if conf.get("morning_allow_boiler", False):
                        room.effective_primary = True
                    nighttime = False

                # Bedroom-specific evening warm-up overrides an unoccupied
                # setback before the configured ready time and maintains the
                # room's ordinary bedroom target until bedtime. It never
                # changes the separate overnight frost setback.
                evening_pre, evening_hold = self._room_evening_context(
                    room, minute_now, outside,
                    holiday_return_active=holiday_return_active,
                )
                if evening_pre or evening_hold:
                    goal = max(goal, self._bedroom_comfort_target("evening"))
                    room.target_reason = (
                        "evening_bedroom_preheat" if evening_pre
                        else "evening_bedroom_comfort_hold"
                    )
                    room.schedule_phase = (
                        "evening_bedroom_preheat" if evening_pre
                        else "evening_bedroom_hold"
                    )
                    if conf.get("evening_allow_boiler", True):
                        room.effective_primary = True
                    nighttime = False

                # A shared bathroom may link to bedrooms and living rooms. Any linked
                # occupied room qualifies; optionally house presence alone
                # permits pre-rise heating (important for sleeping occupants).
                if conf.get("room_type") == "bathroom" and conf.get("linked_rooms"):
                    pre, hold, _, _ = self._linked_context(room, minute_now, outside)
                    if (pre or hold) and not holiday_return_active:
                        goal = max(goal, self._bathroom_morning_target())
                        room.target_reason = "linked_morning_preheat" if pre else "linked_morning_hold"
                        if pre:
                            room.schedule_phase = "linked_morning_preheat"
                        # Explicitly permitted bathroom boiler calls during the
                        # preheat/hold window, regardless of normal primary flag.
                        if conf.get("linked_allow_morning_boiler", False):
                            room.effective_primary = True
                        nighttime = False

                # A deliberate early-morning adjustment must remain active
                # until its timeout even after the bathroom PIR goes OFF. Only
                # allow this within the existing early-occupancy window while
                # the house is present; do not turn ordinary night into a
                # general overnight heating period.
                if (room.manual_override_target is not None and nighttime
                        and self._early_occupancy_window(minute_now)
                        and self.house_present
                        and not self.away and not self.holiday_active
                        and not self.summer):
                    nighttime = False
                    room.schedule_phase = "manual_early_morning"
                # An explicit HeatFlow thermostat adjustment is a deliberate
                # request for heat. Continue to respect manual Away, Holiday,
                # Summer Off, window and disabled-room protections.
                if (room.manual_override_target is not None and not nighttime
                        and not self.summer
                        and (not self.away and not self.holiday_active or holiday_return_active)
                        and (not holiday_return_active or self._holiday_return_room_authorisation(room)[0])):
                    goal = room.manual_override_target
                    room.target_reason = "temporary_thermostat_override"
                    # A deliberate manual call is allowed to request CH even
                    # for a normally secondary linked radiator.
                    room.effective_primary = True
                # Only an already-warm, normally scheduled living room can
                # receive the optional gentle daytime reduction. The original
                # target, all effective targets and resulting heat calls are
                # independently recorded by the new history sensors.
                room.weather_original_target_c = goal
                adjusted_goal, reduction = self.mild_weather.target_for(
                    room, goal, protected=(
                        not self.settings.get("enable_schedule", False)
                        or not self.house_present or self.away or self.summer
                        or self.holiday_active or holiday_return_active
                        or self.preheating or self.work_preheating or nighttime
                        or morning_pre or morning_hold
                        or evening_pre or evening_hold
                        or self._enabled(self.settings.get("holiday_at_home"))
                        or window is not None and window.state == STATE_ON
                        or bool(conf.get("window")) and (
                            window is None or window.state not in (STATE_ON, STATE_OFF))
                    ))
                room.effective_target = adjusted_goal
                room.weather_adjusted = reduction > 0
                room.weather_reduction_c = reduction
                goal = adjusted_goal
                # An MQTT/Zigbee2MQTT restart can briefly make multiple room
                # inputs unavailable simultaneously. Preserve only recently
                # proven *existing* demand for 60s. Confirmed window-open,
                # explicit room OFF, Summer OFF, target reduction and night
                # safety conditions always take precedence.
                window_missing = bool(conf.get("window")) and (
                    window is None or window.state not in (STATE_ON, STATE_OFF)
                )
                temperature_missing = room.measured is None
                room.sensor_grace_reason = None
                room.sensor_grace_remaining_seconds = 0
                if room.mode == "off" or not heat_allowed or (nighttime and not self.away and room.measured is not None and room.measured >= goal + 0.25):
                    room.blocked_reason = "off"
                elif window is not None and window.state == STATE_ON:
                    room.blocked_reason = "window_open"
                elif window_missing or temperature_missing:
                    remaining = retained_call_seconds(
                        was_calling=room.demand,
                        last_valid_at=room.last_valid_sensor_at,
                        last_valid_target=room.last_valid_sensor_target,
                        current_target=goal,
                        now=now,
                        hard_blocked=self.summer or (nighttime and not holiday_return_active),
                    )
                    if remaining:
                        if window_missing and temperature_missing:
                            room.sensor_grace_reason = "temperature_and_window_unavailable"
                        elif window_missing:
                            room.sensor_grace_reason = "window_unavailable"
                        else:
                            room.sensor_grace_reason = "temperature_unavailable"
                        room.sensor_grace_remaining_seconds = remaining
                    else:
                        room.blocked_reason = (
                            "window_unavailable" if window_missing
                            else "temperature_unavailable"
                        )
                else:
                    # The last valid timestamp is updated only when both the
                    # temperature and any configured window input are valid.
                    room.last_valid_sensor_at = now
                    room.last_valid_sensor_target = goal
                snapshots[room.conf["name"]] = (previous, nighttime)

            for room in self.rooms.values():
                if room.conf.get("room_type") != "bathroom":
                    previous, nighttime = snapshots[room.conf["name"]]
                    self._update_room_demand(room, now, previous, nighttime)

            # Linked source rooms are evaluated before bathrooms, irrespective of the
            # order in which the user created their rooms.
            for room in self.rooms.values():
                conf = room.conf
                if conf.get("room_type") != "bathroom":
                    continue
                previous, nighttime = snapshots[conf["name"]]
                linked = self._linked_rooms(room)
                room.linked_heating = tuple(r.conf["name"] for r in linked if r.demand)
                # Bedrooms retain demand-based linking. Living rooms qualify on
                # actual occupancy even when already warm; no presence fallback.
                living_occupied = any(r.conf.get("room_type", "living") == "living"
                    and self._enabled(r.conf.get("occupancy")) for r in linked)
                bedroom_heating = any(r.conf.get("room_type") == "bedroom"
                                      and r.demand for r in linked)
                if ((living_occupied or bedroom_heating) and conf.get("linked_opportunistic", True)
                        and self.house_present and not self.away and not self.holiday_active
                        and not self.summer and not nighttime
                        and room.target_reason not in ("linked_morning_preheat", "linked_morning_hold",
                                                       "temporary_thermostat_override")
                        and room.target_reason not in ("room_occupied", "morning_room_preheat", "morning_room_hold")):
                    scheduled, _, _ = self._scheduled_target(room)
                    if scheduled > room.effective_target:
                        room.effective_target = scheduled
                        room.target_reason = ("linked_living_room_occupied" if living_occupied
                                              else "opportunistic_linked_bedroom")
                self._update_room_demand(room, now, previous, nighttime)

            self.morning_preheating = any(
                r.target_reason in ("morning_room_preheat", "linked_morning_preheat")
                for r in self.rooms.values()
            )
            self.evening_preheating = any(
                r.target_reason == "evening_bedroom_preheat"
                for r in self.rooms.values()
            )
            raw_primary = any(r.demand and r.effective_primary for r in self.rooms.values())
            self.low_demand_raw_request = raw_primary
            # This optional gate never modifies individual room PID decisions.
            # Protect holiday, work and room-specific preheating/comfort holds,
            # manual overrides and any unavailable Zigbee sensor inputs.
            burner_id = cycle_source(self.settings, self.ems.sources, "ems_burner")
            ems_ch_id = cycle_source(self.settings, self.ems.sources, "ems_ch")
            ems_dhw_id = cycle_source(self.settings, self.ems.sources, "ems_dhw")
            burner_firing = binary_state(self.hass.states.get(burner_id)) == 1 if burner_id else False
            ch_active = binary_state(self.hass.states.get(ems_ch_id)) == 1 if ems_ch_id else False
            dhw_active = any(
                binary_state(self.hass.states.get(entity_id)) == 1
                for entity_id in (
                    ems_dhw_id, "binary_sensor.boiler_dhw_charging",
                    "binary_sensor.boiler_dhw_3wayvalve",
                ) if entity_id
            )
            any_primary = self.low_demand.evaluate(
                self.rooms.values(), self.settings, now,
                raw_request=raw_primary,
                protected_comfort=(
                    self.preheating or holiday_return_active
                    or self.morning_preheating or self.evening_preheating
                ),
                burner_firing=burner_firing, ch_active=ch_active,
                dhw_active=dhw_active,
            )
            self.boiler_requested = any_primary
            self.performance.observe(now, any_primary)
            for room in self.rooms.values():
                self._observe_heating(room, now, outside)
            # Secondary rooms cannot independently call heat; they only
            # participate while a primary room is calling the boiler.
            # When opted in, compare the ordinary PID target against the
            # TRV's *own* sensor, which may read artificially warm next to
            # the radiator. The separate room sensor remains authoritative
            # for whether heat is requested and when it should stop.
            for room in self.rooms.values():
                trv_state = self.hass.states.get(room.conf["trv"])
                room.trv_internal_temperature = read_trv_temperature(trv_state)
                room.trv_compensation_applied = False
                eligible = (not room.blocked_reason and room.demand
                            and (room.effective_primary or any_primary))
                if not eligible:
                    trv_target = 5.0
                    room.trv_base_target = 5.0
                    room.trv_compensation_status = (
                        "not_heating" if room.conf.get("trv_internal_temp_compensation", False)
                        else "disabled"
                    )
                else:
                    base = clamp(room.effective_target + room.output, 5, 30)
                    room.trv_base_target = base
                    trv_target = base
                    if room.conf.get("trv_internal_temp_compensation", False):
                        trv_target, status = trv_boosted_setpoint(
                            base,
                            room.trv_internal_temperature,
                            room.conf.get("trv_open_margin_c", 1.5),
                        )
                        room.trv_compensation_status = status
                        room.trv_compensation_applied = trv_target > base + 0.01
                    else:
                        room.trv_compensation_status = "disabled"
                room.trv_target = trv_target
                await self._write_trv(room, trv_target)
                position_entity = room.conf.get("valve_position_sensor")
                self.trv_response.observe(
                    room.conf["name"],
                    position_sensor=position_entity,
                    requested_heat=room.demand,
                    participating=eligible,
                    requested_target=room.trv_quantized_target,
                    trv_internal=room.trv_internal_temperature,
                    trv_state=self.hass.states.get(room.conf["trv"]),
                    position_state=self.hass.states.get(position_entity) if position_entity else None,
                    now=now,
                    now_utc=dt_util.utcnow(),
                )
                # Optional position feedback and universal command/comfort
                # monitoring are read-only. Only confirmed CH firing counts:
                # no DHW heat or mere relay-demand time is attributed.
                self.trv_response.assess_heating(
                    room.conf["name"],
                    room_temperature=room.measured,
                    room_target=room.effective_target,
                    room_temperature_state=self.hass.states.get(room.conf["temperature"]),
                    ch_firing=(bool(burner_firing and ch_active and not dhw_active
                                    and any_primary)),
                    ch_telemetry_available=(
                        burner_id is not None and ems_ch_id is not None
                        and binary_state(self.hass.states.get(burner_id)) is not None
                        and binary_state(self.hass.states.get(ems_ch_id)) is not None
                        and ems_dhw_id is not None
                        and binary_state(self.hass.states.get(ems_dhw_id)) is not None
                    ),
                    now=now,
                    now_utc=dt_util.utcnow(),
                )
            await self._set_relay(self.settings[CONF_HEAT_SWITCH], any_primary, now)
            # True room occupancy is sufficient for a DHW request, even if an
            # away/holiday flag has inadvertently been left on. This is an
            # independent control path from space-heating occupancy arbitration.
            self.hot_water_decision = self._dhw.update(
                now=now,
                rooms=self.settings.get(CONF_ROOMS, []),
                state_of=lambda entity_id: (
                    state.state if (state := self.hass.states.get(entity_id)) else None
                ),
                enabled=bool(self.settings.get("occupancy_hot_water", False)),
                min_seconds=int(self.settings.get("hot_water_min_occupancy_seconds", 60)),
                max_minutes=int(self.settings.get("hot_water_max_run_minutes", 0)),
            )
            self.hot_water_occupancy_requested = self.hot_water_decision.demand
            self.hot_water_requested = bool(self.hot_water or self.hot_water_occupancy_requested)
            hw_switch = self.settings.get(CONF_HOT_WATER_SWITCH)
            if hw_switch:
                await self._simple_relay(hw_switch, self.hot_water_requested)
                relay_state = self.hass.states.get(hw_switch)
                self.hot_water_relay_on = (
                    None if relay_state is None or relay_state.state not in (STATE_ON, STATE_OFF)
                    else relay_state.state == STATE_ON
                )
                if self.hot_water_relay_on is None:
                    self.hot_water_reason = "hot_water_switch_unavailable"
                elif self.hot_water_requested and not self.hot_water_relay_on:
                    self.hot_water_reason = "relay_not_confirmed_on"
                elif not self.hot_water_requested and self.hot_water_relay_on:
                    self.hot_water_reason = "relay_not_confirmed_off"
                elif self.hot_water and self.hot_water_occupancy_requested:
                    self.hot_water_reason = "manual_and_room_occupancy"
                elif self.hot_water:
                    self.hot_water_reason = "manual_demand"
                else:
                    self.hot_water_reason = self.hot_water_decision.reason
            else:
                self.hot_water_relay_on = None
                self.hot_water_reason = "no_hot_water_switch_configured"
            self._last_flow_protected = (
                self.preheating or holiday_return_active
                or self.morning_preheating or self.evening_preheating)
            try:
                await self.flow_temperature.evaluate(
                    now, protected=self._last_flow_protected)
            except Exception:
                self.flow_temperature.fault = "controller_error"
                self.flow_temperature.status = "controller_error"
                _LOGGER.exception("Experimental flow temperature control suspended")
            try:
                self._observe_flow_performance(now)
            except Exception:
                _LOGGER.exception("Cycle-flow diagnostics failed; heating control unaffected")
            try:
                await self.selected_burner_power.evaluate(now)
            except Exception:
                self.selected_burner_power.fault = "controller_error"
                self.selected_burner_power.status = "controller_error"
                _LOGGER.exception("Selected burner power control suspended")
            # EMS monitoring is read-only and never contributes to any heating or DHW
            # demand. Failures must never interrupt boiler control.
            try:
                for transition in self.ems.sample(self.hass.states.get, now):
                    signal = transition["signal"]
                    self._history_event(
                        "ems", f"EMS {signal.removeprefix('ems_')}: {transition['value']}",
                        details=transition,
                    )
            except Exception:
                _LOGGER.exception("EMS monitoring failed; heating control unaffected")
            try:
                readiness_changed = self._record_morning_readiness()
                if readiness_changed:
                    await self.save()
            except Exception:
                _LOGGER.exception("Morning readiness learning failed; heating control unaffected")
            self._record_changes()
            await self._save_history_if_due(now)
            try:
                await self.performance.flush_if_due(now)
            except Exception:
                _LOGGER.exception("Performance meter save failed; heating control unaffected")
            self.publish()
            if any(self.learning.get(name, {}).get("samples", 0) % 10 == 0 and self.learning.get(name, {}).get("samples", 0) > 0 for name in self.rooms):
                # Store is asynchronous; save at a low frequency to avoid excess writes.
                if now - getattr(self, "_last_learning_save", 0) > 3600:
                    self._last_learning_save = now
                    await self.save()

    async def _write_trv(self, room, target):
        trv = room.conf["trv"]
        room.quiet_night_last_reason = "not_applicable"
        state = self.hass.states.get(trv)
        if state is None or state.state in ("unknown","unavailable"):
            room.quiet_defer_key = None
            return
        reported = state.attributes.get("temperature")
        room.trv_step_c = command_step(state)
        commanded = quantize_target(
            target, state, opening_margin=bool(room.trv_compensation_applied))
        if commanded is None:
            room.quiet_defer_key = None
            room.trv_last_write_decision = "invalid_trv_setpoint_metadata"
            return
        room.trv_quantized_target = commanded
        if reported_matches(commanded, reported, room.trv_step_c):
            room.quiet_defer_key = None
            room.trv_last_write_decision = "device_step_already_reported"
            if abs(target - commanded) >= 0.2:
                room.trv_step_aligned_skips += 1
            return
        now = time.monotonic()
        # Bedroom-only quiet hours: preserve initial bedtime close, frost,
        # morning-preheat opening and safety closures. Reduce repeated CLOSED
        # retries and 0.5°C PID nudges before the configured rising time.
        if (room.conf.get("room_type") == "bedroom"
                and room.conf.get("quiet_night_trv_updates", True)
                and self.settings.get("enable_schedule", False)):
            from .config_flow import SCHEDULE_TIMES
            now_local = dt_util.now()
            minute = now_local.hour * 60 + now_local.minute
            weekend = (not self._is_workday()
                       or self._enabled(self.settings.get("holiday_at_home")))
            bedtime = self._minutes(
                "weekend_bed" if weekend else "weekday_bed",
                SCHEDULE_TIMES["weekend_bed" if weekend else "weekday_bed"],
            )
            if sleep_window(minute, bedtime, self._rising_minute()):
                try:
                    reported_number = float(reported) if reported is not None else None
                except (ValueError, TypeError):
                    reported_number = None
                deferred, reason = defer_quiet_write(
                    desired=commanded,
                    reported=reported_number,
                    last_command=room.last_write_target,
                    since_last_seconds=now-room.last_write if room.last_write is not None else None,
                    room_temperature=room.measured,
                    trv_temperature=room.trv_internal_temperature,
                )
                room.quiet_night_last_reason = reason
                if deferred:
                    room.trv_last_write_decision = "overnight_quiet_deferred"
                    room.quiet_night_deferred_writes += 1
                    key = (commanded, reason)
                    if room.quiet_defer_key != key:
                        room.quiet_night_deferred_episodes += 1
                        self.performance.quiet_episode(room.conf["name"])
                    room.quiet_defer_key = key
                    # Legacy evaluation count retained for continuity.
                    self.performance.deferred_trv(room.conf["name"])
                    return
        # Any non-deferred iteration ends the previous episode. The next
        # occurrence is counted separately only if the intent recurs.
        room.quiet_defer_key = None
        # Only suppress small PID nudges when an already-open valve is
        # adequately opening and the room is nearly at its comfort target.
        # Manual comfort, preheats, cold rooms, initial opening and closure
        # always retain normal immediate processing.
        protected = bool(
            room.manual_override_target is not None
            or any(x in room.target_reason for x in
                   ("preheat", "hold", "early_occupied", "holiday_return", "work_return"))
        )
        try:
            reported_c = float(reported) if reported is not None else None
        except (TypeError, ValueError, OverflowError):
            reported_c = None
        if (room.conf.get("trv_write_smoothing", True)
                and defer_small_adjustment(
                    desired=commanded, reported=reported_c,
                    last_command=room.last_write_target,
                    since_last_seconds=(now-room.last_write
                                        if room.last_write is not None else None),
                    step=room.trv_step_c,
                    measured=room.measured, target=room.effective_target,
                    trv_internal=room.trv_internal_temperature,
                    protected=protected)):
            room.trv_smoothing_deferrals += 1
            room.trv_last_write_decision = "small_pid_adjustment_deferred"
            return
        if room.last_write is not None and now-room.last_write < 60:
            room.trv_last_write_decision = "minimum_60s_write_spacing"
            return
        try:
            await self.hass.services.async_call("climate","set_temperature",{"entity_id":trv,"temperature":commanded},blocking=True)
            room.last_write=time.monotonic()
            room.last_write_target=commanded
            room.trv_last_write_decision = "command_sent"
            self.performance.wrote_trv(room.conf["name"])
        except Exception:
            _LOGGER.exception("Failed to write TRV %s",trv)

    async def _simple_relay(self, entity_id, desired):
        state=self.hass.states.get(entity_id)
        if state is None or state.state not in (STATE_ON,STATE_OFF):
            _LOGGER.warning("Relay %s unavailable; skipping operation",entity_id)
            return
        if (state.state==STATE_ON)==desired:
            return
        domain=entity_id.split(".")[0]
        await self.hass.services.async_call(domain,"turn_on" if desired else "turn_off",{ATTR_ENTITY_ID:entity_id},blocking=True)

    async def _set_relay(self, entity_id, desired, now):
        state=self.hass.states.get(entity_id)
        if state is None or state.state not in (STATE_ON,STATE_OFF):
            _LOGGER.warning("Heating relay %s unavailable",entity_id)
            return
        actual=state.state==STATE_ON
        if actual != self.boiler_on:
            self.boiler_on=actual
            self.last_transition=now
        if actual==desired:
            return
        minimum=self.settings.get(CONF_MIN_ON,DEFAULT_MIN_ON) if actual else self.settings.get(CONF_MIN_OFF,DEFAULT_MIN_OFF)
        if now-self.last_transition < minimum:
            return
        try:
            await self._simple_relay(entity_id,desired)
            self.boiler_on=desired
            self.last_transition=now
        except Exception:
            _LOGGER.exception("Heating relay write failed")
