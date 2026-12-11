"""Read-only TRV response monitor: delayed fault detection and safe data handling."""
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import sys
import types

import pytest


def load_monitor():
    path = Path(__file__).resolve().parents[1] / "custom_components" / "radiator_orchestrator" / "trv_response.py"
    name = "heatflow_trv_response_under_test"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class State:
    def __init__(self, state, updated=None, **attrs):
        self.state = state
        self.attributes = attrs
        self.last_updated = updated
        self.last_reported = None


BASE = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)


def observe(monitor, *, seconds=0, position=0, target=26.5, reported=26.5,
            internal=23.0, calling=True, sensor="sensor.study_position",
            trv="heat", updated=None):
    return monitor.observe(
        "Study", position_sensor=sensor, requested_heat=calling,
        participating=calling, requested_target=target, trv_internal=internal,
        trv_state=State(trv, temperature=reported),
        position_state=State(str(position), updated=BASE if updated is None else updated),
        now=10000 + seconds, now_utc=BASE + timedelta(seconds=seconds),
    )


def test_opt_in_and_idle_do_not_raise_faults():
    m = load_monitor().TRVResponseMonitor()
    assert observe(m, sensor=None).status == "disabled"
    assert observe(m, calling=False).status == "idle"
    assert not m.results["Study"].confirmed_fault


def test_closed_valve_requires_fifteen_minutes_then_recovers():
    m = load_monitor().TRVResponseMonitor()
    r = observe(m)
    assert r.status == "confirming_closed"
    assert not r.confirmed_fault
    assert observe(m, seconds=899).status == "confirming_closed"
    assert observe(m, seconds=900).status == "valve_unresponsive"
    assert m.results["Study"].confirmed_fault
    open_state = observe(m, seconds=910, position=75, updated=BASE + timedelta(seconds=910))
    assert open_state.status == "open"
    assert open_state.responsive and not open_state.confirmed_fault
    assert observe(m, seconds=920, position=0, updated=BASE + timedelta(seconds=920)).status == "confirming_closed"


def test_trv_local_thermostat_satisfaction_is_not_motor_fault():
    m = load_monitor().TRVResponseMonitor()
    result = observe(m, target=22.5, reported=22.5, internal=25)
    assert result.status == "trv_locally_satisfied"
    assert not result.confirmed_fault


def test_unavailable_and_bad_data_do_not_claim_motor_failure():
    m = load_monitor().TRVResponseMonitor()
    assert observe(m, trv="unavailable").status == "confirming_trv_unavailable"
    r = observe(m, seconds=901, trv="unavailable")
    assert r.status == "trv_unavailable" and r.confirmed_fault
    assert observe(m, seconds=902, position="unavailable").status == "position_unavailable"
    assert observe(m, seconds=903, position="not_a_number").status == "position_invalid"
    assert observe(m, seconds=904, position=0, updated=BASE - timedelta(hours=1)).status == "position_stale"
    assert observe(m, seconds=905, position=0, updated=BASE + timedelta(seconds=905)).status == "confirming_closed"


def test_setpoint_mismatch_is_distinct_from_actuator_issue():
    m = load_monitor().TRVResponseMonitor()
    assert observe(m, reported=20).status == "confirming_setpoint_mismatch"
    assert observe(m, seconds=901, reported=20).status == "setpoint_mismatch"
    assert observe(m, seconds=902, reported=26.5, position=80,
                   updated=BASE + timedelta(seconds=902)).status == "open"


def test_missing_timestamp_cannot_be_called_a_responsive_or_failed_valve():
    m = load_monitor().TRVResponseMonitor()
    r = m.observe(
        "Study", position_sensor="sensor.study_position", requested_heat=True,
        participating=True, requested_target=26, trv_internal=23,
        trv_state=State("heat", temperature=26),
        position_state=State("0"), now=10000, now_utc=BASE,
    )
    assert r.status == "position_freshness_unknown"
    assert not r.confirmed_fault
    assert not r.responsive


@pytest.mark.asyncio
async def test_monitor_is_observational_and_does_not_change_boiler_calls(house):
    ha, settings, rooms, current, make = house
    settings["enable_schedule"] = False
    rooms[0]["valve_position_sensor"] = "sensor.bed_a_position"
    ha.states.set("sensor.bed_a", "17")
    ha.states.set("binary_sensor.bed_a", "on")
    ha.states.set("climate.bed_a", "heat", temperature=25, current_temperature=20)
    ha.states.set("sensor.bed_a_position", "0")
    state = ha.states.get("sensor.bed_a_position")
    state.last_updated = datetime.now(timezone.utc)
    ctrl = make()
    await ctrl.async_evaluate()
    assert ctrl.boiler_requested
    assert ctrl.trv_response.results["bed_a"].status == "confirming_closed"
    # Pass the confirmation period using a pure monitor call. No relay action.
    ctrl.trv_response._candidate["bed_a"] = ("closed_despite_command", -100000)
    # The lightweight HA service stub replaces climate attributes on write.
    # Recreate the real TRV local-temperature report before the next tick.
    reported_target = ha.states.get("climate.bed_a").attributes["temperature"]
    ha.states.set("climate.bed_a", "heat", temperature=reported_target, current_temperature=20)
    await ctrl.async_evaluate()
    assert ctrl.trv_response.results["bed_a"].confirmed_fault
    assert ctrl.boiler_requested
    assert ha.states.get("switch.boiler").state == "on"
