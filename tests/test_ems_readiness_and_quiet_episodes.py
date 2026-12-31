"""v0.7.28: cold morning readiness, distinct overnight episodes, persistent flow."""
from datetime import datetime
from zoneinfo import ZoneInfo
import time

import pytest


def test_cold_morning_uses_weather_floor_plus_bounded_readiness_learning(controller_module):
    from radiator_orchestrator.linked_heating import preheat_allowance
    conf = dict(linked_preheat_minutes=45, linked_preheat_max_minutes=180,
                linked_extra_minutes_per_degree=3)
    record = dict(rate=4.0, samples=8, outside=4, morning_miss_minutes=15)
    lead, method = preheat_allowance(conf, 18.5, 20, 4, record, 15, morning=True)
    assert lead == 93  # fallback: 45+33=78, then 15m missed-target feedback
    assert method == "learned_cold_weather_floor_readiness_adjusted"
    normal, normal_method = preheat_allowance(conf, 18.5, 20, 4, record, 15)
    assert normal < lead
    assert normal_method == "learned"


@pytest.mark.asyncio
async def test_missed_morning_target_raises_only_authorised_room_lead(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 6, 30, tzinfo=ZoneInfo("Europe/London"))
    rooms[0].update(morning_preheat=True, morning_allow_boiler=True,
                    occupancy="input_boolean.bed_a")
    ha.states.set("input_boolean.bed_a", "on")
    ha.states.set("sensor.bed_a", "18")
    ctrl = make()
    await ctrl.async_evaluate()
    learned = ctrl.learning["bed_a"]
    assert learned["morning_readiness_error_c"] == 1.0
    assert learned["morning_miss_minutes"] == 7
    assert learned["morning_readiness_date"] == "2026-10-12"
    assert ctrl.store.data["learning"]["bed_a"]["morning_miss_minutes"] == 7
    # Multiple evaluations in the same rise window cannot inflate learning.
    ha.states.set("sensor.bed_a", "17")
    await ctrl.async_evaluate()
    assert ctrl.learning["bed_a"]["morning_miss_minutes"] == 7
    assert not ctrl.learning.get("bed_b")
    # On a later day, comfortably on-time warmth relaxes over-aggressive lead.
    clock[0] = datetime(2026, 10, 13, 6, 30, tzinfo=ZoneInfo("Europe/London"))
    ha.states.set("sensor.bed_a", "19.5")
    await ctrl.async_evaluate()
    assert ctrl.learning["bed_a"]["morning_miss_minutes"] == 4


@pytest.mark.asyncio
async def test_unoccupied_or_inhibited_morning_does_not_train_readiness(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 6, 30, tzinfo=ZoneInfo("Europe/London"))
    rooms[0].update(morning_preheat=True, morning_allow_boiler=True,
                    occupancy="input_boolean.bed_a")
    ha.states.set("input_boolean.bed_a", "off")
    ha.states.set("sensor.bed_a", "14")
    ctrl = make()
    await ctrl.async_evaluate()
    assert "bed_a" not in ctrl.learning
    ha.states.set("input_boolean.bed_a", "on")
    ha.states.set("binary_sensor.house", "off")
    await ctrl.async_evaluate()
    assert "bed_a" not in ctrl.learning


@pytest.mark.asyncio
async def test_linked_bathroom_learns_readiness_with_house_presence(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 6, 30, tzinfo=ZoneInfo("Europe/London"))
    ha.states.set("sensor.bath", "19.0")
    ctrl = make()
    await ctrl.async_evaluate()
    bath = ctrl.rooms["bath"]
    assert bath.target_reason == "linked_morning_hold"
    assert ctrl.learning["bath"]["morning_readiness_error_c"] == 3.0
    assert ctrl.learning["bath"]["morning_miss_minutes"] == 12
    assert ctrl.learning["bath"]["morning_readiness_date"] == "2026-10-12"


