"""Mild-weather control: conservative and strictly opt-in."""
import pytest


def living_house(house, *, enabled=True):
    ha, settings, rooms, clock, make = house
    clock[0] = clock[0].replace(hour=13, minute=0)
    conf = dict(rooms[0])
    conf.update(name="lounge", room_type="living", trv="climate.lounge",
                temperature="sensor.lounge", occupancy="binary_sensor.lounge",
                window="binary_sensor.lounge_window", target=21.0,
                primary=True)
    rooms.append(conf)
    ha.states.set("sensor.lounge", "20.9")
    ha.states.set("binary_sensor.lounge", "on")
    ha.states.set("binary_sensor.lounge_window", "off")
    ha.states.set("climate.lounge", "heat", temperature=5)
    settings.update(mild_weather_daytime_enabled=enabled,
                    mild_weather_start_c=10, mild_weather_stop_c=8,
                    mild_weather_reduction_c=0.5,
                    mild_weather_target_floor_c=20,
                    mild_weather_confirmation_minutes=15,
                    enable_schedule=True)
    ha.states.set("sensor.outside", "11")
    return ha, settings, rooms, clock, make()


async def activate(ha, ctrl):
    await ctrl.async_evaluate()
    assert ctrl.mild_weather.status == "confirming_mild_weather"
    ctrl.mild_weather.confirm_since -= 16*60
    await ctrl.async_evaluate()
    assert ctrl.mild_weather.active


@pytest.mark.asyncio
async def test_disabled_means_no_changes_even_when_outside_is_mild(house):
    ha, _, _, _, ctrl = living_house(house, enabled=False)
    await ctrl.async_evaluate()
    room = ctrl.rooms["lounge"]
    assert room.effective_target == 21
    assert not room.weather_adjusted
    assert ctrl.mild_weather.status == "disabled"


@pytest.mark.asyncio
async def test_bounded_reduction_when_living_room_is_already_near_target(house):
    ha, _, _, _, ctrl = living_house(house)
    await activate(ha, ctrl)
    r = ctrl.rooms["lounge"]
    assert r.weather_original_target_c == 21
    assert r.effective_target == 20.5
    assert r.weather_reduction_c == 0.5
    assert "lounge" in ctrl.mild_weather.adjusted_rooms
    assert all(not x.weather_adjusted for name,x in ctrl.rooms.items() if name!="lounge")


@pytest.mark.asyncio
async def test_room_gets_full_target_back_if_it_cools(house):
    ha, _, _, _, ctrl = living_house(house)
    await activate(ha, ctrl)
    ha.states.set("sensor.lounge", "20.45")
    await ctrl.async_evaluate()
    assert ctrl.rooms["lounge"].effective_target == 20.5  # warm hysteresis
    ha.states.set("sensor.lounge", "20.1")
    await ctrl.async_evaluate()
    assert ctrl.rooms["lounge"].effective_target == 21
    assert ctrl.rooms["lounge"].demand
    ha.states.set("sensor.lounge", "20.6")
    await ctrl.async_evaluate()
    assert ctrl.rooms["lounge"].effective_target == 21 # must warm to 20.7 to re-enter


@pytest.mark.asyncio
async def test_weather_threshold_hysteresis_and_sensor_loss(house):
    ha, _, _, _, ctrl = living_house(house)
    await activate(ha, ctrl)
    ha.states.set("sensor.outside", "9.0")
    await ctrl.async_evaluate()
    assert ctrl.mild_weather.active  # does not flap at 10
    ha.states.set("sensor.outside", "8.0")
    await ctrl.async_evaluate()
    assert not ctrl.mild_weather.active
    assert ctrl.rooms["lounge"].effective_target == 21
    ha.states.set("sensor.outside", "unavailable")
    await ctrl.async_evaluate()
    assert ctrl.mild_weather.status == "outside_temperature_unavailable"
    assert not ctrl.mild_weather.active


