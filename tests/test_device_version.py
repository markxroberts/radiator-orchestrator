"""Regression: HeatFlow device software version must not be hard-coded."""
import importlib.util
from pathlib import Path
import sys
import types


def test_device_registry_uses_installed_integration_version(monkeypatch):
    class FakeEntity:
        pass

    helper = types.ModuleType("homeassistant.helpers.entity")
    helper.Entity = FakeEntity
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.entity", helper)

    path = (Path(__file__).resolve().parents[1] / "custom_components"
            / "radiator_orchestrator" / "entity.py")
    spec = importlib.util.spec_from_file_location("heatflow_entity_under_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    entity = module.HeatFlowEntity()
    entity.ctrl = types.SimpleNamespace(
        entry=types.SimpleNamespace(entry_id="test123"),
        integration_version="0.7.24",
    )
    assert entity.device_info["sw_version"] == "0.7.24"
    assert entity.device_info["identifiers"] == {("radiator_orchestrator", "test123")}
    entity.ctrl.integration_version = "0.7.25"
    assert entity.device_info["sw_version"] == "0.7.25"
