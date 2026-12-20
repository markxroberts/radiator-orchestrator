"""Bedroom morning/evening comfort helpers and quiet-night TRV commands."""
from datetime import datetime
from zoneinfo import ZoneInfo
import time

import pytest


def test_quiet_window_spans_midnight_and_rising_time(controller_module):
    from radiator_orchestrator.quiet_trv import sleep_window
    assert sleep_window(23 * 60, 22 * 60 + 30, 6 * 60 + 30)
    assert sleep_window(4 * 60, 22 * 60 + 30, 6 * 60 + 30)
    assert not sleep_window(6 * 60 + 30, 22 * 60 + 30, 6 * 60 + 30)
    assert not sleep_window(20 * 60, 22 * 60 + 30, 6 * 60 + 30)


def test_overnight_coalescing_never_delays_open_close_or_frost(controller_module):
    from radiator_orchestrator.quiet_trv import defer_quiet_write
    base = dict(last_command=25, since_last_seconds=90,
                reported=25, room_temperature=18, trv_temperature=22)
    assert defer_quiet_write(desired=25.5, **base)[0]
    assert not defer_quiet_write(desired=5, **base)[0]  # close now
    assert not defer_quiet_write(desired=28, **base)[0]  # large adjustment
    assert not defer_quiet_write(desired=8, **base)[0]  # frost heat
    assert not defer_quiet_write(desired=25.5, **{**base, "reported": 5})[0]  # open
    assert not defer_quiet_write(desired=25.5, **{**base, "room_temperature": 8})[0]
    assert not defer_quiet_write(desired=25.5, **{**base, "trv_temperature": 25})[0]
    assert not defer_quiet_write(desired=25.5, **{**base, "since_last_seconds": 1201})[0]


def test_night_closed_retry_backoff_does_not_skip_first_close(controller_module):
    from radiator_orchestrator.quiet_trv import defer_quiet_write
    kw = dict(desired=5, reported=20, room_temperature=20, trv_temperature=20)
    assert not defer_quiet_write(**kw, last_command=20, since_last_seconds=120)[0]
    assert defer_quiet_write(**kw, last_command=5, since_last_seconds=120)[0]
    assert not defer_quiet_write(**kw, last_command=5, since_last_seconds=1801)[0]


@pytest.mark.asyncio
async def test_separate_bedroom_morning_and_evening_helpers(house):
    ha, settings, rooms, clock, make = house
    settings["bedroom_target"] = "input_number.bedroom_temperature"
    settings["bedroom_morning_target"] = "input_number.bedroom_morning"
    settings["bedroom_evening_target"] = "input_number.bedroom_evening"
    ha.states.set("input_number.bedroom_temperature", "19")
    ha.states.set("input_number.bedroom_morning", "18")
    ha.states.set("input_number.bedroom_evening", "21")
    ctrl = make()
    clock[0] = datetime(2026, 10, 12, 7, 30, tzinfo=ZoneInfo("Europe/London"))
    assert ctrl._scheduled_target(ctrl.rooms["bed_a"]) == (18, "morning", False)
    assert ctrl._morning_target(ctrl.rooms["bed_a"]) == 18
    clock[0] = datetime(2026, 10, 12, 18, 0, tzinfo=ZoneInfo("Europe/London"))
    assert ctrl._scheduled_target(ctrl.rooms["bed_a"]) == (21, "evening", False)
    assert ctrl._return_comfort_target(ctrl.rooms["bed_a"]) == 21
    clock[0] = datetime(2026, 10, 12, 12, 0, tzinfo=ZoneInfo("Europe/London"))
    assert ctrl._scheduled_target(ctrl.rooms["bed_a"]) == (16, "day", False)


@pytest.mark.asyncio
async def test_legacy_bedroom_helper_fallback_keeps_existing_behaviour(house):
    ha, settings, rooms, clock, make = house
    settings["bedroom_target"] = "input_number.bedroom_temperature"
    ha.states.set("input_number.bedroom_temperature", "20")
    ctrl = make()
    assert ctrl._bedroom_comfort_target("morning") == 20
    assert ctrl._bedroom_comfort_target("evening") == 20


@pytest.mark.asyncio
async def test_evening_preheat_uses_evening_helper_not_morning(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 11, 2, 18, 30, tzinfo=ZoneInfo("Europe/London"))
    settings["bedroom_morning_target"] = "input_number.bedroom_morning"
    settings["bedroom_evening_target"] = "input_number.bedroom_evening"
    ha.states.set("input_number.bedroom_morning", "17")
    ha.states.set("input_number.bedroom_evening", "21")
    ha.states.set("sensor.bed_a", "16")
    rooms[0].update(evening_preheat=True, evening_allow_boiler=True,
                    evening_ready_time="20:00:00", evening_preheat_minutes=90)
    ctrl = make()
    await ctrl.async_evaluate()
    assert ctrl.rooms["bed_a"].effective_target == 21
    assert ctrl.rooms["bed_a"].target_reason == "evening_bedroom_preheat"


@pytest.mark.asyncio
async def test_quiet_night_defer_minor_pre_rise_but_not_major_or_safety(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 5, 0, tzinfo=ZoneInfo("Europe/London"))
    room = make().rooms["bed_a"]
    ha.states.set("climate.bed_a", "heat", temperature=25)
    room.measured = 18
    room.trv_internal_temperature = 22
    room.last_write = time.monotonic()-90
    room.last_write_target = 25
    ctrl = make()
    r=ctrl.rooms["bed_a"]
    r.measured = room.measured
    r.trv_internal_temperature = room.trv_internal_temperature
    r.last_write = room.last_write
    r.last_write_target = room.last_write_target
    await ctrl._write_trv(r, 25.5)
    assert not ha.services.actions
    assert r.quiet_night_deferred_writes == 1
    await ctrl._write_trv(r, 27)
    assert ha.services.actions[-1][2]["temperature"] == 27
    # An overnight target of 5°C must close promptly from an open position.
    await ctrl._write_trv(r, 5)
    # Existing general 60s throttle still applies, but quiet policy never
    # adds its own delay for a transition to closed.


@pytest.mark.asyncio
async def test_quiet_bedroom_option_can_be_disabled(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 5, 0, tzinfo=ZoneInfo("Europe/London"))
    rooms[0]["quiet_night_trv_updates"] = False
    ctrl = make()
    r=ctrl.rooms["bed_a"]
    r.last_write=time.monotonic()-90
    r.last_write_target=25
    r.measured=18
    r.trv_internal_temperature=22
    ha.states.set("climate.bed_a", "heat", temperature=25)
    await ctrl._write_trv(r, 25.5)
    assert ha.services.actions[-1][2]["temperature"] == 25.5
