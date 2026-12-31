"""Heating status indicators for dashboards."""
from .entity import HeatFlowEntity
import time
from homeassistant.components.sensor import SensorEntity, SensorStateClass, SensorDeviceClass
from .ems_monitor import EMS_NUMERIC, EMS_TEXT
from .cycle_monitor import CYCLE_FIELDS, cycle_source, cycle_value
from homeassistant.helpers.entity import EntityCategory
from homeassistant.util import dt as dt_util
from .const import DOMAIN

async def async_setup_entry(hass, entry, async_add_entities):
    ctrl = hass.data[DOMAIN][entry.entry_id]
    entities = [StatusSensor(ctrl, key, label) for key, label in (
        ("preheat_minutes", "Calculated Preheat Minutes"),
        ("preheat_source", "Preheat Calculation Method"),
        ("room_status", "Room Heating Summary"),
    )]
    entities.extend(RoomDemandNumericSensor(ctrl, key) for key in ("active", "primary", "weighted", "responsive", "reported", "ineffective"))
    entities.extend(RoomTRVResponseSensor(ctrl, name) for name in ctrl.rooms)
    entities.extend(HeatFlowPerformanceMeterSensor(ctrl, key) for key in (
        "demand_hours", "trv_commands", "quiet_deferrals",
        "quiet_episodes", "flow_assist_activations",
        "flow_assist_eligible_hours", "flow_assist_selected_hours"))
    entities.append(CHCycleLastDurationSensor(ctrl))
    entities.append(CHCyclePerformanceSensor(ctrl))
    entities.extend(CHCycleObservationSensor(ctrl, key) for key in (
        "peak_flow_c", "min_observed_burner_power_pct", "observed_flow_rise_c"
    ))
    entities.append(LowDemandStatusSensor(ctrl))
    entities.append(MildWeatherStatusSensor(ctrl))
    # Four numeric, long-term-statistics-friendly traces per radiator room.
    # Rather than relying on a reason's change-only attributes, Recorder can
    # now compare room temperature, target, PID call and primary contribution.
    entities.extend(RoomHeatingTraceSensor(ctrl, name, key)
                    for name in ctrl.rooms for key in (
                        "temperature", "target", "demand", "primary_call"))
    entities.append(FlowTemperatureStatusSensor(ctrl))
    entities.append(SelectedBurnerPowerStatusSensor(ctrl))
    entities.append(DiagnosticHistorySensor(ctrl))
    entities.append(WorkReturnPreheatStatusSensor(ctrl))
    entities.extend(CycleTelemetrySensor(ctrl, key) for key in CYCLE_FIELDS)
    entities.append(HotWaterControlReasonSensor(ctrl))
    entities.append(HolidayReturnReasonSensor(ctrl))
    entities.extend(RoomReasonSensor(ctrl, name) for name in ctrl.rooms)
    entities.append(EMSStatusSensor(ctrl))
    if ctrl.ems.enabled:
        entities.extend(EMSNumericSensor(ctrl, key) for key in EMS_NUMERIC if key in ctrl.ems.sources)
        entities.extend(EMSTextSensor(ctrl, key) for key in EMS_TEXT if key in ctrl.ems.sources)
    async_add_entities(entities)


class HeatFlowPerformanceMeterSensor(HeatFlowEntity, SensorEntity):
    """Persistent Recorder-friendly totals; never alter heating decisions."""
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, ctrl, key):
        self.ctrl, self.key = ctrl, key
        names = {
            "demand_hours": "Heating Demand Hours Total",
            "trv_commands": "TRV Setpoint Commands Total",
            "quiet_deferrals": "Quiet Night TRV Deferred Updates Total",
            "quiet_episodes": "Quiet Night TRV Deferred Episodes Total",
            "flow_assist_activations": "Cycle Aware CH Flow Activations Total",
            "flow_assist_eligible_hours": "Cycle Aware Flow Eligible Hours Total",
            "flow_assist_selected_hours": "Cycle Aware Reduced Setpoint Hours Total",
        }
        self._attr_name = names[key]
        self._attr_unique_id = f"{ctrl.entry.entry_id}_persistent_{key}"
        self._attr_icon = "mdi:chart-timeline-variant"
        if key in ("demand_hours", "flow_assist_eligible_hours",
                   "flow_assist_selected_hours"):
            self._attr_native_unit_of_measurement = "h"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        p = self.ctrl.performance
        if self.key == "demand_hours":
            return round(p.heating_demand_seconds / 3600, 4)
        if self.key == "trv_commands":
            return p.trv_commands
        if self.key == "quiet_deferrals":
            return p.quiet_deferrals
        if self.key == "quiet_episodes":
            return p.quiet_episodes
        if self.key == "flow_assist_activations":
            return p.flow_assist_activations
        if self.key == "flow_assist_eligible_hours":
            return round(p.flow_assist_eligible_seconds / 3600, 4)
        return round(p.flow_assist_selected_seconds / 3600, 4)

    @property
    def extra_state_attributes(self):
        p = self.ctrl.performance
        result = {
            "monitoring_mode": "read_only",
            "persistent_across_integration_reloads": True,
            "basis": "HeatFlow controller observations; recorder stores completed hourly/daily statistics",
            "sample_gap_limit_seconds": 300,
            "note": "Overnight deferred opportunities are not proven avoided physical valve movements",
        }
        if self.key == "trv_commands":
            result["per_room"] = dict(p.trv_commands_by_room)
        elif self.key == "quiet_deferrals":
            result["per_room"] = dict(p.quiet_deferrals_by_room)
            result["note"] = "Legacy per-evaluation deferral count; not independent valve movements"
        elif self.key == "quiet_episodes":
            result["per_room"] = dict(p.quiet_episodes_by_room)
            result["note"] = "New distinct deferred setpoint episodes, not confirmed motor movement"
        elif self.key.startswith("flow_assist"):
            result["last_activation_utc"] = p.last_flow_assist_activation
            result["note"] = (
                "Cycle-aware CH flow setpoint decisions, not verified fuel savings"
            )
        return result


