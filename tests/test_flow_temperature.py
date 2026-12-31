"""No hardware: bounded ownership, recovery and comfort protection tests."""
import importlib
from types import SimpleNamespace
import pytest


@pytest.fixture
def rig(house):
    ha, settings, _, _, make = house
    settings.update(flow_temperature_enabled=True, flow_temperature_entity='number.boiler_selflowtemp')
    ctrl = make()
    ctrl.boiler_requested = True
    ctrl.hot_water_requested = False
    def room(primary=True):
        return SimpleNamespace(demand=True, effective_primary=primary, measured=20.,
            effective_target=20.5, sensor_grace_reason=None, manual_override_target=None,
            target_reason='normal')
    ctrl.rooms = {'a': room(), 'secondary': room(False)}
    for name in ('dhw_active', 'dhw_charging', 'dhw_3wayvalve'):
        ha.states.set('binary_sensor.boiler_'+name, 'off')
    ha.states.set('sensor.boiler_curflowtemp', 60)
    def selected(value, **extra):
        attrs = dict(min=30, max=90, step=1, unit_of_measurement='°C')
        attrs.update(extra)
        ha.states.set('number.boiler_selflowtemp', value, **attrs)
    selected(75)
    async def call(domain, action, data, blocking=True):
        assert domain == 'number' and action == 'set_value'
        ha.services.actions.append(data['value'])
        selected(data['value'])
    ha.services.async_call = call
    return ha, settings, ctrl, ctrl.flow_temperature, room, selected


async def reduce(m):
    await m.evaluate(0)
    await m.evaluate(180)


@pytest.mark.asyncio
async def test_disabled_or_unconfigured_never_writes(rig):
    ha, settings, _, m, _, _ = rig
    settings['flow_temperature_enabled'] = False
    await reduce(m)
    settings['flow_temperature_enabled'] = True
    settings.pop('flow_temperature_entity')
    await reduce(m)
    assert ha.services.actions == []


@pytest.mark.asyncio
async def test_bands_primary_only_and_hysteresis(rig):
    ha, _, ctrl, m, room, _ = rig
    await m.evaluate(0)
    await m.evaluate(179)
    assert not ha.services.actions
    await m.evaluate(180)
    assert ha.services.actions == [65]
    ctrl.rooms.update(b=room(), c=room())
    await m.evaluate(181)
    assert ha.services.actions == [65, 70]
    del ctrl.rooms['c']
    await m.evaluate(182)
    await m.evaluate(780)
    assert ha.services.actions == [65, 70]
    await m.evaluate(781)
    assert ha.services.actions[-1] == 65
    ctrl.rooms.update(c=room(), d=room(), e=room())
    await m.evaluate(782)
    assert ha.services.actions[-1] == 75
    assert not m.record


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['holiday_return_preheat', 'holiday_return_hold', 'morning_room_preheat',
    'evening_bedroom_preheat', 'work_return_preheat', 'linked_morning_hold'])
async def test_comfort_falls_back_immediately(rig, reason):
    ha, _, ctrl, m, _, _ = rig
    await reduce(m)
    ctrl.rooms['a'].target_reason = reason
    await m.evaluate(181)
    assert ha.services.actions == [65, 75]


@pytest.mark.asyncio
@pytest.mark.parametrize('condition', ['sensor_loss', 'large_deficit', 'no_demand', 'manual', 'flow_loss', 'grace'])
async def test_fallback(rig, condition):
    ha, _, ctrl, m, _, _ = rig
    await reduce(m)
    if condition == 'sensor_loss': ctrl.rooms['a'].measured = None
    if condition == 'large_deficit': ctrl.rooms['a'].measured = 18
    if condition == 'no_demand': ctrl.boiler_requested = False
    if condition == 'manual': ctrl.rooms['a'].manual_override_target = 22
    if condition == 'flow_loss': ha.states.set('sensor.boiler_curflowtemp', 'unavailable')
    if condition == 'grace': ctrl.rooms['a'].sensor_grace_reason = 'lost'
    await m.evaluate(181)
    assert ha.services.actions == [65, 75]


