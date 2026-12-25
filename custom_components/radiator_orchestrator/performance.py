"""Persistent, read-only HeatFlow performance meters for Recorder statistics.

Boiler starts, gas and CH runtime remain sourced from existing boiler meters;
these add the previously missing *demand hours* and TRV command totals.
No heating decisions depend on these measurements.
"""
from __future__ import annotations

import math

from homeassistant.helpers.storage import Store


class PerformanceMeters:
    def __init__(self, hass, entry_id):
        self.store = Store(hass, 1, f"radiator_orchestrator_{entry_id}_performance")
        self.heating_demand_seconds = 0.0
        self.trv_commands = 0
        self.quiet_deferrals = 0
        self.trv_commands_by_room = {}
        self.quiet_deferrals_by_room = {}
        self._last_tick = None
        self._last_demand = False
        self._dirty = False
        self._last_save = 0

    async def initialize(self):
        try:
            record = await self.store.async_load() or {}
            if not isinstance(record, dict):
                return
            sec = float(record.get("heating_demand_seconds", 0))
            if math.isfinite(sec) and sec >= 0:
                self.heating_demand_seconds = sec
            self.trv_commands = max(0, int(record.get("trv_commands", 0)))
            self.quiet_deferrals = max(0, int(record.get("quiet_deferrals", 0)))
            for attr in ("trv_commands_by_room", "quiet_deferrals_by_room"):
                data = record.get(attr, {})
                if isinstance(data, dict):
                    setattr(self, attr, {
                        str(k)[:120]: max(0, int(v))
                        for k, v in list(data.items())[:64]
                        if isinstance(v, int) and v >= 0
                    })
        except (TypeError, ValueError, OverflowError):
            # Do not compromise heating because historic diagnostics are bad.
            return

    def observe(self, now, demand):
        """Count elapsed prior demand only; drop >5m gaps/restarts."""
        if self._last_tick is not None:
            delta = now - self._last_tick
            if 0 < delta <= 300 and self._last_demand:
                self.heating_demand_seconds += delta
                self._dirty = True
        self._last_tick = now
        self._last_demand = bool(demand)

    def wrote_trv(self, room):
        self.trv_commands += 1
        self.trv_commands_by_room[room] = self.trv_commands_by_room.get(room, 0) + 1
        self._dirty = True

    def deferred_trv(self, room):
        self.quiet_deferrals += 1
        self.quiet_deferrals_by_room[room] = self.quiet_deferrals_by_room.get(room, 0) + 1
        self._dirty = True

    async def flush_if_due(self, now):
        if self._dirty and (self._last_save == 0 or now - self._last_save >= 60):
            await self.flush()
            self._last_save = now

    async def flush(self):
        if not self._dirty:
            return
        await self.store.async_save({
            "heating_demand_seconds": round(self.heating_demand_seconds, 3),
            "trv_commands": self.trv_commands,
            "quiet_deferrals": self.quiet_deferrals,
            "trv_commands_by_room": self.trv_commands_by_room,
            "quiet_deferrals_by_room": self.quiet_deferrals_by_room,
        })
        self._dirty = False