class MildWeatherStatusSensor(HeatFlowEntity, SensorEntity):
    """Explain mild-weather target adjustment without modifying HA helpers."""
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:weather-sunny"

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "Mild Weather Daytime Adjustment"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_mild_weather_status"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return self.ctrl.mild_weather.status

    @property
    def extra_state_attributes(self):
        w = self.ctrl.mild_weather
        s = self.ctrl.settings
        return {
            "enabled": bool(s.get("mild_weather_daytime_enabled", False)),
            "active": w.active,
            "outdoor_temperature_c": w.last_outside_c,
            "adjusted_rooms": list(w.adjusted_rooms),
            "start_above_c": s.get("mild_weather_start_c", 10),
            "stop_below_c": s.get("mild_weather_stop_c", 8),
            "confirmation_minutes": s.get("mild_weather_confirmation_minutes", 15),
            "maximum_reduction_c": s.get("mild_weather_reduction_c", 0.5),
            "minimum_target_c": s.get("mild_weather_target_floor_c", 20),
            "activations_since_reload": w.adjustment_count,
            "policy": "Already-warm occupied daytime living rooms only; no bedroom or bathroom changes",
        }


class RoomHeatingTraceSensor(HeatFlowEntity, SensorEntity):
    """Numeric HA Recorder traces per room, including 0/1 heat demand.

    Source values are from the SAME HeatFlow evaluation as the controller
    boiler decision. StateClass.MEASUREMENT supports 5-min HA statistics and
    future cross-correlation with gas consumption and outdoor temperature.
    """
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, ctrl, room_name, key):
        self.ctrl = ctrl
        self.room_name = room_name
        self.key = key
        names = {
            "temperature": "Measured Heating Temperature",
            "target": "Effective Heating Target",
            "demand": "Heat Demand 0-1",
            "primary_call": "Primary Boiler Call 0-1",
        }
        self._attr_name = f"{room_name} {names[key]}"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_room_history_{room_name}_{key}"
        self._attr_icon = "mdi:thermometer" if key in ("temperature","target") else "mdi:radiator"
        if key in ("temperature", "target"):
            self._attr_native_unit_of_measurement = "°C"
            self._attr_device_class = SensorDeviceClass.TEMPERATURE

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        r = self.ctrl.rooms[self.room_name]
        if self.key == "temperature":
            return round(r.measured, 2) if r.measured is not None else None
        if self.key == "target":
            return round(r.effective_target, 2) if r.weather_original_target_c is not None else None
        if self.key == "demand":
            return int(bool(r.demand))
        return int(bool(r.demand and r.effective_primary))

    @property
    def extra_state_attributes(self):
        r = self.ctrl.rooms[self.room_name]
        return {
            "room_name": self.room_name,
            "primary": bool(r.effective_primary),
            "demand_reason": r.demand_reason,
            "target_reason": r.target_reason,
            "schedule_phase": r.schedule_phase,
            "block_reason": r.blocked_reason,
            "raw_room_demand": bool(r.demand),
            "raw_primary_call": bool(r.demand and r.effective_primary),
            "boiler_requested_after_low_demand_gate": bool(self.ctrl.boiler_requested),
            "boiler_relay_on": bool(self.ctrl.boiler_on),
            "normal_target_before_weather_c": r.weather_original_target_c,
            "mild_weather_reduction_c": r.weather_reduction_c,
            "sensor_dropout_grace": r.sensor_grace_reason,
        }