@pytest.mark.asyncio
@pytest.mark.parametrize('value,attrs', [('unavailable', {}), (75, {'unit_of_measurement':'°F'}),
    (75, {'min':70}), (75, {'step':4}), (75, {'max':70}), ('nan', {})])
async def test_invalid_number_or_target_bounds(rig, value, attrs):
    ha, _, _, m, _, selected = rig
    selected(value, **attrs)
    await reduce(m)
    assert not ha.services.actions


@pytest.mark.asyncio
async def test_dhw_pauses_and_defers_disable_restoration(rig):
    ha, settings, _, m, _, _ = rig
    await reduce(m)
    ha.states.set('binary_sensor.boiler_dhw_charging', 'on')
    settings['flow_temperature_enabled'] = False
    await m.evaluate(181)
    assert ha.services.actions == [65]
    ha.states.set('binary_sensor.boiler_dhw_charging', 'off')
    await m.evaluate(182)
    assert ha.services.actions == [65, 75]


@pytest.mark.asyncio
async def test_unknown_dhw_never_reduces(rig):
    ha, _, _, m, _, _ = rig
    ha.states.set('binary_sensor.boiler_dhw_charging', 'unavailable')
    await reduce(m)
    assert not ha.services.actions


@pytest.mark.asyncio
async def test_external_change_relinquishes_without_overwrite(rig):
    ha, _, _, m, _, selected = rig
    await reduce(m)
    selected(72)
    await m.evaluate(181)
    assert m.status == 'waiting_for_boiler_setpoint_to_stabilise'
    await m.evaluate(360)
    assert m.fault is None
    await m.evaluate(362)
    await m.close()
    assert ha.services.actions == [65]
    assert m.fault == 'external_change_relinquished'


@pytest.mark.asyncio
async def test_capture_non75_baseline_and_unload(rig):
    ha, _, _, m, _, selected = rig
    selected(72)
    await reduce(m)
    await m.close()
    await m.evaluate(900)
    assert ha.services.actions == [65, 72]


@pytest.mark.asyncio
async def test_restart_restores_journal_before_recapturing(rig):
    ha, _, ctrl, m, _, _ = rig
    await reduce(m)
    new = type(m)(ctrl)
    new.store = m.store
    await new.initialize()
    await new.evaluate(0)
    assert ha.services.actions == [65, 75]
    await new.evaluate(1)
    assert new.baseline == 75


@pytest.mark.asyncio
async def test_overtemperature_stops_experiment(rig):
    ha, _, _, m, _, _ = rig
    await reduce(m)
    ha.states.set('sensor.boiler_curflowtemp', 86)
    await m.evaluate(181)
    await m.evaluate(999)
    assert ha.services.actions == [65, 75]
    assert m.fault == 'overtemperature_experiment_stopped'


@pytest.mark.asyncio
async def test_write_failure_latches_no_runaway(rig):
    ha, _, _, m, _, _ = rig
    async def fail(*args, **kwargs):
        ha.services.actions.append('failed')
        raise RuntimeError('offline')
    ha.services.async_call = fail
    await reduce(m)
    for n in range(10): await m.evaluate(1000+n*600)
    assert ha.services.actions == ['failed']
    assert m.fault == 'write_or_readback_failed'


@pytest.mark.asyncio
async def test_readback_failure_bounded(rig, monkeypatch):
    ha, _, _, m, _, _ = rig
    module = importlib.import_module('radiator_orchestrator.flow_temperature')
    async def sleep(_): pass
    monkeypatch.setattr(module.asyncio, 'sleep', sleep)
    async def ignore(*args, **kwargs): ha.services.actions.append('ignored')
    ha.services.async_call = ignore
    await reduce(m)
    await m.evaluate(1000)
    assert ha.services.actions == ['ignored']
    assert m.fault == 'write_or_readback_failed'


@pytest.mark.asyncio
async def test_failed_restore_persisted_no_retry_after_restart(rig):
    ha, _, ctrl, m, _, _ = rig
    await reduce(m)
    async def fail(*args, **kwargs):
        ha.services.actions.append('failed')
        raise RuntimeError()
    ha.services.async_call = fail
    await m.close()
    new = type(m)(ctrl)
    new.store = m.store
    await new.initialize()
    await new.evaluate(0)
    await new.evaluate(1000)
    assert ha.services.actions == [65, 'failed']
    assert new.fault == 'restore_failed_manual_action_required'