@pytest.mark.asyncio
async def test_bedrooms_bathrooms_and_explicit_overrides_not_reduced(house):
    ha, _, _, _, ctrl = living_house(house)
    await activate(ha, ctrl)
    ctrl.rooms["lounge"].manual_override_target = 22
    await ctrl.async_evaluate()
    assert ctrl.rooms["lounge"].effective_target == 22
    assert not ctrl.rooms["lounge"].weather_adjusted
    ctrl.rooms["lounge"].manual_override_target = None
    # Bedroom thermostat is entirely unaffected on a mild day.
    ha.states.set("sensor.bed_a", "20")
    ha.states.set("binary_sensor.bed_a", "on")
    await ctrl.async_evaluate()
    assert ctrl.rooms["bed_a"].weather_reduction_c == 0


@pytest.mark.asyncio
async def test_cold_living_room_still_requests_full_comfort(house):
    ha, _, _, _, ctrl = living_house(house)
    ha.states.set("sensor.lounge", "19")
    await activate(ha, ctrl)
    assert ctrl.rooms["lounge"].effective_target == 21
    assert ctrl.rooms["lounge"].demand


@pytest.mark.asyncio
async def test_window_open_room_off_and_manual_schedule_are_protected(house):
    ha, settings, _, _, ctrl = living_house(house)
    await activate(ha, ctrl)
    ha.states.set("binary_sensor.lounge_window", "on")
    await ctrl.async_evaluate()
    assert ctrl.rooms["lounge"].effective_target == 21
    ha.states.set("binary_sensor.lounge_window", "off")
    ctrl.rooms["lounge"].mode = "off"
    await ctrl.async_evaluate()
    assert ctrl.rooms["lounge"].effective_target == 21
    ctrl.rooms["lounge"].mode = "heat"
    settings["enable_schedule"] = False
    await ctrl.async_evaluate()
    assert not ctrl.rooms["lounge"].weather_adjusted


@pytest.mark.asyncio
async def test_evening_and_weekend_schedules_remain_untouched(house):
    ha, _, _, clock, ctrl = living_house(house)
    await activate(ha, ctrl)
    clock[0] = clock[0].replace(hour=18)
    await ctrl.async_evaluate()
    assert ctrl.rooms["lounge"].effective_target == 21
    clock[0] = clock[0].replace(hour=13)
    ha.states.set("binary_sensor.workday", "off")
    await ctrl.async_evaluate()
    # Weekend morning has its own normal 20C schedule, not weekday 21C.
    assert ctrl.rooms["lounge"].schedule_phase == "morning"
    assert ctrl.rooms["lounge"].effective_target == 20
    assert ctrl.rooms["lounge"].weather_reduction_c == 0


@pytest.mark.asyncio
async def test_no_weather_reduction_during_holiday_return(house):
    ha, settings, _, _, ctrl = living_house(house)
    await activate(ha, ctrl)
    settings["holiday_enable"] = "input_boolean.holiday"
    settings["holiday_return"] = "input_datetime.return"
    ha.states.set("input_boolean.holiday", "on")
    ha.states.set("input_datetime.return", "2026-10-12 13:30:00")
    await ctrl.async_evaluate()
    assert not ctrl.rooms["lounge"].weather_adjusted


@pytest.mark.asyncio
async def test_weather_target_floor_not_crossed(house):
    ha, settings, _, _, ctrl = living_house(house)
    settings["mild_weather_target_floor_c"] = 20.8
    await activate(ha, ctrl)
    assert ctrl.rooms["lounge"].effective_target == 20.8
    assert ctrl.rooms["lounge"].weather_reduction_c == 0.2


@pytest.mark.asyncio
async def test_away_still_takes_precedence(house):
    ha, _, _, _, ctrl = living_house(house)
    await activate(ha, ctrl)
    ctrl.away = True
    await ctrl.async_evaluate()
    assert not ctrl.rooms["lounge"].weather_adjusted
    assert ctrl.rooms["lounge"].effective_target == 8
