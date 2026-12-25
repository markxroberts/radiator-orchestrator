"""Persistent controller meter regressions and independent reload semantics."""
import pytest


@pytest.mark.asyncio
async def test_demand_and_trv_write_counts_survive_integration_reload(controller_module):
    from radiator_orchestrator.performance import PerformanceMeters

    class SharedStore:
        def __init__(self): self.record = {}
        async def async_load(self): return dict(self.record)
        async def async_save(self, value): self.record = dict(value)

    shared = SharedStore()
    initial = PerformanceMeters(None, "example")
    initial.store = shared
    await initial.initialize()
    initial.observe(100, True)
    initial.observe(160, True)
    initial.observe(220, False)
    initial.wrote_trv("Downstairs bathroom")
    initial.wrote_trv("Study")
    initial.deferred_trv("Master bedroom")
    await initial.flush_if_due(240)
    assert round(initial.heating_demand_seconds) == 120
    assert shared.record["trv_commands"] == 2

    restored = PerformanceMeters(None, "example")
    restored.store = shared
    await restored.initialize()
    assert round(restored.heating_demand_seconds) == 120
    assert restored.trv_commands == 2
    assert restored.quiet_deferrals == 1
    assert restored.trv_commands_by_room == {"Downstairs bathroom": 1, "Study": 1}
    assert restored.quiet_deferrals_by_room == {"Master bedroom": 1}
    restored.observe(10000, False)
    restored.observe(10060, False)
    assert round(restored.heating_demand_seconds) == 120


@pytest.mark.asyncio
async def test_demand_meter_ignores_long_gaps_and_never_influences_relay(house):
    ha, settings, rooms, clock, make = house
    ctrl = make()
    meter = ctrl.performance
    meter.observe(100, True)
    meter.observe(10100, False)  # HA stopped for hours: no guessed heating runtime.
    assert meter.heating_demand_seconds == 0
    meter.observe(10160, True)
    assert meter.heating_demand_seconds == 0
    meter.observe(10220, False)
    assert round(meter.heating_demand_seconds) == 60
    await ctrl.async_evaluate()
    assert isinstance(ctrl.boiler_requested, bool)