@pytest.mark.asyncio
async def test_late_write_after_timeout_remains_owned(rig):
    ha, _, _, m, _, selected = rig
    async def fail(*args, **kwargs): raise TimeoutError()
    original = ha.services.async_call
    ha.services.async_call = fail
    await reduce(m)
    assert m.record is not None
    selected(65)  # delayed EMS acknowledgement arrives after failure
    ha.services.async_call = original
    await m.evaluate(999)
    assert ha.services.actions == [75]
    assert m.record is None
    assert m.fault == 'write_or_readback_failed'


@pytest.mark.asyncio
async def test_reassert_flow_request_before_60_second_expiry(rig):
    ha, _, _, m, _, _ = rig
    await reduce(m)
    assert ha.services.actions == [65]
    await m.evaluate(219)
    assert ha.services.actions == [65]
    await m.evaluate(220)
    assert ha.services.actions == [65, 65]
    assert m.refresh_count == 1
    assert m.fault is None


@pytest.mark.asyncio
async def test_expected_60_second_baseline_reversion_is_not_external_change(rig):
    ha, _, _, m, _, selected = rig
    await reduce(m)
    selected(75)  # boiler's timed return, not user intervention
    await m.evaluate(240)
    assert ha.services.actions == [65, 65]
    assert m.expected_reversions == 1
    assert m.fault is None
    assert m.status == 'modulating_renewed'


@pytest.mark.asyncio
async def test_dhw_transient_setpoint_does_not_latch_external_error(rig):
    ha, _, _, m, _, selected = rig
    await reduce(m)
    ha.states.set('binary_sensor.boiler_dhw_charging', 'on')
    selected(85)
    await m.evaluate(220)
    assert m.fault is None
    assert ha.services.actions == [65]
    ha.states.set('binary_sensor.boiler_dhw_charging', 'off')
    await m.evaluate(241)
    assert m.status == 'waiting_for_boiler_setpoint_to_stabilise'
    selected(75)
    await m.evaluate(260)
    assert m.fault is None
    assert ha.services.actions[-1] == 65


@pytest.mark.asyncio
async def test_dhw_startup_does_not_capture_85_as_baseline(rig):
    ha, _, _, m, _, selected = rig
    selected(85)
    ha.states.set('binary_sensor.boiler_dhw_charging', 'on')
    await m.evaluate(0)
    assert m.baseline is None
    assert m.status == 'paused_DHW_before_baseline_capture'
    selected(75)
    ha.states.set('binary_sensor.boiler_dhw_charging', 'off')
    await m.evaluate(1)
    assert m.baseline == 75


@pytest.mark.asyncio
async def test_expired_reduction_already_at_baseline_clears_journal(rig):
    ha, _, ctrl, m, _, selected = rig
    await reduce(m)
    selected(75)
    ctrl.boiler_requested = False
    await m.evaluate(240)
    assert m.record is None
    assert ha.services.actions == [65]


@pytest.mark.asyncio
async def test_hot_water_occupancy_request_not_equivalent_to_active_dhw(rig):
    ha, settings, ctrl, m, _, _ = rig
    # Hot-water relay is requested from occupancy, but boiler telemetry
    # verifies actual CH and all DHW signals are OFF.
    ctrl.hot_water_requested = True
    ha.states.set("binary_sensor.boiler_heatingactive", "on")
    await reduce(m)
    assert ha.services.actions == [65]
    assert m.dhw_gate_reason == "safe_no_dhw_activity"
    await m.evaluate(220)
    assert ha.services.actions == [65, 65]  # transient command renewed
    assert m.refresh_count == 1


@pytest.mark.asyncio
async def test_hot_water_request_requires_confirmed_ch_and_dhw_off(rig):
    ha, settings, ctrl, m, _, _ = rig
    ctrl.hot_water_requested = True
    ha.states.set("binary_sensor.boiler_heatingactive", "off")
    await reduce(m)
    assert not ha.services.actions
    assert m.dhw_gate_reason == "hw_requested_without_confirmed_ch"
    ha.states.set("binary_sensor.boiler_heatingactive", "on")
    ha.states.set("binary_sensor.boiler_dhw_3wayvalve", "on")
    await m.evaluate(400)
    assert not ha.services.actions
    assert m.dhw_gate_reason == "dhw_active_or_valve_selected"
    ha.states.set("binary_sensor.boiler_dhw_3wayvalve", "unknown")
    await m.evaluate(600)
    assert not ha.services.actions
    assert m.dhw_gate_reason == "dhw_signal_unavailable"