class RoomDemandNumericSensor(HeatFlowEntity, SensorEntity):
    """Read-only, recorder-friendly demand indicators.

    These are room requests, not physical TRV valve-position measurements.
    Weighted demand is a dimensionless proxy, not estimated thermal kW.
    """
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, ctrl, key):
        self.ctrl, self.key = ctrl, key
        self._attr_unique_id = f"{ctrl.entry.entry_id}_room_demand_{key}"
        self._attr_name = {
            "active": "Active Radiator Demand Count",
            "primary": "Primary Radiator Demand Count",
            "weighted": "Radiator Demand Proxy",
            "responsive": "Responsive Radiator Demand Count",
            "reported": "TRV Reported Target Demand Count",
            "ineffective": "Possible Ineffective Heating Room Count",
        }[key]
        self._attr_icon = "mdi:radiator"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        rooms = list(self.ctrl.rooms.values())
        if self.key == "active":
            return sum(bool(r.demand) for r in rooms)
        if self.key == "primary":
            return sum(bool(r.demand and r.effective_primary) for r in rooms)
        if self.key == "responsive":
            return sum(bool(result.responsive) for result in self.ctrl.trv_response.results.values())
        if self.key == "reported":
            return sum(bool(r.target_reported and r.requested_heat and r.participating)
                       for r in self.ctrl.trv_response.results.values())
        if self.key == "ineffective":
            return sum(r.heating_progress_status == "possible_ineffective_heating"
                       for r in self.ctrl.trv_response.results.values())
        # Temperature deficit proxy only: radiator capacities are not known.
        # Keep this observational and do not feed it into boiler control.
        return round(sum(
            max(0.0, float(r.effective_target) - float(r.measured))
            for r in rooms if r.demand and r.measured is not None
            and r.effective_target is not None
        ), 2)

    @property
    def extra_state_attributes(self):
        if self.key in ("reported", "ineffective"):
            return {
                "monitoring_mode": "read_only",
                "meaning": (
                    "TRV climate target matches requested setpoint; HA may optimistically report changes, not proof of opening"
                    if self.key == "reported" else
                    "Rooms with >60m cold demand, >=20m observed CH firing, and less than 0.2°C rise; possible insufficient emitter output, not proven actuator fault"
                ),
            }
        if self.key == "responsive":
            records = list(self.ctrl.trv_response.results.values())
            return {
                "monitoring_mode": "read_only",
                "meaning": "Calling radiators with a fresh, reported valve opening above 5%; not kW",
                "configured_calling": sum(r.requested_heat and r.position_sensor is not None for r in records),
                "confirmed_faults": sum(r.confirmed_fault for r in records),
                "unconfirmed_or_unavailable": sum(r.requested_heat and r.position_sensor is not None
                    and not r.responsive for r in records),
            }
        return {
            "monitoring_mode": "read_only",
            "meaning": "Room heating requests, not confirmed valve openings"
            if self.key != "weighted" else
            "Sum of positive target-minus-measured deficits in calling rooms; not kW",
        }


class RoomTRVResponseSensor(HeatFlowEntity, SensorEntity):
    """Per-room status only; no influence on heat calls or TRV writes."""
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:radiator"

    def __init__(self, ctrl, room_name):
        self.ctrl = ctrl
        self.room_name = room_name
        self._attr_name = f"{room_name} TRV Response"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_room_trv_response_{room_name}"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        result = self.ctrl.trv_response.results.get(self.room_name)
        return result.status if result is not None else "not_evaluated"

    @property
    def extra_state_attributes(self):
        result = self.ctrl.trv_response.results.get(self.room_name)
        return result.attributes() if result is not None else {
            "monitoring_mode": "read_only",
            "position_sensor": self.ctrl.rooms[self.room_name].conf.get("valve_position_sensor"),
            "confirmed_fault": False,
        }


class CHCycleLastDurationSensor(HeatFlowEntity, SensorEntity):
    """Last confirmed CH burner duration; uncertain cycles do not erase it."""
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "s"
    _attr_icon = "mdi:timer-outline"

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "Last CH Burner Cycle Duration"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_last_ch_cycle_duration"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.ch_cycle_recorder.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        last = self.ctrl.ch_cycle_recorder.last_confirmed_ch
        return last["duration_seconds"] if last else None

    @property
    def extra_state_attributes(self):
        monitor = self.ctrl.ch_cycle_recorder
        return {
            "last_cycle": monitor.last,
            "last_confirmed_ch_cycle": monitor.last_confirmed_ch,
            "recent_cycles": list(monitor.recent)[-3:],
            "completed_since_reload": monitor.completed,
            "confirmed_ch_since_reload": monitor.confirmed_ch_cycles,
            "uncertain_since_reload": monitor.uncertain_cycles,
            "dhw_or_mixed_since_reload": monitor.dhw_cycles,
            "classification_note": "CH/DHW charging and valve flags cross-checked against CH/DHW starts counters; conflicts remain uncertain",
            "monitoring_mode": "read_only",
        }


class CHCycleObservationSensor(HeatFlowEntity, SensorEntity):
    """Recorder-friendly CH combustion and flow observations, not kW."""
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, ctrl, key):
        self.ctrl, self.key = ctrl, key
        specs = {
            "peak_flow_c": ("Last CH Peak Flow Temperature", "°C", "mdi:thermometer-high"),
            "min_observed_burner_power_pct": (
                "Last CH Minimum Observed Burner Modulation", "%", "mdi:fire"),
            "observed_flow_rise_c": ("Last CH Flow Rise During Firing", "°C", "mdi:thermometer-lines"),
        }
        name, unit, icon = specs[key]
        self._attr_name = name
        self._attr_unique_id = f"{ctrl.entry.entry_id}_ch_cycle_{key}"
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        if key == "peak_flow_c":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.ch_cycle_recorder.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        ch = self.ctrl.ch_cycle_recorder.last_confirmed_ch
        return ch.get(self.key) if ch else None

    @property
    def extra_state_attributes(self):
        return {
            "monitoring_mode": "read_only",
            "note": (
                "Modulation percent is not a measured minimum burner output in kW"
                if self.key == "min_observed_burner_power_pct"
                else "Flow change is NOT flow-return temperature difference"
            ),
        }


