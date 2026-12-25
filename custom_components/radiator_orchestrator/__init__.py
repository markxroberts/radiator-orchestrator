"""HeatFlow: radiator-led central heating with independent DHW."""
from __future__ import annotations
import logging
from datetime import timedelta
from homeassistant.const import Platform, EVENT_HOMEASSISTANT_STOP
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.loader import async_get_integration
from .const import DOMAIN, CONF_ROOMS, CONF_HEAT_SWITCH, CONF_HOT_WATER_SWITCH
from .controller import HeatingController
from .ems_monitor import EMS_ENABLED, EMS_FIELDS
from .ch_cycle_recorder import CHCycleRecorder, EXTRA_SOURCES

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.CLIMATE, Platform.SWITCH, Platform.NUMBER, Platform.BINARY_SENSOR, Platform.SENSOR]

async def async_setup_entry(hass, entry):
    settings = {**entry.data, **entry.options}
    controller = HeatingController(hass, entry, settings)
    # Device registry software version must follow the installed integration,
    # not a separate manually maintained literal in entity.py.
    integration = await async_get_integration(hass, DOMAIN)
    controller.integration_version = (
        str(integration.version) if integration.version is not None else None
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = controller
    await controller.async_initialize()
    async def restore_ems_on_stop(event):
        await controller.flow_temperature.close()
        await controller.selected_burner_power.close()
        await controller.async_flush_history()
    entry.async_on_unload(hass.bus.async_listen_once(
        EVENT_HOMEASSISTANT_STOP, restore_ems_on_stop))
    controller.ch_cycle_recorder = CHCycleRecorder(controller)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    watch = set()
    for room in settings.get(CONF_ROOMS, []):
        watch.update(v for v in (room.get("temperature"), room.get("temperature_fallback"), room.get("occupancy"), room.get("window")) if v)
    for key in ("weekday_morning", "weekday_work", "weekday_evening", "weekday_bed", "weekend_rise", "weekend_bed", "early_start_time", "early_occupancy_from", "early_start_enable", "morning_target", "evening_target", "bedroom_target", "bedroom_morning_target", "bedroom_evening_target", "day_bedroom_target", "bathroom_morning_target", "bathroom_evening_target", "bathroom_day_target"):
        if settings.get(key):
            watch.add(settings[key])
    for key in ("house_occupancy", "guest_override", "holiday_enable", "holiday_return", "holiday_at_home", "outdoor_temperature", "workday"):
        if settings.get(key):
            watch.add(settings[key])
    watch.update(settings.get("people") or [])
    if settings.get(EMS_ENABLED):
        watch.update(settings[key] for key in EMS_FIELDS if settings.get(key))
    if settings.get(CONF_HEAT_SWITCH):
        watch.add(settings[CONF_HEAT_SWITCH])
    if settings.get(CONF_HOT_WATER_SWITCH):
        watch.add(settings[CONF_HOT_WATER_SWITCH])
    # Align all cycle telemetry on the same HeatFlow evaluation/publication
    # path. The watcher only reads these entities; no Hive/EMS write is made.
    from .cycle_monitor import cycle_source_entities
    watch.update(cycle_source_entities(settings, controller.ems.sources))
    # Observe every burner transition rather than sampling only on the 60s tick.
    cycle_watch = cycle_source_entities(settings, controller.ems.sources)
    cycle_watch.update(EXTRA_SOURCES.values())
    if settings.get('outdoor_temperature'):
        cycle_watch.add(settings['outdoor_temperature'])
    cycle_unsub = async_track_state_change_event(
        hass, list(cycle_watch), controller.ch_cycle_recorder.async_handle_state_change
    )
    entry.async_on_unload(cycle_unsub)
    unsub = async_track_state_change_event(hass, list(watch), controller.async_event) if watch else lambda: None
    timer = async_track_time_interval(hass, controller.async_tick, timedelta(seconds=60))
    # HT3 flow command expires at ~60s; renew at <60s without running
    # full room control on every 20s tick.
    ems_timer = async_track_time_interval(
        hass, controller.async_renew_ems_requests, timedelta(seconds=20))
    entry.async_on_unload(unsub)
    entry.async_on_unload(timer)
    entry.async_on_unload(ems_timer)
    entry.async_on_unload(entry.add_update_listener(async_reload))
    await controller.async_evaluate()
    return True

async def async_reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)

async def async_unload_entry(hass, entry):
    if await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        controller = hass.data[DOMAIN].pop(entry.entry_id, None)
        if controller:
            await controller.flow_temperature.close()
            await controller.selected_burner_power.close()
            await controller.async_flush_history()
        return True
    return False