@pytest.mark.asyncio
async def test_noncalling_missing_room_does_not_block_flow_reduction(rig):
    ha, settings, ctrl, m, room, _ = rig
    ctrl.rooms["noncaller"] = room(primary=False)
    ctrl.rooms["noncaller"].demand = False
    ctrl.rooms["noncaller"].measured = None
    await reduce(m)
    assert ha.services.actions == [65]
    assert m.baseline_reasons == []



def make_recent_ch_cycles(*, num=4, duration=65, peak=76,
                          classification="CH", minutes_ago=2):
    from datetime import datetime, timezone, timedelta
    now = datetime.now(timezone.utc)
    return [
        {
            "classification": classification,
            "duration_seconds": duration,
            "ended_at": (now-timedelta(minutes=minutes_ago+i)).isoformat(),
            "firing_samples": 4,
            "peak_flow_c": peak,
            "start": {"heatflow_demand": True, "primary_radiators": 2},
        }
        for i in range(num)
    ]


@pytest.mark.asyncio
async def test_confirmed_short_ch_cycles_allow_bounded_flow_when_deficit_modest(rig):
    ha, settings, ctrl, m, _, _ = rig
    from types import SimpleNamespace
    ctrl.rooms["a"].effective_target = 21.3  # old >=1.0C rule held 75C
    ctrl.ch_cycle_recorder = SimpleNamespace(recent=make_recent_ch_cycles())
    await reduce(m)
    assert ha.services.actions == [65]
    assert m.cycle_assist_active
    assert m.cycle_assist_status == "confirmed_short_ch_adjustment"
    assert m.cycle_assist_evidence["recent_short_ch"] == 4
    assert m.baseline_reasons == []
    await m.evaluate(220)
    assert ha.services.actions == [65, 65]  # renews transient HT3 command


@pytest.mark.asyncio
async def test_cycle_flow_restores_baseline_immediately_on_significant_deficit(rig):
    ha, settings, ctrl, m, _, _ = rig
    from types import SimpleNamespace
    ctrl.rooms["a"].effective_target = 21.3
    ctrl.ch_cycle_recorder = SimpleNamespace(recent=make_recent_ch_cycles())
    await reduce(m)
    ctrl.rooms["a"].effective_target = 21.6  # >=1.5C: full flow required
    await m.evaluate(181)
    assert ha.services.actions == [65, 75]
    assert not m.cycle_assist_active
    assert "large_temperature_deficit" in m.baseline_reasons


@pytest.mark.asyncio
@pytest.mark.parametrize("variation", ["no_cycles", "mixed", "dhw", "unknown",
                                      "stale", "not_hot", "too_few", "opt_out",
                                      "preheat", "manual", "many_rooms"])
async def test_cycle_flow_never_reduces_without_verified_safe_evidence(rig, variation):
    ha, settings, ctrl, m, room, _ = rig
    from types import SimpleNamespace
    ctrl.rooms["a"].effective_target = 21.3
    cycles = make_recent_ch_cycles()
    if variation == "no_cycles":
        cycles = []
    if variation == "mixed":
        cycles = make_recent_ch_cycles(classification="mixed_CH_DHW")
    if variation == "dhw":
        cycles = make_recent_ch_cycles(classification="DHW")
    if variation == "unknown":
        cycles = make_recent_ch_cycles(classification="uncertain_CH_DHW")
    if variation == "stale":
        cycles = make_recent_ch_cycles(minutes_ago=90)
    if variation == "not_hot":
        cycles = make_recent_ch_cycles(peak=65)
    if variation == "too_few":
        cycles = make_recent_ch_cycles(num=2)
    if variation == "opt_out":
        settings["cycle_aware_flow_enabled"] = False
    if variation == "preheat":
        ctrl.rooms["a"].target_reason = "morning_room_preheat"
    if variation == "manual":
        ctrl.rooms["a"].manual_override_target = 21.3
    if variation == "many_rooms":
        for n in range(5):
            ctrl.rooms[f"new_{n}"] = room()
    ctrl.ch_cycle_recorder = SimpleNamespace(recent=cycles)
    await reduce(m)
    assert ha.services.actions == []
    assert not m.cycle_assist_active
    assert m.requested == 75