class LowDemandStatusSensor(HeatFlowEntity, SensorEntity):
    """Explain the opt-in small-load heat-call gate."""
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:radiator-disabled"

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "Low Demand Boiler Call Status"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_low_demand_status"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return self.ctrl.low_demand.status

    @property
    def extra_state_attributes(self):
        monitor = self.ctrl.low_demand
        return {
            "enabled": bool(self.ctrl.settings.get("low_demand_cutoff_enabled", False)),
            "suppressed": monitor.suppressed,
            "raw_primary_demand": self.ctrl.low_demand_raw_request,
            "boiler_request_after_gate": self.ctrl.boiler_requested,
            "calling_rooms": monitor.calling_rooms,
            "max_positive_deficit_c": monitor.max_deficit_c,
            "total_positive_deficit_c": monitor.total_deficit_c,
            "confirmation_remaining_seconds": monitor.remaining_seconds,
            "configured_cutoff_c": self.ctrl.settings.get("low_demand_cutoff_c", 0.15),
            "configured_resume_c": self.ctrl.settings.get("low_demand_resume_c", 0.60),
            "configured_confirm_seconds": self.ctrl.settings.get("low_demand_confirm_seconds", 120),
            "configured_max_calling_rooms": self.ctrl.settings.get("low_demand_max_calling_rooms", 2),
            "configured_max_burner_wait_seconds": self.ctrl.settings.get("low_demand_max_burner_wait_seconds", 180),
            "burner_wait_remaining_seconds": monitor.burner_wait_remaining_seconds,
            "burner_deferral_events_since_reload": monitor.burner_deferral_events,
            "suppression_events_since_reload": monitor.suppression_events,
            "suppressed_minutes_since_reload": round(monitor.suppressed_seconds() / 60, 1),
            "avoided_starts_estimate": None,
            "avoided_starts_note": "Suppression is observable; counterfactual starts avoided are not.",
        }


class CHCyclePerformanceSensor(HeatFlowEntity, SensorEntity):
    """CH starts per real HeatFlow demand-hour, with supporting diagnostics.

    State is intentionally unavailable until ten observed demand minutes.
    Aggregation resets on an integration reload; users can record the state in
    Recorder for longer-run comparisons. It is NOT a 24-hour rolling average.
    """
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "starts/h"
    _attr_icon = "mdi:chart-timeline-variant"

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "CH Starts per HeatFlow Demand Hour"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_ch_starts_per_demand_hour"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))
        self.async_on_remove(
            self.ctrl.ch_cycle_recorder.subscribe(self.async_write_ha_state)
        )

    @property
    def native_value(self):
        return self.ctrl.ch_cycle_recorder.performance()[
            "observed_CH_starts_per_demand_hour"
        ]

    @property
    def extra_state_attributes(self):
        return {
            **self.ctrl.ch_cycle_recorder.performance(),
            "monitoring_mode": "read_only",
            "normalisation": "boiler CH start-counter increments / recorded hours HeatFlow requested heating",
            "sampling_limit": "Counts may lag; ignores intervals without valid HA controller sampling",
            "thermal_power_kW_available": False,
            "boiler_return_temperature_available": False,
        }


class CycleTelemetrySensor(HeatFlowEntity, SensorEntity):
    """Recorder-friendly 0/1 and temperature measurements, read-only.

    New entities are available immediately on platform registration and use
    the same controller publication cycle as existing HeatFlow entities.
    They never invoke a service and do not feed back into boiler arbitration.
    """
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, ctrl, key):
        self.ctrl, self.key = ctrl, key
        spec = CYCLE_FIELDS[key]
        self._attr_unique_id = f"{ctrl.entry.entry_id}_cycle_{key}"
        self._attr_name = f"Cycle {spec['name']}"
        self._attr_icon = spec["icon"]
        if key == "hive_setpoint":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = "°C"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return cycle_value(self.ctrl, self.key)

    @property
    def available(self):
        return self.native_value is not None

    @property
    def extra_state_attributes(self):
        spec = CYCLE_FIELDS[self.key]
        return {
            "source_entity": cycle_source(self.ctrl.settings, self.ctrl.ems.sources, self.key),
            "signal_meaning": spec["meaning"],
            "monitoring_mode": "read_only",
            "numeric_binary_meaning": "1=on, 0=off" if self.key != "hive_setpoint" else None,
        }


