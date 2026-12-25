"""Christmas-morning bathroom regression, safe EMS/DHW gate, and metrics."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import time
import pytest


@pytest.mark.asyncio
async def test_early_bathroom_manual_22c_is_not_cleared_as_bedtime(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 12, 25, 6, 40, tzinfo=ZoneInfo("Europe/London"))
    ha.states.set("binary_sensor.workday", "off")  # Christmas bank holiday
    ha.states.set("binary_sensor.bath", "on")
    ha.states.set("sensor.bath", "19.92")
    ctrl = make()
    await ctrl.async_evaluate()
    assert ctrl.rooms["bath"].effective_target == 22  # linked/pre-rise baseline
    # First choose a higher deliberate override, unlike normal scheduled 20-22.
    await ctrl.set_target("bath", 23)
    r = ctrl.rooms["bath"]
    assert r.manual_override_target == 23
    assert r.target_reason == "temporary_thermostat_override"
    assert r.effective_target == 23
    assert r.effective_primary  # secondary bathroom may call on explicit request
    assert r.demand and ctrl.boiler_requested
    assert r.trv_target > 5
    # Motion drops out: does not discard the two-hour manual choice.
    ha.states.set("binary_sensor.bath", "off")
    await ctrl.async_evaluate()
    assert r.manual_override_target == 23
    assert r.effective_target == 23
    assert r.demand


@pytest.mark.asyncio
async def test_bathroom_manual_override_expires_without_pir_transition(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 12, 25, 6, 40, tzinfo=ZoneInfo("Europe/London"))
    ha.states.set("binary_sensor.workday", "off")
    ha.states.set("binary_sensor.bath", "on")
    ha.states.set("sensor.bath", "17")
    ctrl = make()
    await ctrl.set_target("bath", 23)
    room = ctrl.rooms["bath"]
    assert room.manual_override_until is not None
    room.manual_override_until = time.monotonic() - 1
    await ctrl.async_evaluate()
    assert room.manual_override_target is None
    assert room.manual_override_until is None


@pytest.mark.asyncio
async def test_boolean_intentional_occupancy_switch_still_ends_override(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 12, 0, tzinfo=ZoneInfo("Europe/London"))
    rooms[0]["occupancy"] = "input_boolean.bed_a"
    ha.states.set("input_boolean.bed_a", "on")
    ctrl = make()
    await ctrl.async_evaluate()
    await ctrl.set_target("bed_a", 22)
    assert ctrl.rooms["bed_a"].manual_override_target == 22
    ha.states.set("input_boolean.bed_a", "off")
    await ctrl.async_evaluate()
    assert ctrl.rooms["bed_a"].manual_override_target is None


@pytest.mark.asyncio
async def test_explicit_backup_temperature_requires_outage_and_freshness(house):
    ha, settings, rooms, clock, make = house
    rooms[2]["temperature_fallback"] = "sensor.bath_backup"
    clock[0] = datetime(2026, 10, 12, 9, 0, tzinfo=ZoneInfo("Europe/London"))
    ha.states.set("sensor.bath_backup", "19.3")
    ha.states.get("sensor.bath_backup").last_updated = clock[0].astimezone(timezone.utc)
    ctrl = make()
    await ctrl.async_evaluate()
    r = ctrl.rooms["bath"]
    assert r.temperature_source == "primary"
    ha.states.set("sensor.bath", "unavailable")
    await ctrl.async_evaluate()
    assert r.temperature_source == "unavailable"
    assert r.measured is None
    r.fallback_temperature_since -= 125
    await ctrl.async_evaluate()
    assert r.temperature_source == "fallback"
    assert r.measured == 19.3
    ha.states.set("sensor.bath", "18.6")
    await ctrl.async_evaluate()
    assert r.temperature_source == "primary"
    assert r.measured == 18.6


@pytest.mark.asyncio
async def test_outdated_backup_is_not_used_for_heat(house):
    ha, settings, rooms, clock, make = house
    rooms[2]["temperature_fallback"] = "sensor.bath_backup"
    ha.states.set("sensor.bath_backup", "12")
    ha.states.get("sensor.bath_backup").last_updated = datetime(2026, 9, 1, tzinfo=timezone.utc)
    ha.states.set("sensor.bath", "unavailable")
    ctrl = make()
    await ctrl.async_evaluate()
    ctrl.rooms["bath"].fallback_temperature_since -= 125
    await ctrl.async_evaluate()
    assert ctrl.rooms["bath"].measured is None
    assert ctrl.rooms["bath"].temperature_source == "unavailable"

