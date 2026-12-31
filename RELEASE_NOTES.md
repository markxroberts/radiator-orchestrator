## HeatFlow v0.7.28 — Reliable EMS recovery, learned morning readiness and meaningful diagnostics

- **EMS transient flow recovery:** A saved uncertain-write journal no longer blocks forever when the selected flow has returned to the known, captured baseline. During restart, HeatFlow requires at least five minutes and multiple observations of *continuously stable baseline* with all DHW safety signals safe before discarding an uncertain journal, **without issuing another EMS command**. A late acknowledgement, DHW activity or unavailable telemetry resets the observation window; an actually reduced setting still follows the normal bounded restoration path. Journal ownership, failure latches and restart safety are retained.
- **Cold-morning readiness feedback:** For explicitly configured and authorised morning-preheated rooms and linked bathrooms only, HeatFlow now records the measured temperature at the scheduled rising time once per day. A missed target gradually adds 5–12 minutes of lead time per missed morning, capped at 45 extra minutes; consistently early warmth backs the correction down by 3 minutes. During cold mornings (outside ≤8°C), optimistic learned warming rates cannot shorten the existing outdoor-temperature-based preheat allowance. Existing 240-minute per-room maximum, house/occupancy/holiday/window safety and morning boiler permissions remain unchanged.
- **Meaningful quiet-night accounting:** Preserve the existing cumulative *per-evaluation* deferred-update counter for historical continuity. Add a separate **Quiet Night TRV Deferred Episodes Total** recorder meter, counting a given deferred setpoint episode once until it changes or a subsequent write/acknowledgement ends the episode. This remains a proxy, not a claim of physical valve movements avoided.
- **Persisted cycle-aware flow evidence:** New Recorder-friendly total-increasing meters for **Cycle Aware CH Flow Activations Total**, **Cycle Aware Flow Eligible Hours Total**, and **Cycle Aware Reduced Setpoint Hours Total**. An eligible CH decision is distinguished from an actually acknowledged lower *selected EMS flow target*. These counters survive reloads; they cannot prove fuel savings or real water-flow reductions.
- **Diagnostics:** More explicit recovery status, observation age and sample count, per-room latest morning-readiness error and learned lead-time increment, per-room quiet-night episode count, and cycle-aware cumulative time.
- **Safety:** No changes to the CH or DHW relay arbitration, TRV setpoint smoothing, burner power, selected-flow bounds, DHW lockouts or 40-second transient renewal. The existing warmup/comfort safety paths still apply. New counters start at zero in v0.7.28; existing persistent counters are retained.


## HeatFlow v0.7.27 — Fewer repeated TRV writes and short-cycle-aware CH flow

- Match TRV setpoints to each climate entity's advertised target-temperature step (including 1°C Moes models) before writing or comparing feedback. The study's former 29.5°C request versus 30°C readback now resolves without needless retransmission. The existing internal-temperature opening compensation rounds upward where needed.
- New per-room **small setpoint smoothing** (enabled by default): defer one-step PID adjustments for at most five minutes, only with a near-satisfied room, a clearly-open local TRV, and matching acknowledgement of the previous setpoint. First opening, closing, large deficits, preheats and manual comfort requests are not delayed.
- Within the existing *opt-in* experimental CH selected-flow controller, **cycle-aware low-load assistance** may permit the usual bounded 65/70°C target despite a modest 1.0–1.5°C room deficit. It requires at least three confirmed short CH firings over 45 minutes, two reaching 70°C+, and a majority short. Mixed/uncertain/DHW cycles never qualify; preheating, manual overrides, deficits >=1.5°C, missing telemetry and DHW continue to hold baseline.
- New TRV step/write-decision counters and cycle-evidence diagnostics. Flow renewal continues every 40 seconds; the existing HT3 ownership/restoration logic, boiler relay interlocks and DHW controls are unchanged.
- These are conservative changes to measure; reduced burner starts, gas and physical valve movement are not claimed without follow-up history.


## HeatFlow v0.7.26 — Morning manual overrides, EMS CH gating and persistent diagnostics

- **Fix Christmas-morning bathroom overrides**: a manual setpoint created before rising is no longer immediately discarded as "bedtime"; PIR occupancy changes do not cancel it. Scheduled manual overrides expire after 120 minutes by default (30–480 configurable), at actual bedtime, or when an intentional input_boolean occupancy changes. Existing Away, Holiday, Summer Off, window-open, and room Off protections remain effective. A deliberate manual setpoint can independently request the boiler even in a normally secondary room.
- **Improve EMS transient CH flow control**: the flow selected-temperature command is already renewed every 40 seconds. The previous DHW interlock also blocked it merely because the Hot Water relay was requested (often all day from occupancy). Now, when HW is requested, flow writes require observed CH activity *and* independently confirmed DHW, charging, and 3-way-valve signals all OFF. Any active/unknown DHW still blocks writes. Unavailable sensors in non-calling rooms no longer block otherwise safe flow reduction. The status now exposes baseline/comfort gating reasons and the DHW safety-gate reason.
- **Optional backup room temperature sensor**: select an alternate in Edit Room. It is used only after the primary is unavailable continuously for 2 minutes and the backup has a valid reading reported in the past 2 hours. Primary immediately takes over on recovery; no fallback is selected automatically.
- **Persistent performance statistics**: new Recorder-compatible total-increasing sensors for HeatFlow demand hours, successful TRV setpoint commands, and overnight deferred command opportunities. Totals are restored across integration reloads and are separate from existing boiler CH starts, CH runtime and gas meters. Per-room command counts are attributes. These new counters start when v0.7.26 is first installed; no historical data are invented.
- **Safety**: no changes to burner safety limits, manual Away, window-open interlocks or DHW service control. Flow adjustments remain opt-in and conservative; confirmed comfort preheat and large heating deficits still retain baseline flow.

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