class StatusSensor(HeatFlowEntity, SensorEntity):
    _attr_should_poll = False
    def __init__(self, ctrl, key, label):
        self.ctrl, self.key = ctrl, key
        self._attr_name = label
        self._attr_unique_id = f"{ctrl.entry.entry_id}_{key}"
        self._attr_icon = {"preheat_minutes": "mdi:timer-outline", "preheat_source": "mdi:school-outline", "room_status": "mdi:radiator"}.get(key, "mdi:home-thermometer")

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        if self.key == "room_status":
            return f"{sum(r.demand for r in self.ctrl.rooms.values())} of {len(self.ctrl.rooms)} calling"
        return getattr(self.ctrl, self.key)

    @property
    def extra_state_attributes(self):
        if self.key != "room_status":
            return {}
        return {"rooms": {name: {
            "temperature": r.measured, "target": r.effective_target,
            "temperature_source": r.temperature_source,
            "temperature_fallback_entity": r.conf.get("temperature_fallback"),
            "temporary_override_remaining_minutes": (
                round(max(0, (r.manual_override_until - time.monotonic()) / 60), 1)
                if r.manual_override_until is not None and r.manual_override_target is not None else None),
            "calling": r.demand, "primary": r.conf.get("primary"),
            "blocked": r.blocked_reason, "phase": r.schedule_phase,
            "learned_warming_c_per_hour": self.ctrl.learning.get(name, {}).get("rate"),
            "learning_samples": self.ctrl.learning.get(name, {}).get("samples", 0),
            "demand_reason": r.demand_reason,
            "target_reason": r.target_reason,
            "effective_primary": r.effective_primary,
            "trv_internal_temperature_c": r.trv_internal_temperature,
            "trv_requested_setpoint_c": r.trv_target,
            "trv_quantized_setpoint_c": r.trv_quantized_target,
            "trv_device_step_c": r.trv_step_c,
            "trv_step_aligned_skips_since_reload": r.trv_step_aligned_skips,
            "trv_small_adjustment_deferrals_since_reload": r.trv_smoothing_deferrals,
            "trv_last_write_decision": r.trv_last_write_decision,
            "trv_compensation_status": r.trv_compensation_status,
            "quiet_night_trv_enabled": bool(r.conf.get("quiet_night_trv_updates", True)) if r.conf.get("room_type") == "bedroom" else False,
            "quiet_night_trv_deferred_writes_since_reload": r.quiet_night_deferred_writes,
            "quiet_night_trv_distinct_episodes_since_reload": r.quiet_night_deferred_episodes,
            "morning_readiness_error_c": self.ctrl.learning.get(name, {}).get("morning_readiness_error_c"),
            "morning_readiness_last_date": self.ctrl.learning.get(name, {}).get("morning_readiness_date"),
            "morning_extra_lead_minutes": self.ctrl.learning.get(name, {}).get("morning_miss_minutes", 0),
            "quiet_night_trv_last_reason": r.quiet_night_last_reason,
            "linked_rooms_occupied": list(r.linked_occupied),
            "linked_bedrooms_occupied": list(r.linked_occupied),
            "linked_rooms_heating": list(r.linked_heating),
            "linked_bedrooms_heating": list(r.linked_heating),
            "holiday_return_authorisation": r.holiday_return_authorisation,
            "work_return_authorisation": r.work_return_authorisation,
            "evening_preheat_status": r.evening_preheat_status,
            "evening_preheat_trigger": r.evening_preheat_trigger,
            "evening_preheat_lead_minutes": r.evening_preheat_minutes,
            "temporary_override_c": r.manual_override_target,
        } for name, r in self.ctrl.rooms.items()},
        "hot_water_only_rooms": [r["name"] for r in self.ctrl.hot_water_rooms]}