@pytest.mark.asyncio
async def test_quiet_night_counts_distinct_intended_commands_not_each_tick(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 5, 0, tzinfo=ZoneInfo("Europe/London"))
    ctrl = make()
    r = ctrl.rooms["bed_a"]
    ha.states.set("climate.bed_a", "heat", temperature=20)
    r.last_write = time.monotonic() - 90
    r.last_write_target = 5
    r.measured = 19
    r.trv_internal_temperature = 19
    await ctrl._write_trv(r, 5)
    await ctrl._write_trv(r, 5)
    await ctrl._write_trv(r, 5)
    assert r.quiet_night_deferred_writes == 3
    assert r.quiet_night_deferred_episodes == 1
    assert ctrl.performance.quiet_deferrals == 3
    assert ctrl.performance.quiet_episodes == 1
    # A successful retry ends that episode. Another ignored report can create
    # one new distinct episode, not a new episode for each evaluation tick.
    r.last_write = time.monotonic() - 1801
    await ctrl._write_trv(r, 5)
    assert ha.services.actions[-1][2]["temperature"] == 5
    ha.states.set("climate.bed_a", "heat", temperature=20)
    r.last_write = time.monotonic() - 90
    await ctrl._write_trv(r, 5)
    assert r.quiet_night_deferred_episodes == 2
    assert ctrl.performance.quiet_episodes == 2


@pytest.mark.asyncio
async def test_persistent_cycle_aware_flow_eligible_is_distinct_from_selected(controller_module):
    from radiator_orchestrator.performance import PerformanceMeters
    class Store:
        def __init__(self): self.data = {}
        async def async_load(self): return self.data
        async def async_save(self, value): self.data = dict(value)

    shared = Store()
    p = PerformanceMeters(None, "example")
    p.store = shared
    await p.initialize()
    p.observe_flow(100, eligible=True, selected=False)
    p.observe_flow(120, eligible=True, selected=True)
    p.observe_flow(160, eligible=True, selected=True)
    p.observe_flow(220, eligible=False, selected=False)
    assert p.flow_assist_activations == 1
    assert p.flow_assist_eligible_seconds == 120
    assert p.flow_assist_selected_seconds == 100
    p.observe_flow(10000, eligible=False, selected=False)  # do not fill outage
    p.observe_flow(10060, eligible=True, selected=True)
    assert p.flow_assist_activations == 2
    await p.flush()
    p2 = PerformanceMeters(None, "example")
    p2.store = shared
    await p2.initialize()
    assert p2.flow_assist_activations == 2
    assert p2.flow_assist_eligible_seconds == 120
    assert p2.flow_assist_selected_seconds == 100
    assert p2.last_flow_assist_activation is not None



@pytest.mark.asyncio
async def test_flow_metrics_failure_cannot_disable_boiler_flow_controller(house, monkeypatch):
    ha, settings, rooms, clock, make = house
    ctrl = make()

    def broken(_):
        raise RuntimeError("read-only Recorder meter failed")

    monkeypatch.setattr(ctrl, "_observe_flow_performance", broken)
    await ctrl.async_evaluate()
    assert ctrl.flow_temperature.fault is None
    await ctrl.async_renew_ems_requests(None)
    assert ctrl.flow_temperature.fault is None


@pytest.mark.asyncio
async def test_readiness_storage_failure_does_not_block_real_heat_call(house):
    ha, settings, rooms, clock, make = house
    clock[0] = datetime(2026, 10, 12, 6, 30, tzinfo=ZoneInfo("Europe/London"))
    rooms[0].update(morning_preheat=True, morning_allow_boiler=True,
                    occupancy="input_boolean.bed_a")
    ha.states.set("input_boolean.bed_a", "on")
    ha.states.set("sensor.bed_a", "17")
    ctrl = make()

    async def broken_save(_data):
        raise OSError("readiness diagnostics storage unavailable")

    ctrl.store.async_save = broken_save
    await ctrl.async_evaluate()
    assert ctrl.rooms["bed_a"].demand
    assert ctrl.boiler_requested
    assert ha.states.get("switch.boiler").state == "on"
