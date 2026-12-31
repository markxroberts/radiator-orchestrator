"""Persistent, read-only HeatFlow performance meters for Recorder statistics.

Boiler starts, gas and CH runtime remain sourced from existing boiler meters;
these add the previously missing *demand hours* and TRV command totals.
No heating decisions depend on these measurements.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from homeassistant.helpers.storage import Store


class PerformanceMeters:
    def __init__(self, hass, entry_id):
        self.store = Store(hass, 1, f"radiator_orchestrator_{entry_id}_performance")
        self.heating_demand_seconds = 0.0
        self.trv_commands = 0
        self.quiet_deferrals = 0
        self.trv_commands_by_room = {}
        self.quiet_deferrals_by_room = {}
        # Separate *episodes* from the legacy per-evaluation deferred counter.
        self.quiet_episodes = 0
        self.quiet_episodes_by_room = {}
        # Cycle-aware flow eligibility is not the same as an acknowledged
        # lower selected-flow command. Record them separately for Recorder.
        self.flow_assist_activations = 0
        self.flow_assist_eligible_seconds = 0.0
        self.flow_assist_selected_seconds = 0.0
        self.last_flow_assist_activation = None
        self._flow_sample_at = None
        self._last_flow_eligible = False
        self._last_flow_selected = False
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
            self.quiet_episodes = max(0, int(record.get("quiet_episodes", 0)))
            self.flow_assist_activations = max(0, int(record.get("flow_assist_activations", 0)))
            for attr in ("flow_assist_eligible_seconds", "flow_assist_selected_seconds"):
                raw = float(record.get(attr, 0))
                if math.isfinite(raw) and raw >= 0:
                    setattr(self, attr, raw)
            last = record.get("last_flow_assist_activation")
            self.last_flow_assist_activation = (
                last if isinstance(last, str) and len(last) <= 40 else None)
            for attr in ("trv_commands_by_room", "quiet_deferrals_by_room",
                         "quiet_episodes_by_room"):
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

    def quiet_episode(self, room):
        """A newly deferred intended setpoint, not each 20s/60s retry tick."""
        self.quiet_episodes += 1
        self.quiet_episodes_by_room[room] = (
            self.quiet_episodes_by_room.get(room, 0) + 1)
        self._dirty = True

    def observe_flow(self, now, *, eligible, selected):
        """Persist genuine cycle-aware command episodes and elapsed time.

        A selected target is a successfully acknowledged EMS requested value,
        not proof of actual radiator heat or burner efficiency.
        """
        eligible, selected = bool(eligible), bool(selected)
        if self._flow_sample_at is not None:
            elapsed = now - self._flow_sample_at
            if 0 < elapsed <= 300:
                if self._last_flow_eligible:
                    self.flow_assist_eligible_seconds += elapsed
                    self._dirty = True
                if self._last_flow_selected:
                    self.flow_assist_selected_seconds += elapsed
                    self._dirty = True
        if selected and not self._last_flow_selected:
            self.flow_assist_activations += 1
            self.last_flow_assist_activation = datetime.now(timezone.utc).isoformat()
            self._dirty = True
        self._flow_sample_at = now
        self._last_flow_eligible = eligible
        self._last_flow_selected = selected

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
            "quiet_episodes": self.quiet_episodes,
            "flow_assist_activations": self.flow_assist_activations,
            "flow_assist_eligible_seconds": round(self.flow_assist_eligible_seconds, 3),
            "flow_assist_selected_seconds": round(self.flow_assist_selected_seconds, 3),
            "last_flow_assist_activation": self.last_flow_assist_activation,
            "trv_commands_by_room": self.trv_commands_by_room,
            "quiet_deferrals_by_room": self.quiet_deferrals_by_room,
            "quiet_episodes_by_room": self.quiet_episodes_by_room,
        })
        self._dirty = False