class RoomReasonSensor(HeatFlowEntity, SensorEntity):
    """Explain why a configured radiator room is or is not heating."""
    _attr_should_poll = False
    def __init__(self, ctrl, room_name):
        self.ctrl = ctrl
        self.room_name = room_name
        self._attr_name = f"{room_name} heating reason"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_reason_{room_name}"
        kind = ctrl.rooms[room_name].conf.get("room_type")
        self._attr_icon = {"bathroom": "mdi:shower", "bedroom": "mdi:bed-king-outline"}.get(kind, "mdi:radiator")

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        room = self.ctrl.rooms[self.room_name]
        if room.blocked_reason:
            return room.blocked_reason.replace("_", " ")
        if room.demand and not room.effective_primary and not self.ctrl.boiler_requested:
            return "waiting for primary boiler demand"
        if room.demand:
            return room.demand_reason.replace("_", " ")
        if room.measured is None:
            return "temperature unavailable"
        if room.measured < room.effective_target - 0.25:
            # This is not a satisfied target. Surface arbitration and state
            # mismatches rather than hiding them behind an optimistic label.
            return "below target / no heat demand (" + room.target_reason.replace("_", " ") + ")"
        if room.target_reason == "room_unoccupied_setback":
            return "unoccupied setback satisfied"
        if room.target_reason == "house_absent_setback":
            return "house absent / frost target satisfied"
        if room.effective_target < float(room.conf.get("target", room.effective_target)) - 0.25:
            return "scheduled setback satisfied (" + room.target_reason.replace("_", " ") + ")"
        return "target satisfied (" + room.target_reason.replace("_", " ") + ")"

    @property
    def extra_state_attributes(self):
        room = self.ctrl.rooms[self.room_name]
        occupancy_entity = room.conf.get("occupancy")
        occupancy = self.ctrl.hass.states.get(occupancy_entity) if occupancy_entity else None
        local_now = dt_util.now()
        return {
            "room_occupancy_sensor_state": occupancy.state if occupancy else None,
            "early_occupancy_window_active": self.ctrl._early_occupancy_window(
                local_now.hour * 60 + local_now.minute),
            "measured_c": room.measured,
            "temperature_source": room.temperature_source,
            "temperature_fallback_entity": room.conf.get("temperature_fallback"),
            "effective_target_c": room.effective_target,
            "configured_manual_target_c": room.conf.get("target"),
            "temporary_override_active": room.manual_override_target is not None,
            "temporary_override_target_c": room.manual_override_target,
            "temporary_override_remaining_minutes": (
                round(max(0, (room.manual_override_until - time.monotonic()) / 60), 1)
                if room.manual_override_until is not None and room.manual_override_target is not None else None),
            "holiday_return_guest_bedroom": room.conf["name"] in self.ctrl.settings.get("holiday_guest_bedrooms", []),
            "holiday_return_authorisation": room.holiday_return_authorisation,
            "work_return_preheating": getattr(self.ctrl, "work_preheating", False),
            "work_return_preheat_status": getattr(self.ctrl, "work_return_status", "not_evaluated"),
            "work_return_authorisation": room.work_return_authorisation,
            "house_occupancy_raw": self.ctrl.raw_house_present,
            "house_occupancy_effective": self.ctrl.house_present,
            "house_absence_grace_active": (
                not self.ctrl.raw_house_present and self.ctrl.house_present
            ),
            "error_to_effective_target_c": (
                round(room.effective_target - room.measured, 2) if room.measured is not None else None
            ),
            "sensor_dropout_grace_reason": room.sensor_grace_reason,
            "sensor_dropout_grace_remaining_seconds": room.sensor_grace_remaining_seconds,
            "sensor_dropout_grace_active": bool(room.sensor_grace_reason),
            "scheduled_phase": room.schedule_phase,
            "morning_readiness_error_c": self.ctrl.learning.get(self.room_name, {}).get("morning_readiness_error_c"),
            "morning_readiness_last_date": self.ctrl.learning.get(self.room_name, {}).get("morning_readiness_date"),
            "morning_readiness_status": self.ctrl.learning.get(self.room_name, {}).get("morning_readiness_status"),
            "morning_extra_lead_minutes": self.ctrl.learning.get(self.room_name, {}).get("morning_miss_minutes", 0),
            "quiet_night_trv_distinct_episodes_since_reload": room.quiet_night_deferred_episodes,
            "early_occupancy_heating_enabled": bool(room.conf.get(
                "early_occupancy_heating", room.conf.get("room_type", "living") in ("living", "bathroom"))),
            "target_reason": room.target_reason,
            "demand_reason": room.demand_reason,
            "demand": room.demand,
            "primary_configured": room.conf.get("primary", True),
            "can_start_boiler_now": room.effective_primary,
            "boiler_requested": self.ctrl.boiler_requested,
            "boiler_relay_on": self.ctrl.boiler_on,
            "requested_trv_setpoint_c": room.trv_target,
            "trv_quantized_setpoint_c": room.trv_quantized_target,
            "trv_device_step_c": room.trv_step_c,
            "trv_step_aligned_skips_since_reload": room.trv_step_aligned_skips,
            "trv_small_adjustment_deferrals_since_reload": room.trv_smoothing_deferrals,
            "trv_last_write_decision": room.trv_last_write_decision,
            "trv_pid_base_setpoint_c": room.trv_base_target,
            "trv_internal_temperature_c": room.trv_internal_temperature,
            "trv_compensation_enabled": bool(room.conf.get("trv_internal_temp_compensation", False)),
            "trv_opening_margin_c": room.conf.get("trv_open_margin_c", 1.5),
            "trv_compensation_status": room.trv_compensation_status,
            "trv_compensation_applied": room.trv_compensation_applied,
            "pid_output": room.output,
            "linked_rooms": list(room.conf.get("linked_rooms", [])),
            "linked_bedrooms": list(room.conf.get("linked_rooms", [])),
            "linked_rooms_occupied": list(room.linked_occupied),
            "linked_bedrooms_occupied": list(room.linked_occupied),
            "linked_rooms_calling_heat": list(room.linked_heating),
            "linked_bedrooms_calling_heat": list(room.linked_heating),
            "morning_preheat_enabled": bool(room.conf.get("morning_preheat", False)),
            "morning_preheat_status": room.morning_preheat_status,
            "morning_preheat_trigger": room.morning_preheat_trigger,
            "morning_preheat_lead_minutes": room.morning_preheat_minutes,
            "morning_preheat_calculation": room.morning_preheat_method,
            "evening_preheat_enabled": bool(room.conf.get("evening_preheat", False)),
            "evening_ready_time": room.evening_ready_time,
            "evening_preheat_status": room.evening_preheat_status,
            "evening_preheat_trigger": room.evening_preheat_trigger,
            "evening_preheat_lead_minutes": room.evening_preheat_minutes,
            "evening_preheat_calculation": room.evening_preheat_method,
            "evening_can_start_boiler": bool(room.conf.get("evening_allow_boiler", True)),
            "evening_guest_occupancy_required": (
                room.conf.get("name") in self.ctrl.settings.get("holiday_guest_bedrooms", [])
                and bool(room.conf.get("evening_guest_requires_occupancy", True))
            ),
            "linked_morning_preheat_minutes": room.linked_preheat_minutes,
            "linked_preheat_calculation": room.linked_preheat_method,
        }



