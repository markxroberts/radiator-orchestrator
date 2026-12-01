"""Conservative, optional outdoor-temperature-aware occupied daytime target.

No boiler/EMS writes or demand changes here. This helper only returns a
slightly lower living-room target when weather is persistently mild *and* the
individual room is already near its requested temperature.
"""
from __future__ import annotations

import math


def _finite(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError):
        return None


class MildWeatherController:
    def __init__(self):
        self.active = False
        self.status = "disabled"
        self.confirm_since = None
        self.last_outside_c = None
        self.adjusted_rooms = []
        self.adjustment_count = 0

    def observe(self, outside_c, settings, now):
        """Require sustained warmth to activate; fail open on missing sensors."""
        self.adjusted_rooms = []
        self.last_outside_c = _finite(outside_c)
        if not settings.get("mild_weather_daytime_enabled", False):
            self.active = False
            self.confirm_since = None
            self.status = "disabled"
            return False
        start = _finite(settings.get("mild_weather_start_c", 10))
        stop = _finite(settings.get("mild_weather_stop_c", 8))
        delta = _finite(settings.get("mild_weather_reduction_c", 0.5))
        min_target = _finite(settings.get("mild_weather_target_floor_c", 20))
        try:
            confirm = int(settings.get("mild_weather_confirmation_minutes", 15))
        except (TypeError, ValueError, OverflowError):
            confirm = -1
        if (None in (start, stop, delta, min_target)
                or not 4 <= stop <= 18 or not stop + 1 <= start <= 22
                or not 0.1 <= delta <= 1
                or not 18 <= min_target <= 22
                or not 5 <= confirm <= 60):
            self.active = False
            self.confirm_since = None
            self.status = "invalid_configuration"
            return False
        if self.last_outside_c is None:
            self.active = False
            self.confirm_since = None
            self.status = "outside_temperature_unavailable"
            return False
        if self.active:
            if self.last_outside_c <= stop:
                self.active = False
                self.confirm_since = None
                self.status = "below_mild_weather_hysteresis"
            else:
                self.status = "mild_weather_active"
            return self.active
        if self.last_outside_c < start:
            self.confirm_since = None
            self.status = "below_mild_weather_threshold"
            return False
        if self.confirm_since is None:
            self.confirm_since = now
        if now-self.confirm_since >= confirm * 60:
            self.active = True
            self.status = "mild_weather_active"
            return True
        self.status = "confirming_mild_weather"
        return False

    def target_for(self, room, original_target, *, protected=False):
        """Return (target, delta). Never reduce cold or protected rooms.

        Living rooms only, workday schedule's *day* phase only.
        A room can enter at <=0.3 C below normal target, remain adapted until
        <=0.75 C below it, and then regains its original target automatically.
        No adaptation during away/holiday/return, overrides, sensor loss, room
        OFF, bathroom or bedroom preheat, or occupancy unavailable.
        """
        room_type = room.conf.get("room_type", "living")
        if (not self.active or protected or room_type != "living"
                or room.schedule_phase != "day"
                or room.target_reason not in ("room_occupied", "occupancy_grace_period", "scheduled")
                or room.manual_override_target is not None
                or room.sensor_grace_reason
                or room.mode == "off"
                or room.blocked_reason):
            return original_target, 0.0
        measured = _finite(room.measured)
        original = _finite(original_target)
        if measured is None or original is None:
            return original_target, 0.0
        settings = self.settings  # cached only after successful observe()
        reduction = float(settings.get("mild_weather_reduction_c", 0.5))
        floor = float(settings.get("mild_weather_target_floor_c", 20))
        target = round(max(floor, original-reduction), 2)
        if target >= original:
            return original_target, 0.0
        was_adjusted = bool(getattr(room, "weather_adjusted", False))
        min_warmth = original - (0.75 if was_adjusted else 0.3)
        if measured < min_warmth:
            return original_target, 0.0
        self.adjusted_rooms.append(room.conf["name"])
        self.adjustment_count += not was_adjusted
        return target, round(original-target, 2)

    def apply_settings(self, settings):
        self.settings = settings
