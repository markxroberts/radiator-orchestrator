"""Regression: device steps and 5-minute guarded TRV setpoint smoothing."""
from datetime import datetime
from zoneinfo import ZoneInfo
import time
import pytest

def test_quantization_uses_device_grid_and_compensation_ceiling(controller_module):
    from radiator_orchestrator.trv_commands import command_step, quantize_target
    from types import SimpleNamespace
    state = SimpleNamespace(attributes={"target_temp_step": 1, "min_temp": 0, "max_temp": 35})
    assert command_step(state) == 1
    assert quantize_target(29.5, state) == 30
    assert quantize_target(29.49, state) == 29
    assert quantize_target(26.1, state, opening_margin=True) == 27
    assert quantize_target(5, state) == 5
    assert quantize_target(32, state) == 30
    shifted = SimpleNamespace(attributes={"target_temp_step": 2, "min_temp": 5, "max_temp": 29})
    assert quantize_target(22, shifted) == 23
    assert quantize_target(21.1, shifted, opening_margin=True) == 23
    assert quantize_target(5, shifted) == 5
    invalid = SimpleNamespace(attributes={"target_temp_step": 10, "min_temp": 31, "max_temp": 35})
    assert quantize_target(25, invalid) is None

@pytest.mark.asyncio
async def test_whole_degree_readback_does_not_reissue_fractional_setpoint(house):
    ha, settings, rooms, clock, make = house
    ha.states.set("climate.bed_a", "heat", temperature=30,
                  target_temp_step=1, min_temp=0, max_temp=35,
                  current_temperature=23)
    ctrl = make()
    r = ctrl.rooms["bed_a"]
    await ctrl._write_trv(r, 29.5)
    assert r.trv_quantized_target == 30
    assert r.trv_step_c == 1
    assert not ha.services.actions
    assert r.trv_last_write_decision == "device_step_already_reported"
    assert r.trv_step_aligned_skips == 1

@pytest.mark.asyncio
async def test_whole_degree_setpoint_is_sent_once_and_then_deduplicated(house):
    ha, settings, rooms, clock, make = house
    ha.states.set("climate.bed_a", "heat", temperature=28,
                  target_temp_step=1, min_temp=0, max_temp=35)
    ctrl = make()
    r = ctrl.rooms["bed_a"]
    await ctrl._write_trv(r, 29.5)
    assert ha.services.actions[-1][2]["temperature"] == 30
    await ctrl._write_trv(r, 29.5)
    assert len(ha.services.actions) == 1

@pytest.mark.asyncio
async def test_small_change_delayed_only_if_room_near_target_and_trv_open(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 14, 0, tzinfo=ZoneInfo("Europe/London"))
    ha.states.set("climate.bed_a", "heat", temperature=24,
                  target_temp_step=1, min_temp=0, max_temp=35,
                  current_temperature=22)
    ctrl = make()
    r = ctrl.rooms["bed_a"]
    r.last_write = time.monotonic()-90
    r.last_write_target = 24
    r.measured = 20
    r.effective_target = 20.4
    r.trv_internal_temperature = 22
    r.target_reason = "room_occupied"
    await ctrl._write_trv(r, 24.8)
    assert not ha.services.actions
    assert r.trv_smoothing_deferrals == 1
    assert r.trv_last_write_decision == "small_pid_adjustment_deferred"
    r.last_write = time.monotonic() - 301
    await ctrl._write_trv(r, 24.8)
    assert ha.services.actions[-1][2]["temperature"] == 25

@pytest.mark.asyncio
async def test_cold_room_preheat_and_thermostat_closure_are_not_smoothed(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 14, 0, tzinfo=ZoneInfo("Europe/London"))
    ha.states.set("climate.bed_a", "heat", temperature=24,
                  target_temp_step=1, min_temp=0, max_temp=35,
                  current_temperature=22)
    ctrl = make()
    r = ctrl.rooms["bed_a"]
    r.last_write = time.monotonic()-90
    r.last_write_target = 24
    r.measured = 18
    r.effective_target = 20
    r.trv_internal_temperature = 22
    await ctrl._write_trv(r, 25)
    assert ha.services.actions[-1][2]["temperature"] == 25
    r.last_write = time.monotonic()-90
    await ctrl._write_trv(r, 5)
    assert ha.services.actions[-1][2]["temperature"] == 5

@pytest.mark.asyncio
async def test_unacknowledged_or_external_trv_change_not_deferred(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 14, 0, tzinfo=ZoneInfo("Europe/London"))
    ha.states.set("climate.bed_a", "heat", temperature=24,
                  target_temp_step=1, min_temp=0, max_temp=35,
                  current_temperature=22)
    ctrl = make()
    r = ctrl.rooms["bed_a"]
    r.last_write = time.monotonic()-90
    r.last_write_target = 27
    r.measured = 20
    r.effective_target = 20.2
    r.trv_internal_temperature = 22
    await ctrl._write_trv(r, 25)
    assert ha.services.actions[-1][2]["temperature"] == 25

@pytest.mark.asyncio
async def test_smoothing_opt_out_and_compensation_respects_margin(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 14, 0, tzinfo=ZoneInfo("Europe/London"))
    rooms[0]["trv_write_smoothing"] = False
    ha.states.set("climate.bed_a", "heat", temperature=24,
                  target_temp_step=1, min_temp=0, max_temp=35,
                  current_temperature=22)
    ctrl = make()
    r = ctrl.rooms["bed_a"]
    r.last_write = time.monotonic()-90
    r.last_write_target = 24
    r.measured = 20
    r.effective_target = 20.4
    r.trv_internal_temperature = 22
    await ctrl._write_trv(r, 25)
    assert ha.services.actions[-1][2]["temperature"] == 25
    r.last_write = time.monotonic()-90
    r.trv_compensation_applied = True
    # The lightweight HA test fixture recreates a climate state without its
    # static attributes after a service call. In real HA the step persists.
    ha.states.set("climate.bed_a", "heat", temperature=25,
                  target_temp_step=1, min_temp=0, max_temp=35,
                  current_temperature=22)
    await ctrl._write_trv(r, 26.1)
    assert ha.services.actions[-1][2]["temperature"] == 27