class WorkReturnPreheatStatusSensor(HeatFlowEntity, SensorEntity):
    """Diagnostic reason for scheduled return preheat, including when absent."""
    _attr_should_poll = False
    _attr_icon = "mdi:home-clock-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "Work Return Preheat Status"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_work_return_preheat_status"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return self.ctrl.work_return_status

    @property
    def extra_state_attributes(self):
        from .config_flow import SCHEDULE_TIMES
        return {
            "preheating_active": self.ctrl.work_preheating,
            "raw_house_present": self.ctrl.raw_house_present,
            "effective_house_present": self.ctrl.house_present,
            "away_mode": self.ctrl.away,
            "summer_off": self.ctrl.summer,
            "holiday_active": self.ctrl.holiday_active,
            "preheat_lead_minutes": self.ctrl.preheat_minutes,
            "preheat_calculation": self.ctrl.preheat_source,
            "weekday_evening_time": self.ctrl._helper(
                "weekday_evening", SCHEDULE_TIMES["weekday_evening"]
            ),
            "workday_entity": self.ctrl.settings.get("workday"),
        }


class DiagnosticHistorySensor(HeatFlowEntity, SensorEntity):
    """Recent diagnostic events; state is a small count, not JSON history."""
    _attr_should_poll = False
    _attr_icon = "mdi:history"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "Diagnostic History"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_diagnostic_history"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return len(self.ctrl.history)

    @property
    def extra_state_attributes(self):
        # Limit Recorder attribute size; full 300 events live in persistent HA storage.
        return {"recent_events": list(self.ctrl.history)[-10:],
                "max_retained": 300,
                "oldest_event": self.ctrl.history[0]["time"] if self.ctrl.history else None}


class HotWaterControlReasonSensor(HeatFlowEntity, SensorEntity):
    """Explain automatic and manual DHW demand, without guessing relay state."""
    _attr_should_poll = False
    _attr_icon = "mdi:water-boiler"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "Hot Water Control Reason"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_hot_water_reason"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return self.ctrl.hot_water_reason.replace("_", " ")

    @property
    def extra_state_attributes(self):
        decision = self.ctrl.hot_water_decision
        return {
            "house_occupancy_hot_water_enabled": bool(self.ctrl.settings.get("occupancy_hot_water", False)),
            "configured_hot_water_switch": self.ctrl.settings.get("hot_water_switch"),
            "manual_demand": self.ctrl.hot_water,
            "occupancy_demand": self.ctrl.hot_water_occupancy_requested,
            "combined_demand": self.ctrl.hot_water_requested,
            "relay_on": self.ctrl.hot_water_relay_on,
            "occupancy_reason": decision.reason if decision else None,
            "rooms_configured": list(decision.configured_rooms) if decision else [],
            "rooms_occupied": list(decision.active_rooms) if decision else [],
            "rooms_qualified": list(decision.qualified_rooms) if decision else [],
            "rooms_requesting_hot_water": list(decision.requesting_rooms) if decision else [],
            "rooms_timed_out": list(decision.timed_out_rooms) if decision else [],
            "rooms_with_unavailable_sensors": list(decision.unavailable_rooms) if decision else [],
            "seconds_until_occupancy_qualified": decision.wait_seconds if decision else None,
            "minimum_occupancy_seconds": int(self.ctrl.settings.get("hot_water_min_occupancy_seconds", 60)),
            "maximum_occupancy_run_minutes": int(self.ctrl.settings.get("hot_water_max_run_minutes", 0)),
        }


class HolidayReturnReasonSensor(HeatFlowEntity, SensorEntity):
    """Expose precise holiday return readiness and missing prerequisites."""
    _attr_should_poll = False
    _attr_icon = "mdi:home-clock-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "Holiday Return Heating Reason"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_holiday_return_reason"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return self.ctrl.holiday_return_status.replace("_", " ")

    @property
    def extra_state_attributes(self):
        return {
            "return_at": self.ctrl.holiday_return_at,
            "holiday_enabled": self.ctrl._enabled(self.ctrl.settings.get("holiday_enable")),
            "manual_away": self.ctrl.away,
            "summer_off": self.ctrl.summer,
            "holiday_preheating": self.ctrl.holiday_return_preheating,
            "holiday_holding_for_arrival": self.ctrl.holiday_return_holding,
            "estimated_preheat_minutes": self.ctrl.preheat_minutes,
            "estimate_method": self.ctrl.preheat_source,
            "return_hold_minutes": int(self.ctrl.settings.get("holiday_return_hold_minutes", 120)),
            "guest_bedrooms_requiring_occupancy": list(self.ctrl.settings.get("holiday_guest_bedrooms", [])),
            "rooms_not_preheating_for_guest_occupancy": [
                n for n, r in self.ctrl.rooms.items()
                if (self.ctrl.holiday_return_preheating or self.ctrl.holiday_return_holding)
                and (r.holiday_return_authorisation.startswith("guest_")
                     or r.holiday_return_authorisation == "linked_guest_bedrooms_unoccupied")
                and r.holiday_return_authorisation not in ("guest_occupied",)
            ],
            "rooms_requesting_heat": [
                n for n, r in self.ctrl.rooms.items() if r.demand
            ],
            "primary_rooms_requesting_heat": [
                n for n, r in self.ctrl.rooms.items() if r.demand and r.effective_primary
            ],
        }

