## HeatFlow v0.7.25 — Bedroom morning/evening targets and quiet night-time TRV writes

- Separate optional `input_number` bedroom morning and evening target selectors, with backward-compatible fallback to the existing shared bedroom helper.
- Morning room preheat and evening bedroom preheat/hold honour their respective target; holiday return uses evening bedroom comfort; daytime setback unchanged.
- Optional bedroom quiet-night writes (enabled by default for scheduled bedrooms): defer repeated night-time 5°C close retries and insignificant pre-rise PID setpoint adjustments, while always permitting first bedtime closure, morning opening, frost/cold-room recovery and material setpoint corrections.
- Heating Reason diagnostics report deferred write count and decision.
- No changes to boiler arbitration, DHW, occupancy, window safety or manual comfort targets.


## HeatFlow v0.7.24 — Read-only TRV monitoring without position telemetry

- Fix **HeatFlow Controller** device-panel software version, formerly hard-coded to `0.7.20`; it now follows the installed integration manifest automatically.

- Per-room TRV setpoint acknowledgement diagnostics work with Sonoff and Aqara E1 climate entities even when they expose no valve-position sensor.
- Existing Moes valve-position fault detection remains unchanged; "target reported" does not claim physical valve movement.
- Conservative heating-progress observation flags possible ineffective heating only after 60 minutes of sustained cold demand, 20 minutes of confirmed CH firing (excluding DHW), valid temperature reporting and less than 0.2°C rise.
- Two aggregate diagnostics: TRV Reported Target Demand Count and Possible Ineffective Heating Room Count.
- No changes to boiler commands, PID, TRV write behaviour, safety interlocks or heating targets.


## HeatFlow v0.7.23 — Optional read-only TRV response diagnostics

Per-room optional valve-position sensor; 15-minute confirmation for a commanded-open-but-closed valve, unacknowledged TRV setpoint, or unavailable TRV. Explicit stale-data and locally-satisfied statuses; per-room status sensor and responsive radiator count. No boiler arbitration or TRV command changes.

# HeatFlow v0.7.22 — per-room heating history and opt-in mild-weather comfort control

## Read-only per-room diagnostics (enabled automatically)

Every configured radiator room now has **four new numeric entities**, published as part of HeatFlow Controller:

- **[Room] Measured Heating Temperature** (°C) — the precise external room sensor reading used by HeatFlow, or unavailable when the sensor is missing
- **[Room] Effective Heating Target** (°C) — the target after schedule, occupancy, preheat, setback, explicit overrides and any optional mild-weather adjustment
- **[Room] Heat Demand 0-1** — whether the room PID is requesting heat, even when a secondary radiator cannot independently start the boiler
- **[Room] Primary Boiler Call 0-1** — whether this room is an effective primary radiator currently requesting heat, *before* the low-demand gate

These numeric entities expose `state_class: measurement` for Home Assistant Recorder's five-minute statistics and long-term correlation with boiler CH starts, heating-call duration, outdoor temperature and smart-meter gas usage. They carry the schedule phase, room demand/target reasons, original unadjusted target, weather reduction, primary role and boiler request/relay outcome as attributes.

This fixes a diagnostic limitation: the existing `heating reason` entity's *text* changed only when a reason changed, so it was not a continuous record of each room's demand and target. Recorder's retention rules still apply; existing historical periods before v0.7.22 cannot be reconstructed.

## Optional mild-weather daytime adjustment

Default **OFF**. Under **HeatFlow → Configure → Heating schedule and targets**, enable **mild-weather daytime adjustment** to test a deliberately limited change:

- Uses the outdoor temperature sensor already selected under **Presence**; requires at least **15 minutes above 10°C**, turns back off at **8°C** (2°C hysteresis). Outages or invalid readings restore ordinary targets
- Affects **only living rooms** in the *weekday daytime schedule*, when actually occupied (or in their established occupancy grace / no per-room occupancy sensor), house present, **already within 0.3°C of normal target**
- Reduces their effective heating target by **at most 0.5°C**, never below **20°C** by default. Once adjusted, the room must cool more than **0.75°C below its original target** before the original target is restored, preventing tiny sensor fluctuations from constantly switching targets
- Leaves bedrooms, bathrooms, guest/holiday/work return, morning/evening warm-up, explicit temporary thermostat overrides, night-time and weekend comfort, absent/away/summer and open-window conditions unchanged
- A room that is materially cold still gets its **full original heating target** even on a warm day. This is not a weather-compensation change to boiler water temperature, which remains controlled by the existing optional EMS-ESP flow experiment
- The **Mild Weather Daytime Adjustment** diagnostic reports outdoor temperature, state, affected rooms and configuration; each room's effective target and `mild_weather_reduction_c` are recorded separately

**Evaluation:** With the experiment initially disabled, collect baseline room-demand histories; then enable it if desired, and compare CH starts/demand-hour, gas kWh and actual room temperatures over comparable weather and occupied hours. This experiment cannot guarantee gas savings; excessive short cycling may persist when too few emitters accept heat.

## Safety and compatibility

No change to current targets, existing room/heating schedules, occupancy semantics, minimum relay on/off periods, DHW, flow-temperature command renewal, burner maximum power, summer/holiday, TRV PID settings or sensor-loss protection **unless you explicitly enable the weather adjustment**. All existing options carry forward. No live boiler controls or room settings were changed while preparing the release.

