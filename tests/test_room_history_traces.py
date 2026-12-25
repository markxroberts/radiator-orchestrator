"""HA Recorder-compatible room traces: actual, target, demand and primary."""
import importlib.util
from pathlib import Path
import sys
import types

import pytest


def load_sensor(monkeypatch):
    from importlib import import_module
    mod = import_module("radiator_orchestrator.cycle_monitor")
    def fake(name, **attrs):
        m = types.ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules,name,m)
    fake("homeassistant.components")
    fake("homeassistant.components.sensor",
         SensorEntity=type("FakeSensor",(),{}),
         SensorStateClass=types.SimpleNamespace(MEASUREMENT="measurement", TOTAL_INCREASING="total_increasing"),
         SensorDeviceClass=types.SimpleNamespace(TEMPERATURE="temperature"))
    fake("homeassistant.helpers.entity",
         EntityCategory=types.SimpleNamespace(DIAGNOSTIC="diagnostic"))
    fake("radiator_orchestrator.entity",
         HeatFlowEntity=type("FakeEntity",(),{}))
    fake("radiator_orchestrator.cycle_monitor",
         CYCLE_FIELDS=mod.CYCLE_FIELDS,cycle_source=mod.cycle_source,
         cycle_value=mod.cycle_value)
    path=Path(__file__).resolve().parents[1]/"custom_components"/"radiator_orchestrator"/"sensor.py"
    spec=importlib.util.spec_from_file_location("radiator_orchestrator.sensor",path)
    m=importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules,spec.name,m)
    spec.loader.exec_module(m)
    return m


@pytest.mark.asyncio
async def test_primary_room_history_snapshots_are_numeric_and_stateful(house,monkeypatch):
    ha, settings, rooms, clock, make=house
    settings["enable_schedule"]=False
    ha.states.set("sensor.bed_a","18")
    ha.states.set("binary_sensor.bed_a","on")
    ha.states.set("sensor.bed_b","23")
    ha.states.set("binary_sensor.bed_b","on")
    ctrl=make()
    await ctrl.async_evaluate()
    m=load_sensor(monkeypatch)
    trace={key:m.RoomHeatingTraceSensor(ctrl,"bed_a",key)
            for key in ("temperature","target","demand","primary_call")}
    assert trace["temperature"].native_value==18
    assert trace["target"].native_value==20
    assert trace["demand"].native_value==1
    assert trace["primary_call"].native_value==1
    assert all(t._attr_state_class=="measurement" for t in trace.values())
    assert trace["primary_call"].extra_state_attributes["raw_primary_call"] is True
    assert trace["primary_call"].extra_state_attributes["boiler_requested_after_low_demand_gate"] is True
    assert m.RoomHeatingTraceSensor(ctrl,"bed_b","primary_call").native_value==0
    # Current target/room readings remain available in attributes.
    ha.states.set("sensor.bed_a","21")
    await ctrl.async_evaluate()
    assert trace["temperature"].native_value==21
    assert trace["demand"].native_value==0
    assert trace["primary_call"].native_value==0


@pytest.mark.asyncio
async def test_unknown_room_temperature_is_not_recorded_as_zero(house,monkeypatch):
    ha,_,_,_,make=house
    ha.states.set("sensor.bed_a","unavailable")
    ctrl=make()
    await ctrl.async_evaluate()
    m=load_sensor(monkeypatch)
    assert m.RoomHeatingTraceSensor(ctrl,"bed_a","temperature").native_value is None
    assert m.RoomHeatingTraceSensor(ctrl,"bed_a","primary_call").native_value==0
    assert m.RoomHeatingTraceSensor(ctrl,"bed_a","target").native_value is not None