@pytest.mark.asyncio
async def test_short_cycles_do_not_override_dhw_safety_or_unknown_telemetry(rig):
    ha, settings, ctrl, m, _, _ = rig
    from types import SimpleNamespace
    ctrl.rooms["a"].effective_target = 21.3
    ctrl.ch_cycle_recorder = SimpleNamespace(recent=make_recent_ch_cycles())
    ha.states.set("binary_sensor.boiler_dhw_charging", "on")
    await reduce(m)
    assert not ha.services.actions
    ha.states.set("binary_sensor.boiler_dhw_charging", "unavailable")
    await m.evaluate(181)
    assert not ha.services.actions


@pytest.mark.asyncio
async def test_hot_recent_short_cycles_do_not_bypass_3_minute_confirmation(rig):
    ha, settings, ctrl, m, _, _ = rig
    from types import SimpleNamespace
    ctrl.rooms["a"].effective_target = 21.3
    ctrl.ch_cycle_recorder = SimpleNamespace(recent=make_recent_ch_cycles())
    await m.evaluate(0)
    await m.evaluate(179)
    assert not ha.services.actions
    await m.evaluate(180)
    assert ha.services.actions == [65]


@pytest.mark.asyncio
async def test_uncertain_timeout_baseline_requires_five_minutes_stability(rig):
    ha, settings, ctrl, m, _, selected = rig
    await reduce(m)
    assert ha.services.actions == [65]
    m.record["write_uncertain"] = True
    await m.store.async_save(m.record)
    selected(75)  # HT3 has returned to captured baseline after timeout
    after_restart = type(m)(ctrl)
    after_restart.store = m.store
    await after_restart.initialize()
    assert after_restart.recovering
    for when in (0, 120, 299):
        await after_restart.evaluate(when)
        assert after_restart.status == "uncertain_write_baseline_observation"
        assert after_restart.record is not None
        assert ha.services.actions == [65]  # no new command during quarantine
    await after_restart.evaluate(301)
    assert not after_restart.recovering
    assert after_restart.record is None
    assert after_restart.status == "restart_recovery_complete"
    await after_restart.evaluate(302)
    assert after_restart.baseline == 75
    assert after_restart.fault is None


@pytest.mark.asyncio
async def test_uncertain_baseline_observation_restarts_on_late_ack_or_dhw(rig):
    ha, _, ctrl, m, _, selected = rig
    await reduce(m)
    m.record["write_uncertain"] = True
    await m.store.async_save(m.record)
    selected(75)
    new = type(m)(ctrl)
    new.store = m.store
    await new.initialize()
    await new.evaluate(0)
    ha.states.set("binary_sensor.boiler_dhw_charging", "on")
    await new.evaluate(310)
    assert new.status == "restore_pending_unavailable_or_DHW"
    assert new.record
    ha.states.set("binary_sensor.boiler_dhw_charging", "off")
    await new.evaluate(311)
    assert new.status == "uncertain_write_baseline_observation"
    await new.evaluate(612)
    assert not new.record
    assert ha.services.actions == [65]


@pytest.mark.asyncio
async def test_late_reduced_ack_restored_once_not_disowned_during_uncertainty(rig):
    ha, _, ctrl, m, _, selected = rig
    await reduce(m)
    m.record["write_uncertain"] = True
    await m.store.async_save(m.record)
    selected(75)
    new = type(m)(ctrl)
    new.store = m.store
    await new.initialize()
    await new.evaluate(0)
    selected(65)  # late transient write arrives during baseline quarantine
    await new.evaluate(180)
    assert ha.services.actions == [65, 75]
    assert new.record is None
    assert not new.recovering
    await new.evaluate(181)
    assert ha.services.actions == [65, 75]