class EMSStatusSensor(HeatFlowEntity, SensorEntity):
    """EMS availability, source mappings and observed values (diagnostic only)."""
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:heating-coil"

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_name = "EMS Monitoring Status"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_ems_monitor_status"

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return self.ctrl.ems.status

    @property
    def extra_state_attributes(self):
        monitor = self.ctrl.ems
        return {
            "mode": "read_only",
            "configured_sources": dict(monitor.sources),
            "current_values": dict(monitor.values),
            "raw_source_states": dict(monitor.raw_values),
            "burner_starts_observed": monitor.burner_starts,
            "burner_runtime_observed_seconds": monitor.runtime_seconds(time.monotonic()),
            "last_burner_duration_seconds": monitor.last_burner_duration_seconds,
            "notes": "DHW valve selection is not proof of active DHW charging",
        }


class EMSNumericSensor(HeatFlowEntity, SensorEntity):
    """Optional mirror of a selected EMS-ESP sensor; no polling or writes."""
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ctrl, key):
        self.ctrl, self.key = ctrl, key
        label, unit, icon, _, _ = EMS_NUMERIC[key]
        self._attr_name = f"EMS {label}"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_{key}"
        self._attr_native_unit_of_measurement = unit
        self._attr_icon = icon
        if unit == "°C":
            self._attr_device_class = SensorDeviceClass.TEMPERATURE

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return self.ctrl.ems.values.get(self.key)

    @property
    def available(self):
        return self.native_value is not None

    @property
    def extra_state_attributes(self):
        return {"source_entity": self.ctrl.ems.sources.get(self.key),
                "ems_monitoring_mode": "read_only"}

class EMSTextSensor(HeatFlowEntity, SensorEntity):
    """Mirror categorical select/sensor states without assuming boiler control."""
    _attr_should_poll = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ctrl, key):
        self.ctrl, self.key = ctrl, key
        label, icon = EMS_TEXT[key]
        self._attr_name = f"EMS {label}"
        self._attr_unique_id = f"{ctrl.entry.entry_id}_{key}"
        self._attr_icon = icon

    async def async_added_to_hass(self):
        self.async_on_remove(self.ctrl.subscribe(self.async_write_ha_state))

    @property
    def native_value(self):
        return self.ctrl.ems.values.get(self.key)

    @property
    def available(self):
        return self.native_value is not None

    @property
    def extra_state_attributes(self):
        return {"source_entity": self.ctrl.ems.sources.get(self.key),
                "ems_monitoring_mode": "read_only",
                "note": "Reported state only; not a controllable setting"}


class SelectedBurnerPowerStatusSensor(HeatFlowEntity, SensorEntity):
    """Read-only status of the optional five-minute HT3 command lease."""
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_unique_id = f"{ctrl.entry.entry_id}_selected_burner_power_status"
        self._attr_name = "Selected Burner Maximum Power Control"

    @property
    def native_value(self):
        return self.ctrl.selected_burner_power.status

    @property
    def extra_state_attributes(self):
        m = self.ctrl.selected_burner_power
        return {
            "enabled": bool(self.ctrl.settings.get("selected_burner_power_enabled", False)),
            "selected_entity": self.ctrl.settings.get("selected_burner_power_entity"),
            "configured_limit_pct": self.ctrl.settings.get("selected_burner_power_limit_pct", 90),
            "baseline_pct": m.baseline,
            "actual_pct": m.actual,
            "target_pct": m.target,
            "owned_setting": bool(m.record),
            "renewal_interval_seconds": m.renew_interval,
            "renewal_count_since_reload": m.renewal_count,
            "expected_reversions_since_reload": m.expected_reversions,
            "fault": m.fault,
        }


class FlowTemperatureStatusSensor(HeatFlowEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, ctrl):
        self.ctrl = ctrl
        self._attr_unique_id = f"{ctrl.entry.entry_id}_flow_temperature_status"
        self._attr_name = "Experimental CH Flow Temperature"

    @property
    def native_value(self):
        return self.ctrl.flow_temperature.status

    @property
    def extra_state_attributes(self):
        m = self.ctrl.flow_temperature
        return {"requested_setpoint_c": m.requested, "actual_setpoint_c": m.actual,
                "observed_flow_c": m.flow, "captured_baseline_c": m.baseline,
                "owned_setting": bool(m.record), "fault": m.fault,
                "renewal_count_since_reload": m.refresh_count,
                "expected_reversions_since_reload": m.expected_reversions,
                "renewal_interval_seconds": m.refresh_interval,
                "last_write_monotonic": m.last_write,
                "baseline_reasons": list(m.baseline_reasons),
                "cycle_aware_enabled": bool(self.ctrl.settings.get("cycle_aware_flow_enabled", True)),
                "cycle_assist_active": m.cycle_assist_active,
                "cycle_assist_status": m.cycle_assist_status,
                "cycle_evidence": dict(m.cycle_assist_evidence),
                "uncertain_recovery_elapsed_seconds": (
                    round(time.monotonic() - m.uncertain_baseline_since, 1)
                    if m.uncertain_baseline_since is not None else None
                ),
                "uncertain_recovery_required_seconds": m.uncertain_recovery_seconds,
                "uncertain_recovery_observations": m.uncertain_recovery_observations,
                "cycle_assist_persistent_activation_total": self.ctrl.performance.flow_assist_activations,
                "cycle_assist_selected_flow_hours_total": round(
                    self.ctrl.performance.flow_assist_selected_seconds / 3600, 4),
                "dhw_gate_reason": m.dhw_gate_reason,
                "selected_entity": self.ctrl.settings.get("flow_temperature_entity")}
