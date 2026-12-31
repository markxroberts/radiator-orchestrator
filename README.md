# HeatFlow v0.7.28 — Safer restart recovery and measurable heating outcomes

**EMS flow recovery.** A timed-out selected-flow write may leave a stored
ownership record labelled uncertain. The controller now observes the original
captured setpoint for five uninterrupted minutes with safe DHW telemetry before
it can clear that uncertain record *without writing to the boiler*. Delayed
lower-flow acknowledgements reset confirmation and are restored through the
existing one-attempt path. Look at the **Experimental CH Flow Temperature**
entity's `uncertain_recovery_elapsed_seconds`,
`uncertain_recovery_observations` and state.

**Morning preheat learning.** When a selected, authorised room or linked
bathroom is still too cold at scheduled rise, HeatFlow records one daily
readiness observation and gradually moves that room's next preheat earlier,
up to 45 additional minutes (within its configured maximum). No separate
preheat is activated in unused or unauthorised rooms. When outdoor
temperature is 8°C or below, a warm-weather learned rate cannot reduce the
existing weather-based minimum lead time. Inspect
`morning_readiness_error_c`, `morning_readiness_last_date`,
`morning_readiness_status`, `morning_extra_lead_minutes`, and
the calculated per-room preheat minutes/method under **Heating Reason**
or **Room Heating Summary**. Room-specific heating authorisation remains
unchanged.

**Overnight TRV quiet mode.** The existing **Quiet Night TRV Deferred Updates
Total** remains the historical count of evaluation checks deferred. The new
**Quiet Night TRV Deferred Episodes Total** counts distinct pending-command
episodes and has per-room attributes. These are not measured motor movements.

**Cycle-aware flow history.** New persistent Recorder totals capture
successful cycle-assisted lower selected-flow activations, hours eligibility
was present, and hours a lower selected setpoint was acknowledged. No one
should equate selected setpoint time with gas savings or confirmed lower
radiator supply temperatures; compare daily CH starts, runtime, outdoor
conditions, room readiness and gas.


# HeatFlow v0.7.27 — TRV command step and cycle-aware flow improvements

**Whole-degree Moes radiator valves:** HeatFlow now derives the temperature
step from the actual Home Assistant TRV climate entity and rounds requested
setpoints onto the valve's supported grid. For example, a 29.5°C PID request
and 30°C readback on a 1°C valve no longer trigger repeated write attempts.
Compensation for an overly warm TRV sensor rounds upward to preserve its
opening margin. A small, already-warm, already-open valve PID adjustment may
be held for at most five minutes when the room is close to target. First
opening, closure, manual requests, morning/evening preheat and cold-room
recovery are unchanged. Each room has an option to disable smoothing.

**CH short cycling:** With the existing experimental CH selected-flow
controller *enabled*, HeatFlow can cautiously lower the selected temperature
to its existing 65/70°C bands when recent confirmed CH burner cycles are
mostly short and have reached high flow temperature, even if a few rooms are
1.0–1.5°C below target. It requires three confirmed short CH cycles in 45
minutes, at least two reaching 70°C, and at most four primary radiators
calling. It never counts DHW/mixed/uncertain cycles. Preheat, deliberate
manual comfort, >=1.5°C deficit, missing telemetry and DHW all still retain
baseline flow. This can be disabled separately via **Cycle-aware CH flow
temperature assistance** in central HeatFlow settings. Existing transient
40-second renewal, bounded reductions, ownership journal and restoration
remain unchanged. No CH relay or DHW relay arbitration is changed.

To assess effectiveness, inspect **Experimental CH Flow Temperature**:
`cycle_assist_active`, `cycle_assist_status`, `cycle_evidence`,
`baseline_reasons`, and `dhw_gate_reason`. For each room, inspect
**Heating Reason** or **Room Heating Summary**:
`trv_device_step_c`, `trv_quantized_setpoint_c`,
`trv_step_aligned_skips_since_reload`,
`trv_small_adjustment_deferrals_since_reload`, and
`trv_last_write_decision`. The persistent TRV command count and CH
start/run-time statistics provide a basis for later assessment.


# HeatFlow v0.7.26 — Operational fixes and persistent heating performance

- **Fix Christmas-morning bathroom overrides**: a manual setpoint created before rising is no longer immediately discarded as "bedtime"; PIR occupancy changes do not cancel it. Scheduled manual overrides expire after 120 minutes by default (30–480 configurable), at actual bedtime, or when an intentional input_boolean occupancy changes. Existing Away, Holiday, Summer Off, window-open, and room Off protections remain effective. A deliberate manual setpoint can independently request the boiler even in a normally secondary room.
- **Improve EMS transient CH flow control**: the flow selected-temperature command is already renewed every 40 seconds. The previous DHW interlock also blocked it merely because the Hot Water relay was requested (often all day from occupancy). Now, when HW is requested, flow writes require observed CH activity *and* independently confirmed DHW, charging, and 3-way-valve signals all OFF. Any active/unknown DHW still blocks writes. Unavailable sensors in non-calling rooms no longer block otherwise safe flow reduction. The status now exposes baseline/comfort gating reasons and the DHW safety-gate reason.
- **Optional backup room temperature sensor**: select an alternate in Edit Room. It is used only after the primary is unavailable continuously for 2 minutes and the backup has a valid reading reported in the past 2 hours. Primary immediately takes over on recovery; no fallback is selected automatically.
- **Persistent performance statistics**: new Recorder-compatible total-increasing sensors for HeatFlow demand hours, successful TRV setpoint commands, and overnight deferred command opportunities. Totals are restored across integration reloads and are separate from existing boiler CH starts, CH runtime and gas meters. Per-room command counts are attributes. These new counters start when v0.7.26 is first installed; no historical data are invented.
- **Safety**: no changes to burner safety limits, manual Away, window-open interlocks or DHW service control. Flow adjustments remain opt-in and conservative; confirmed comfort preheat and large heating deficits still retain baseline flow.



# HeatFlow v0.7.25 — distinct bedroom targets and quieter night-time TRV writes

Bedroom morning and evening targets can now be selected independently in
**HeatFlow → Configure → Heating schedule and target helpers**.
Choose **Bedroom morning target** and **Bedroom evening target**, both optional
`input_number` entities. The existing **Bedroom comfort temperature fallback**
(`bedroom_target`, e.g. `input_number.bedroom_temperature`) continues to
serve either period when no phase-specific helper is assigned. Daytime bedroom
setback remains separate. Morning preheat and evening preheat/comfort hold use
the corresponding phase's target; holiday-return bedroom comfort uses evening.
No helper migration is required, and the legacy bedroom target is not removed.

**Quieter bedrooms overnight:** Each bedroom's Edit Room settings now include
**Reduce unnecessary overnight bedroom TRV setpoint commands** (enabled by
default for bedrooms when scheduling is active). Within the configured
bedtime-to-rising window, including pre-rise heating, HeatFlow avoids
retransmitting an already-commanded 5°C closed setpoint more than once
per 30 minutes and delays minor (<1.5°C) PID setpoint nudges for up to
20 minutes while the TRV is already reporting an open-enough setpoint.
The first bedtime close, initial morning-preheat open, frost/cold-room
recovery, substantial setpoint changes, locally-closing valves, and the final
close when the room is satisfied bypass the smoothing.

The Heating Reason diagnostics expose
`quiet_night_trv_deferred_writes_since_reload` and
`quiet_night_trv_last_reason` to verify how often repeat commands were
avoided. This only coalesces **HeatFlow setpoint writes**. Zigbee TRVs can
still move autonomously based on their own temperature sensors or calibration.
It cannot eliminate every physical motor noise. No boiler safety or frost
protections are disabled.


# HeatFlow v0.7.24 — Sonoff/Aqara diagnostics without a valve-position sensor

All radiator rooms now get **read-only TRV response monitoring** even if
**TRV valve-position sensor** is left empty in **HeatFlow → Configure → Edit room**.

- **Moes (position configured):** Existing reported valve-opening checks remain
  in place, including the 15-minute confirmation and 30-minute position
  freshness limits. \`open\` is a *device-reported* valve opening, not proof
  of actual radiator water flow.
- **Sonoff/Aqara (no position sensor):** \`target_reported\` means the
  climate entity currently **reports** a setpoint matching HeatFlow's command,
  within the existing 0.55°C tolerance. This may be an optimistic HA/Z2M
  state update, **not confirmed Zigbee delivery or actuator movement**.
  Disagreement lasting 15 minutes becomes \`setpoint_mismatch\`;
  \`trv_locally_satisfied\` distinguishes a warm internal TRV from a cold
  external room sensor; unavailable/unknown readings remain inconclusive.
- **All rooms:** A separate heating-progress assessment requires 60 minutes
  of continuous demand at least 0.8°C below target, at least **20 minutes
  of observed CH burner firing** (not DHW cycles or relay-on time),
  a recently reported external temperature, an adequately commanded valve,
  and less than 0.2°C warming to flag \`possible_ineffective_heating\`.
  This is a *possible low heat-delivery warning*, not a confirmed TRV fault.
  Missing telemetry, short burner cycles, short-lived occupancy or changed
  targets do not qualify.

The existing **<Room> TRV Response** diagnostic now includes
\`valve_status\`, \`target_reported\`, \`heating_progress_status\`,
\`room_temperature_c\`, \`room_target_c\`, \`temperature_rise_c\`,
\`confirmed_ch_seconds\` and \`observation_seconds\`.
**TRV Reported Target Demand Count** and **Possible Ineffective Heating Room
Count** are new aggregate sensors; **Responsive Radiator Demand Count**
remains restricted to rooms with actual, fresh reported valve *position*
and is intentionally not inflated by optimistic climate setpoints.

No PID, relay, TRV command, occupancy, DHW, low-demand cutoff or safety
timing changes are made. Monitoring windows restart after an integration
reload; they do not diagnose previously recorded history.


# HeatFlow v0.7.23 — read-only TRV response monitoring

## TRV response monitor

For each radiator with a supported position sensor, go to **HeatFlow → Configure →
Edit room** and select **TRV valve-position sensor** (for example
`sensor.study_radiator_position`). The monitor is disabled per room until a
sensor is selected; no boiler or actuator control changes.

New diagnostic entities:

- **<Room> TRV Response**: `open`, `confirming_closed`,
  `valve_unresponsive`, `confirming_setpoint_mismatch`,
  `setpoint_mismatch`, `trv_locally_satisfied`, `position_stale`,
  `position_unavailable`, `trv_unavailable`, `idle`, or `disabled`.
  Attributes include the HeatFlow requested setpoint, TRV-reported target and
  local temperature, valve position, report age, issue duration, and whether a
  fault has been confirmed.
- **Responsive Radiator Demand Count**: calling, participating radiators with
  a **fresh reported opening above 5%**, and attributes for coverage/faults.

Closed valves and setpoint mismatches must persist for **15 minutes** to be
classified as confirmed. Position states older than **30 minutes** (or with
unknown freshness) are inconclusive, not evidence of motor failure. Position
reports are device-provided estimates, **not** mechanical/flow confirmation.
Neither the diagnostics nor the responsive count affect HeatFlow demand,
TRV writes, low-demand gating, or relay operation.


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

---
# HeatFlow v0.7.21 — renew temporary Worcester Bosch HT3/EMS-ESP commands

The Worcester Bosch Greenstar Highflow 440CDi ErP accepts selected CH flow-temperature commands, but its `selflowtemp` request **expires after approximately 60 seconds**. The selected maximum burner power (`selburnpow`, not actual modulation or `burnmaxpower`) may likewise revert after about **five minutes**. A one-time write cannot sustain either setting.

**Selected CH flow temperature (existing opt-in experiment)**

- Renews an established, actively required 65°C/70°C CH target at most every **40 seconds**, on an independent 20-second maintenance check. Reassertion of the SAME target is distinct from reducing to a NEW target: the original 3-minute low-demand confirmation and 10-minute interval between reductions remain.
- A return to the captured baseline (normally 75°C) after an earlier command is treated as an expected expiry, not a user intervention. Unexplained third-party values must persist at least 180 seconds outside known DHW activity before HeatFlow relinquishes control. DHW-related 53°C/85°C excursions pause adjustments rather than causing an immediate permanent fault.
- No temperature command is sent while the DHW-active, charging or three-way-valve signals indicate DHW use or are unavailable. Baseline capture also waits for those signals to be safely OFF. Existing protections for CH demand, comfort, sensor loss, preheat and high observed flow remain in force.
- Existing baseline-ownership journal and safe restore-on-disable/unload/restart protections are retained. An uncertain write latches a fault without unbounded retries. The diagnostic **Experimental CH Flow Temperature** now exposes successful renewals and expected setpoint reversions.

**Selected maximum burner power (separate optional control)**

- Under **HeatFlow → Configure → Boiler settings**, explicitly enable **Maintain selected maximum burner power during CH**, select **`number.boiler_selburnpow`** and set a target (default **90%**). **OFF by default:** upgrading does not modify burner power.
- On a valid CH heating request with independent DHW signals known OFF, this requests the selected **maximum** burner power percentage, renewing at most every **240 seconds** (four minutes), faster than the observed five-minute expiry.
- It does **not** command actual burner modulation, permanent `number.boiler_burnmaxpower`, pump mode, or DHW operation. It cannot override physical boiler safety systems and should be tested for room warm-up comfort.
- During DHW it pauses; when CH ends, the option is disabled or HA unloads, it restores its captured initial setting when safe. A durable ownership journal allows conservative restoration on restart. An unexpected persistent third-party edit causes it to relinquish control rather than repeatedly overwrite the new value.
- A new **Selected Burner Maximum Power Control** diagnostic sensor reports actual, target, captured baseline, renewal count, expected expiries and fault state.

**Experimental caution:** No live boiler commands were issued in preparing this update. Both controls require explicit enabling and correctly selected EMS-ESP entities. Use the independent readbacks and the CH Starts per HeatFlow Demand Hour sensor to judge whether cycling and room warm-up improve. In particular, lowering CH flow temperature may reduce radiator heat output and worsen low-load cycling.

Update through HACS to **v0.7.21** and restart Home Assistant to initialise the new lease-renewal timers.

---

# HeatFlow v0.7.20

## CH/DHW classification

Isolated DHW three-way-valve activity no longer proves DHW firing or turns a CH cycle into mixed_CH_DHW. Valve activity remains in `firing_evidence.dhw_valve_on` and start/end snapshots. Independent DHW-active/charging evidence and start counters retain their existing roles; missing independent signals and counter conflicts remain uncertain. Asynchronous counters can still lag a cycle; these are observations, not definitive hydraulic diagnoses.

## Experimental selected CH flow temperature

Disabled by default. No entity is automatically selected. Existing heating, DHW, relay minimum-on/off and boiler protections are unchanged.

After explicitly selecting the EMS-ESP selected CH temperature number, HeatFlow captures its current setting (normally 75°C) as the baseline. One or two calling **primary** radiators request 65°C; three or four request 70°C; five or more request the captured baseline. Targets never exceed the captured baseline. Secondary radiators are excluded from the count. This is room demand, not measured valve position or radiator output.

Reductions require three minutes of stable demand and at least ten minutes since the last write. Increases and fallback to baseline take priority. Holiday/work-return, morning/evening preheat and comfort holds, manual overrides, sensor loss/grace, deficits of at least 1°C, no demand and missing flow observations prevent reduction. At observed flow ≥85°C the experiment stops and attempts baseline restoration; this is not a boiler safety cutoff.

DHW-active, charging and valve signals must all be known OFF and HeatFlow must have no hot-water request before any write, including restoration. Unavailable selected entities, invalid bounds/step/units and failed readback prevent continuing modulation. Each write has a bounded acknowledgement wait, with no resend loop. External changes relinquish ownership. Persistent ownership records support restart recovery without adopting a reduced baseline. Disable, unload and clean shutdown restore the baseline only while still owned and safe; DHW/unavailability defer restoration until a later evaluation or restart. A failed restoration is not retried automatically, including across restart, and needs manual checking. A timed-out command retains its journal for possible late acknowledgement.

**Activation:** Install v0.7.20 through HACS, restart Home Assistant, then open HeatFlow → Configure → Boiler settings. Select `number.boiler_selflowtemp` only after confirming it is the EMS-ESP **selected central-heating flow temperature**, then enable experimental CH flow temperature modulation. Verify its current baseline first; a validated Celsius baseline between 60 and 85 is required. Do not select a DHW temperature, power limit or pump setting. No automatic activation occurs on upgrade.

**Observe:** Experimental CH Flow Temperature exposes status, requested setpoint, actual readback, observed flow, captured baseline, ownership and fault separately. Compare with CH Starts per HeatFlow Demand Hour, confirmed CH durations/peaks and room comfort. Lower flow temperature can worsen cycling with too few emitters; no efficiency or cycling improvement is assumed. Disable the experiment if results worsen and verify baseline restoration. If a fault reports manual action, inspect the actual selected temperature and restore the recorded baseline manually when safe; do not repeatedly toggle/reload to force commands.

239 isolated automated tests pass, plus compilation and JSON validation. No physical-boiler validation or live setting changes were performed during repository work.

---

# HeatFlow v0.7.19 — CH burner-aware cutoff, multi-source DHW diagnosis and performance tracking

**This release improves cycle diagnostics and the optional low-demand optimisation; it does not change the selected EMS flow temperature (75°C), burner output limits, pump settings or DHW control.**

## Burner-aware low-demand cutoff

Where the low-demand cutoff is already enabled, the controller now prefers to wait for an **active, EMS-confirmed CH burner firing** to finish before removing the heating request, with a **maximum 180-second additional wait** after the low-demand confirmation. The maximum is configurable (0–300 seconds) in **HeatFlow → Configure → Boiler settings**; use 0 to restore immediate suppression after the original 120-second low-demand confirmation. The hold is *not* applied when flame/CH evidence is missing or DHW activity is observed, nor if a room is turned off, its window opens, or demand disappears. Holiday/work return, evening/morning warmups, valid comfort requests, and Zigbee sensor-loss grace still take priority. Normal boiler min-on/min-off relay protection remains unchanged.

**Low Demand Boiler Call Status** now reports the remaining burner hold, a bounded count of burner-finish deferrals, number of actual suppression episodes and suppressed heating-request minutes since reload. These are observations; we cannot directly count counterfactual 'avoided' burner starts. Once the flame ends naturally, an established low-demand condition can suppress the next requested firing. The extra wait has a hard cap to avoid sustaining a boiler call indefinitely when emitters cannot absorb heat.

## More independent CH/DHW evidence

The event recorder compares its existing CH/DHW-active flags with **DHW charging**, the **DHW three-way valve**, and the **CH, DHW and total burner starts counters**. Those are useful on the Worcester Bosch installation because `binary_sensor.boiler_dhw_active` can stay OFF even while the DHW-start counter increases. Counter increments observed around a flame cycle are stored alongside the raw flags and the classification reason. Conflicting evidence is reported **uncertain_CH_DHW** rather than misclassified as CH-only. Counter updates can lag the burner, so per-cycle classification remains diagnostic, not a direct proof of the cause of every start.

## Demand-normalised performance

**CH Starts per HeatFlow Demand Hour** is a new numeric diagnostic entity. It divides the EMS CH starts-counter increase since the integration reload by hours of actual HeatFlow requested heating (not clock time), after at least ten minutes of observed demand. Its attributes include CH/DHW starts since reload, heating-request hours, relay-on hours, short-CH-cycle count, median and p90 durations of recent confirmed CH cycles, median peak flow and initial demand, as well as low-load suppression counts, deferrals and minutes.

All of these metrics reset on reloading HeatFlow; recent per-cycle measures are bounded to 20 completions. They do not estimate radiator kW or boiler flow-return temperature difference, because those are not directly measured. Recorder will retain its ordinary numeric sensor history over Home Assistant restarts.

**Installation:** Update HeatFlow via HACS to **v0.7.19**, restart Home Assistant and check the Low Demand Boiler Call Status and CH Starts per HeatFlow Demand Hour entities. Since the low-demand cutoff is already enabled in the observed installation, its state remains enabled after updating; watch for excessive room-temperature drop or rapidly repeated CH burns and disable the cutoff if comfort worsens. The boiler-facing changes have regression tests but have not been validated against the physical boiler.

---

# HeatFlow v0.7.18 — diagnose cycling and optionally reduce tiny-load boiler calls

## More reliable CH/DHW cycle recorder (read-only)

The EMS central-heating flag may turn ON after a burner ignition and OFF at shutdown. Previously the recorder classified many short, clearly heating-associated burns as `uncertain_CH_DHW` because it expected CH to be ON at ignition. Now it accumulates **positive CH and DHW evidence while the flame is actually burning**, ignores the CH-off state at shutdown for classification, and distinguishes `CH`, `DHW`, `mixed_CH_DHW`, and `uncertain_CH_DHW`. Missing DHW data remains uncertain rather than claiming CH-only. A `classification_reason` explains each result.

The original **Last CH Burner Cycle Duration** sensor now retains the *last confirmed CH* duration even if more recent burns are uncertain or DHW-only. Its attributes include the last cycle, last confirmed CH cycle, counts by type since integration reload and the three most recent cycle records. New recorder-friendly sensors (under HeatFlow Controller) are **Last CH Peak Flow Temperature**, **Last CH Minimum Observed Burner Modulation** and **Last CH Flow Rise During Firing**. Individual cycles also report peak flow, minimum and maximum observed nonzero burner modulation, plus the number of calling TRVs whose requested setpoint exceeds their internal sensed temperature by more than 0.5°C.

**Interpretation limits:** A TRV's requested setpoint is *not* its actual valve opening. Burner modulation % is *not* minimum boiler output in kW, and flow temperature rise is *not* boiler flow-minus-return ΔT. The actual return temperature is not available on this installation; no calculation assumes it. Cycle history remains in memory (20 records) and resets on integration reload. Do not interpret a small number of confirmed cycles as exhaustive measurement without first checking the uncertainty counts.

## Optional low-demand boiler cutoff

Under **Settings → Devices & services → HeatFlow → Configure → Boiler settings**, a new **Enable low-demand boiler cutoff** option is **OFF by default**. This is an experimental optimisation for periods when one or two radiators remain technically calling despite being practically at target.

When enabled, **all** of the following must hold before HeatFlow drops the boiler call: no more than 2 calling radiators, no room more than **0.15°C** below its effective target, combined positive deficit at most **0.30°C**, and these conditions continuously confirmed for **120 seconds**. The ordinary minimum-on relay timer still applies. After stopping, demand must increase to at least **0.60°C** in any room or in total, or exceed the configured calling-room limit, before the boiler call is permitted again. These thresholds and confirmation period can be adjusted in Boiler settings.

The cutoff **never** overrides a room's individual PID settings or creates heat demand. It is bypassed during holiday/work return, morning/evening preheating and warm-up holds, explicit room temperature overrides, sensor dropout grace and invalid temperature readings. Confirmed window-open, room OFF, Summer Off, scheduled setback and existing minimum-on/off protection continue to take precedence. Domestic hot water remains independent. The new **Low Demand Boiler Call Status** diagnostic entity reports whether the gate is disabled, confirming, suppressing, or protecting a comfort call, with deficit and timer attributes.

For initial evaluation, **leave the cutoff disabled** for a few days while checking the newly corrected CH diagnostics. If enabling it, compare starts per hour and actual room temperatures before/after. If rooms cool too far or demand resumes too slowly, turn it off and adjust thresholds conservatively. This deliberately does **not** change the EMS selected flow temperature (currently 75°C), the selected burner-power limits, pump settings, or the Hive on-demand temperature.

**Upgrade:** Install v0.7.18 via HACS and restart Home Assistant; verify that the installed `manifest.json` shows `0.7.18`. It introduces additional sensor entities and preserves existing diagnostic entity IDs and previously configured settings. Changes were exercised in isolated automated tests, not a physical boiler test.

---

# HeatFlow v0.7.17 — link bathrooms to occupied living rooms

Bathrooms can now link to any combination of **bedrooms and living rooms**, including kitchen, dining room and study configurations with room type **living**. Existing bedroom links and saved settings need no migration.

## Settings

1. Update through HACS and restart Home Assistant.
2. Under **Settings → Devices & services → HeatFlow → Configure → Edit room**, ensure the living room, kitchen, dining room and study each have room type **living** and their own occupancy entity (`binary_sensor` or `input_boolean`).
3. Open **Configure → Link bathrooms to rooms**, choose the downstairs bathroom and select those rooms under **Linked bedrooms or living rooms**.
4. Enable **Warm with occupied living rooms or bedrooms calling for heat** (the existing option, enabled by default).
5. Keep the bathroom **secondary** if it should only use heating already requested elsewhere. Make it **primary** only if it should be allowed to request the boiler itself.

Any linked living room reporting **on** raises the bathroom to its own scheduled bathroom target, even if the living room is already warm. An off, missing, unknown or unavailable living-room occupancy entity does not qualify; there is no linked living-room occupancy grace period. Bedroom links retain their existing demand-based behaviour. Disabling the linked warming option disables both forms of daytime linking. It does not disable separately configured morning preparation.

The bathroom uses its existing morning/day/evening target helpers, not the living room's target. Daytime bathroom target defaults to 17°C: raise that helper if you want a warmer daytime bathroom. Overnight protection, away/empty-house restrictions, summer mode, room OFF, window and temperature safeguards remain enforced. Temporary bathroom thermostat overrides take priority over linked warming.

**Optional morning preparation:** “Warm bathroom before scheduled rising time” and “Bathroom may start boiler during morning warm-up” retain their existing meanings and lead/hold settings. Occupied living rooms can authorise this window. House-presence fallback applies only when at least one bedroom is linked, and linked-bedroom input_boolean gating remains unchanged. A living-only bathroom needs actual linked occupancy (or its own explicit occupancy input_boolean) for morning preparation. For predictable downstairs morning warming independent of living-room occupancy, use the existing **Morning preheating by room** settings.

During work/holiday return, living-room links qualify normally even while the house is empty, just like other ordinary rooms. Bathrooms linked exclusively to unused guest bedrooms retain their exclusion. Linked occupancy never triggers domestic hot water; that still uses the bathroom's own occupancy and DHW permissions.

**Diagnostics:** generic `linked_rooms`, `linked_rooms_occupied` and `linked_rooms_calling_heat` attributes identify all linked room types; existing `linked_bedrooms*` attributes remain compatibility aliases. The new target reason is `linked_living_room_occupied`. TRV temperature compensation, PID, boiler relay timing, 60-second sensor-dropout protection, and read-only Hive/EMS cycle monitoring retain their existing implementations.

Validation covers controller behaviour, configuration selection/save/clear/rename/delete, invalid links and the existing regression suite. These are isolated Home Assistant simulations; physical hardware behaviour has not been validated for this release.

---

# HeatFlow v0.7.16 — preserve heating through short Zigbee sensor interruptions

HeatFlow now retains an **already-established heating request for up to 60 seconds** when a configured room temperature or window input becomes temporarily `unknown` or `unavailable`. This addresses the 17 November 2026 holiday-return incident: restarting Zigbee2MQTT at 11:22:59 briefly invalidated multiple room readings, causing a momentary drop in primary radiator demand. The boiler's normal five-minute minimum-off protection then unnecessarily delayed rewarming.

- **Existing calls only:** a room must already be calling for heat and have a valid temperature/window observation within the previous 60 seconds. Unavailable sensors on startup do not initiate a heating request; this grace state is not persisted.
- **Immediate recovery:** when valid readings return, normal target/PID decisions resume immediately. If inputs remain missing after the grace period, heating for those rooms stops normally.
- **Safety priorities:** an explicit room OFF, confirmed open window, Summer Heating Off, scheduled/holiday/occupancy target reduction, and nighttime protection continue to override grace immediately. No changes to the configured five-minute boiler relay minimum-on/off times.
- **Diagnostics:** the room's **Heating Reason** reports `sensor dropout grace temperature unavailable` (or window input equivalent) while holding a call; attributes `sensor_dropout_grace_active`, `sensor_dropout_grace_reason`, and `sensor_dropout_grace_remaining_seconds` show why and how long. The diagnostic history records entry into and exit from grace.
- **DHW unchanged:** no changes to domestic hot-water logic or to EMS/Hive commands beyond avoiding unnecessary ON→OFF transitions due solely to a brief sensor outage.

The read-only CH cycle recorder introduced in v0.7.15 remains in place, including the event-loop callback fix. It captures burner firing durations with external temperature and radiator demand measurements, but does not control the boiler.

**Version visibility:** v0.7.15 was already declared in the repository's integration `manifest.json`, but the README heading still displayed v0.7.14. This release updates both to **v0.7.16**. Home Assistant reports the version of the **installed manifest** after files are updated and Home Assistant restarts; HACS may display a commit hash instead of a semantic version when tracking a custom repository without matching GitHub release tags. Refresh the HACS repository, download the updated release/commit, restart HA, and check `/config/custom_components/radiator_orchestrator/manifest.json` if the integration page still says an older version.

---

# HeatFlow v0.7.14 — Home Assistant 2026.11 climate API compatibility

Home Assistant 2026.11 renamed the temperature properties used by climate integrations and warns that the old names will stop working in 2027.11. HeatFlow's `RoomClimate` has been migrated to:

- `_attr_native_temperature_unit = UnitOfTemperature.CELSIUS` (previously `_attr_temperature_unit`)
- `native_current_temperature` (previously `current_temperature`)
- `native_target_temperature` (previously `target_temperature`)

This is a compatibility-only change: the room's measured temperature still comes from its configured external sensor, and its displayed target still reflects the active heating schedule or manually configured target. Heating decisions, temporary room overrides, TRV valve compensation, boiler minimum-on/off protection, Hive/EMS read-only cycle monitoring, and domestic hot-water controls are unchanged.

This release **requires Home Assistant 2026.11 or newer**, matching the new upstream API. The HACS minimum supported version was set accordingly. It includes a regression test that checks all three new members and their existing scheduled and manual-temperature behaviour.

**Install:** Update HeatFlow from HACS and restart Home Assistant. The three climate-entity deprecation warnings should no longer appear. The separate v0.7.13 monitoring sensors and their Recorder statistics retain their entity IDs; a short HA restart simply leaves a brief recording gap.

---

# HeatFlow v0.7.13 — read-only Hive/EMS heating-cycle comparisons

HeatFlow now exposes **seven recorder-friendly numeric diagnostic sensors** that align the HeatFlow controller's requests with Hive and EMS observations on the same Home Assistant timeline. This allows the boiler's short-cycling problem to be investigated without modifying the boiler, Hive thermostat or EMS settings.

| Diagnostic sensor (under HeatFlow Controller) | State | Interpretation |
| --- | --- | --- |
| Cycle HeatFlow Heating Demand (0/1) | 0 / 1 | Controller's requested CH call |
| Cycle Heating Switch State (0/1) | 0 / 1 | Confirmed HA state of the configured heating switch, e.g. `switch.boiler_controller` |
| Cycle Hive Target Temperature | °C | Real Hive setpoint, generally 12°C / 24°C in the current setup |
| Cycle Hive Heating Action (0/1) | 0 / 1 | Hive reports idle/off versus heating; does **not** guarantee a physical receiver relay state |
| Cycle EMS Burner Firing (0/1) | 0 / 1 | EMS flame state, includes DHW |
| Cycle EMS Central Heating Active (0/1) | 0 / 1 | EMS central heating active (not a flame-proving signal) |
| Cycle EMS Hot Water Active (0/1) | 0 / 1 | EMS DHW activity to exclude DHW-only starts |

These are read-only diagnostics. Their 0/1 values have `state_class: measurement` so Recorder can expose five-minute/hourly numeric statistics and approximate duty cycle. Missing/unavailable sources produce unavailable diagnostic values, not false OFF. Sensors retain stable unique IDs over restarts. State changes in Hive and EMS also trigger controller publication, in addition to the regular 60-second tick; very short events may still be missed.

The new options menu **HeatFlow → Configure → Heating cycle comparison (read-only)** lets you change which Hive/EMS sources the sensors observe. When not explicitly configured, it uses `climate.boiler_controller_heat`, `binary_sensor.boiler_heatingactive`, and `binary_sensor.boiler_dhw_active`, known from the current installation. It obtains the gas/flame signal from your existing `ems_gas` mapping or defaults to `binary_sensor.boiler_burngas`. The heating switch is automatically the one already configured in HeatFlow, currently `switch.boiler_controller`; `switch.central_heating` is not assumed to be the same thing.

**How to diagnose cycling:** Compare the seven cycle entities with existing `sensor.boiler_heatstarts`, `sensor.boiler_heatworkmin`, `sensor.boiler_curflowtemp`, `sensor.boiler_curburnpow` and `sensor.boiler_heatingpumpmod`. Many burner starts during a period where HeatFlow demand, HeatFlow switch and Hive heating action remain active suggest the boiler is stopping its flame within a sustained external demand. Changes in these signals immediately before burner starts implicate upstream relay/Hive arbitration instead. There can also be independent DHW firing, so filter those periods.

**Important:** Recorder only starts storing these new sensor states after you install v0.7.13 and restart Home Assistant. Existing EMS counters remain available for the earlier baseline. This monitoring update does not attempt to lower the 75°C flow limit, modify pump settings, change the 24°C Hive setpoint, or otherwise control EMS.

---

# HeatFlow v0.7.12 — optional TRV internal temperature compensation

This release fixes a failure mode where HeatFlow's separate room sensor is below its comfort target but a nearby TRV's own temperature sensor reads warmer than its commanded setpoint. For example, a radiator valve may read **24.4°C** while the existing PID sends **23°C**, so its own thermostat closes before the room warms.

Under **HeatFlow → Configure → Edit room → Master Bedroom**, you can enable **Compensate for TRV's internal temperature when heating** and set **TRV opening margin above its own sensor (°C)**, default **1.5°C**. This is **off for all existing rooms** until explicitly enabled; configure other affected rooms independently.

When the room is genuinely demanding heat and is permitted to participate in boiler heating, HeatFlow reads the existing Zigbee/TRV climate entity's `current_temperature`. The output is the greater of the ordinary external-sensor PID setpoint and the TRV's measured temperature plus the chosen opening margin, **rounded upward to the next 0.5°C** and capped at **30°C**. For the observed 24.4°C internal temperature and 23°C ordinary setpoint, the corrected command is **26.0°C**.

The *separate room temperature sensor* remains the sole source deciding when a room reaches its target. When demand ends, the room has a window open, or it cannot participate in an active boiler call, the TRV is returned to the usual 5°C off setpoint. Boiler minimum on/off time, guest bedroom restrictions, Away, holiday, Summer Off, scheduled night setback, manual overrides, EMS monitor-only and hot-water controls remain unchanged.

If the TRV's `current_temperature` is missing, invalid or unavailable, HeatFlow falls back to the original PID setpoint rather than inventing a reading. If the necessary setting exceeds 30°C, it is capped and the Heating Reason diagnostic reports `max_setpoint_limited`. There is no guarantee a valve will actually open at its maximum target; consider a TRV's calibration or sensor configuration if that happens.

New **Heating Reason** attributes: `trv_internal_temperature_c`, `trv_pid_base_setpoint_c`, `requested_trv_setpoint_c`, `trv_compensation_enabled`, `trv_opening_margin_c`, `trv_compensation_status`, and `trv_compensation_applied`. The HeatFlow virtual thermostat also exposes the internal measurement and compensation status.

**Install:** Update HeatFlow through HACS and restart Home Assistant. Enable compensation for affected rooms under **Edit room**. Confirm the bedroom's *external* measured temperature remains below target, its `demand` is true, its `trv_compensation_status` is `boosted`, and the **actual Aqara climate target** is above its own internal measurement. The normal 60-second TRV write throttle may delay an updated command.

---

# HeatFlow v0.7.11 — remote manual heating and work-return diagnostics

When everybody is out, HeatFlow applies the house-absent setback, and previous versions ignored a manual change made to a HeatFlow room thermostat. This prevented remote prewarming when the automatic work-return window did not run.

**Fix:** An explicit manual change on a **HeatFlow Heating** virtual thermostat now takes priority over the empty-house setback while scheduling is enabled, during the daytime/evening schedule. Use the HeatFlow virtual room thermostat, not the Zigbee/Aqara radiator valve directly. Manual adjustments remain temporary (expire on an observed room-occupancy transition or at bedtime), and their original target is still remembered.

**Safety:** This does not override HeatFlow's *Holiday / Away* switch, holiday mode, *Summer Heating Off*, room turned Off, night setback, window-open protection, or boiler minimum on/off times. A secondary room cannot independently start the boiler; use a primary room for an immediate remote demand. No EMS control changes are made.

There is now a **Work Return Preheat Status** diagnostic sensor, as well as `work_return_preheat_status` in each room's Heating Reason attributes. The sensor reports `active` or the first reason preheating is blocked:

- `schedule_disabled`, `workday_unavailable`, `not_workday`
- `holiday_at_home`, `holiday_active`, `house_present`
- `away_mode_enabled`, `summer_heating_off`
- `before_preheat_window`, `after_return_time`

It exposes both raw and effective house occupancy, the calculated preheating lead, its source, and the configured weekday evening time. This distinguishes wrong occupancy/holiday/Workday states from a schedule timing issue. The v0.7.10 restart fix and v0.7.8 guest-room exclusions remain in place.

**Install:** Update to v0.7.11 through HACS and restart Home Assistant. To warm the house remotely, set a higher temperature on a **HeatFlow Heating** climate entity in a primary room; verify **Heating Demand** and **Boiler Heating Relay** after the relay's configured minimum-off interval. Avoid manually toggling the underlying boiler relay while HeatFlow is running.

---

# HeatFlow v0.7.10 — work-return preheating resumes after a restart

Fixes a restart-related occupancy bug. HeatFlow's normal absence grace period (default **10 minutes**) is intended to debounce a **new** departure from the house. Previously, the first evaluation after a Home Assistant restart treated an already-absent household as though everybody had just left, keeping the effective house state "occupied" for another ten minutes.

That could suppress work-return preheating throughout the beginning of its window and produce `unoccupied setback satisfied` in room Heating Reason entities instead of `work_return_preheat`.

- **Startup with house already empty:** treat the current raw house-occupancy state as authoritative immediately; the work-return preheat window is evaluated on the first control tick.
- **Normal departure after HeatFlow has observed the house occupied:** retain the configured absence delay, avoiding heating-control changes on brief presence sensor fluctuations.
- **Returning home:** effective occupancy changes to present immediately and resets the absence grace timer.
- **Diagnostics:** room Heating Reason attributes include `house_occupancy_raw`, `house_occupancy_effective`, and `house_absence_grace_active` so the distinction is visible.
- **Safety and exclusions:** guest-bedroom work/holiday-return rules from v0.7.8, per-room evening preheating, morning preheating, boiler anti-cycling, window sensors, hot water and monitor-only EMS remain unchanged.

When no reliable house-occupancy entity is configured, the pre-existing behaviour of assuming the household is present still applies. If an occupancy sensor reports an invalid or missing state on startup, check its availability; this fix does not establish true human presence from an unavailable sensor.

**Upgrade:** Update v0.7.10 through HACS, restart Home Assistant and check a bedroom's Heating Reason attributes. When the home is already empty during the configured work-return window, `house_occupancy_raw` and `house_occupancy_effective` should both be `false`, and `work_return_preheating` should be `true` (assuming the schedule, Workday and Away/Summer/Holiday conditions permit it).

---

# HeatFlow v0.7.9 — fix startup-unavailable Heating Reason entities

This release fixes a startup-order regression introduced in v0.7.8. Home Assistant can read Heating Reason sensor attributes **before** HeatFlow completes its first control evaluation. The newly exposed `work_return_preheating` field was not initialised in the controller constructor and could raise `AttributeError` while Home Assistant was registering entities.

- Initialise `work_preheating` to `False` in the controller constructor, before any platform is forwarded or entity is registered.
- Make the diagnostic attribute defensive, so an unavailable or outdated controller property will not break the entire entity's state.
- Add a specific startup regression test that loads the Heating Reason sensor with isolated HA stubs, accesses its `native_value` and `extra_state_attributes` **before the first evaluation**, and repeats after the first control evaluation.
- Retain the v0.7.8 guest-bedroom exclusion during work-return preheating; all room schedules, boiler relays, DHW and monitor-only EMS behaviour remain unchanged.

**Upgrade:** Update the integration to v0.7.9 through HACS, then restart Home Assistant. Check that each room's Heating Reason sensor is available and that `work_return_preheating` is `false` until work-return preheating starts. If the entire integration still fails to load, review the Home Assistant log for the earliest `radiator_orchestrator` exception.

---

# HeatFlow v0.7.8 — guest bedrooms excluded from work-return preheating

This release corrects a regression in work-return preheating: **rooms marked as guest bedrooms no longer receive the scheduled heating target merely because HeatFlow is preparing for the household's return from work**.

- HeatFlow uses the same **Guest bedrooms: return preheating** list for work return and holiday return. In either case, a selected guest bedroom preheats **only when its own occupancy helper/sensor is ON**; missing, unavailable and OFF signals fail closed. No new guest-room configuration is required.
- **Ordinary bedrooms, living spaces and bathrooms are not occupancy-gated** during return preheating. They continue to warm even while the house is empty.
- A **bathroom linked only to unused guest bedrooms** is held at the normal empty-house frost target; one qualifying normal or occupied guest bedroom is sufficient to allow linked-bathroom return preheat.
- Excluded guest rooms keep the usual **empty-house frost target** during the work-return preheat window. This does not change the ordinary occupied-house setback after somebody returns home, or the separately configured evening bedroom warm-up.
- The adaptive work-return lead time also ignores unoccupied guest bedrooms. An unused cold guest room cannot cause the heating for the rest of the house to start too early.
- **Room Heating Reason** shows `work_return_preheating` and `work_return_authorisation`, with explicit `work_return_guest_unoccupied`, `work_return_guest_occupancy_unavailable`, and `work_return_linked_guest_bedrooms_unoccupied` target reasons.
- CH/DHW relay protections, holiday return, overnight setback, morning/evening bedroom warming and monitor-only EMS are unchanged.

The internal Home Assistant integration domain remains `radiator_orchestrator`. Update via HACS and restart Home Assistant. Review the existing list under **Configure → Guest bedrooms: return preheating**.

---

# HeatFlow v0.7.7 — evening bedroom preheating

HeatFlow has optional per-bedroom evening preheating. Go to **HeatFlow → Configure → Evening bedroom preheating**, select a bedroom and enable it. It is **disabled by default** for existing configurations. The existing `bedroom_target` helper still sets the desired temperature; no new temperature helper is required.

- **Warm by**: pick the local time when the bedroom should be comfortable (default **20:00**).
- **Adaptive advance**: base **90 minutes** with **up to 240 minutes** total, adjusted for outdoor conditions or validated learned room warming rates. The heating window starts before the selected time, then maintains the target until the configured weekday/weekend bedtime. Normal overnight setback starts at bedtime.
- **Normal bedrooms**: preheat when the *house* is occupied, even when the bedroom's own motion sensor is off. This fixes the evening `room_unoccupied_setback` preventing warming in advance.
- **Guest bedrooms**: mark rooms in **Holiday return: guest bedrooms** as before. When evening warm-up is enabled for a marked guest bedroom, occupancy **must be ON** by default, ideally via an `input_boolean` indicating whether the guest room is in use. An unavailable or missing occupancy sensor fails safely to no preheat. You can explicitly disable this requirement per guest bedroom if desired.
- **Independent boiler call**: enabling **May request boiler** permits an opted-in bedroom to request the boiler during the evening window even if its usual room setting is secondary. It defaults on for *selected evening preheating*, but does not change normal scheduling.
- **Safety**: window-open protection, house-absent setback, Away, Summer Off and holiday modes are preserved. Holiday-return preheating retains priority. The evening feature does not affect hot-water controls or EMS.
- **Diagnostics**: the Bedroom Heating Reason sensor now shows `evening_preheat_enabled`, `evening_ready_time`, `evening_preheat_status`, `evening_preheat_trigger`, `evening_preheat_lead_minutes`, `evening_preheat_calculation`, `evening_can_start_boiler` and `evening_guest_occupancy_required`. Heating history records evening status transitions.

This requires heating scheduling enabled. Before enabling evening warm-up, check that your configured bedroom target and weekday/weekend bedtimes match the intended comfort window.

---

# HeatFlow v0.7.6 — EMS number and select entities

EMS monitoring now accepts Home Assistant `sensor`, `binary_sensor`, `switch`, `number`, `select`, `input_number`, `input_select` and `input_boolean` sources. This fixes the EMS configuration dropdowns not showing editable-number and select entities.

- Choose your `number` entities for selected flow temperature and other numeric measurements. **HeatFlow reads their state only; it never adjusts the EMS value.**
- Choose a `select` entity for a numeric field only if its current state is actually numeric. Otherwise the reading is shown as unavailable, not guessed.
- Two new optional read-only fields are provided for **Heating pump mode** and **DHW Comfort/ECO mode**. These accept categorical states such as `prop.high`, `prop.low`, `Hot` or `Eco` and show them in separate diagnostic text sensors. Previously observed inconsistencies with the Highflow's physical ECO setting still apply.
- The **EMS Monitoring Status** sensor includes `raw_source_states` as well as interpreted `current_values`, so unsupported states can be diagnosed without confusing them with valid off/zero readings.
- Gas, pump-running, fan and DHW status retain strict boolean interpretation. A mode such as `prop.high` **does not** establish that a pump is running.
- Updating preserves previous EMS mappings, heating-room settings and switch controls. The EMS integration remains **monitor-only**.

After updating through HACS and restarting Home Assistant, open **HeatFlow → Configure → EMS-ESP monitoring (read-only)** and choose your number/select sources. All new fields are optional.

---

# HeatFlow v0.7.5 — optional EMS-ESP monitoring (read-only)

HeatFlow can now observe the existing **EMS-ESP entities in Home Assistant** without altering how the boiler is controlled. The feature defaults to **off**, does not install or configure EMS-ESP, and never sends EMS commands or changes the CH/DHW relay logic.

### Setup

1. In **Settings → Devices & services → HeatFlow → Configure**, open **EMS-ESP monitoring (read-only)**.
2. Enable EMS monitoring, then select whichever of your existing entities are available. All individual mappings are optional. For your Greenstar Highflow, the most useful initial selections are **Current Flow Temperature**, **Burner Current Power / Modulation**, **Gas**, **Fan**, **Heating Pump**, and **DHW 3-way valve**. Map hot-water temperature if EMS-ESP exposes a reliable numeric value.
3. Save. HeatFlow reloads the integration and tracks those sources on change and on its minute timer.
4. In **HeatFlow Controller**, look for **EMS Monitoring Status**, the numeric measurements you mapped, and the boolean EMS diagnostic entities. The **Diagnostic History** sensor records observed status transitions; the recent-events attribute contains the last ten events.

### What it does and does not do

- **Monitors:** actual flow temperature, optional return temperature, selected flow temperature, heating temperature setting, burner modulation, optional DHW temperature, gas/burner state, fan, heating pump, DHW valve, optional dedicated DHW charging state.
- **Observes burner activity:** session-only approximate burner starts, firing duration and accumulated time; values reset when HeatFlow is reloaded. The timing resolution is limited by incoming EMS-ESP entity updates and the controller's periodic evaluation.
- **Separates DHW valve position from charging:** a 3-way valve indicating DHW is **not** definitive evidence that the store is being charged. Only map *DHW charging* when you have a separate suitable source.
- **Handles unavailable data:** missing, unknown, invalid or out-of-range inputs become unavailable rather than defaulting to off. Partial gateway outages are displayed as **partial** or **sources_unavailable**.
- **Never writes EMS:** no direct selected-flow, burner, pump, comfort/ECO, one-time charge, or other EMS commands are issued. The existing heating and hot-water switches remain authoritative; a failed EMS gateway cannot alter heating demand.
- **Logs changes, not raw telemetry:** boolean transitions are written to bounded diagnostic history. Continuous numeric readings can use Home Assistant's Recorder/History; HeatFlow deliberately does not add a diagnostic entry on every temperature update.

This is an experimental custom integration; read-only EMS diagnostics have local unit and isolated-controller tests, not live verification on your Greenstar Highflow.

---

# HeatFlow — Home Assistant heating and hot-water management

**Experimental custom integration, v0.7.4**. The integration domain remains `radiator_orchestrator` for compatibility with existing installations.

HeatFlow coordinates room temperature sensors, radiator TRVs, a central-heating demand switch and a separate domestic hot-water switch. Features include configurable primary/secondary room demand, occupancy and open-window detection, heating schedules, workday/bank-holiday profiles, holiday-return preheating, linked bathrooms, adaptive warm-up estimates, guest-bedroom rules and diagnostic event history.

> **Safety:** This is experimental software controlling heating plant. Test against Home Assistant helper switches before enabling physical boiler outputs. Retain the boiler’s built-in circulation, overheat, pressure and hot-water protections. Do not use this integration as a safety controller.

## Installation

Copy `custom_components/radiator_orchestrator/` into your Home Assistant configuration at:

```text
/config/custom_components/radiator_orchestrator/
```

Restart Home Assistant, then add/configure **HeatFlow** from **Settings → Devices & services**. When upgrading, preserve the directory name and your existing integration entry.

For HACS, add `https://github.com/markxroberts/radiator-orchestrator` as a **custom integration repository** and then install HeatFlow (subject to HACS validation and compatibility).

## Development

Run isolated controller tests with `python -m pytest -q`. These tests use Home Assistant stand-ins and are **not** comprehensive integration or hardware tests.

## Changes and configuration reference

# HeatFlow v0.7.4 — early occupied-room heating before scheduled rising

**Fix:** A room reporting occupied in the early morning could previously remain at the 8°C night-protection setpoint until the scheduled rising time. This particularly affected the kitchen on weekends, even if a bedroom had already started its own morning preheating.

HeatFlow now permits a room's **confirmed `on` occupancy sensor** to enable its *morning comfort target* during a configurable early-morning period preceding the scheduled rising time. This is a **per-room occupancy trigger**, not a blanket rescheduling of every room. It operates independently of the selected-room morning preheat feature.

- Default earliest activation is **04:00**, and the window ends at the normal weekday or weekend rising time (or the enabled early-start time). Only after this earliest time does occupied-room heating take precedence over night setback. This avoids switching the boiler on from late-night kitchen activity after bedtime.
- The earliest time can be overridden with an existing time-only `input_datetime` under **Configure → Heating schedule and targets → Earliest occupancy-triggered morning heating**.
- **Living rooms and bathrooms** default to allowing early occupancy heating; **bedrooms** default to not allowing it (because their occupancy helpers may remain on while somebody is asleep). Edit any room to change **Heat when occupied before rising time (morning only)**. The room must have an occupancy sensor configured and showing `on`.
- **Primary rooms** may request the boiler as usual. **Secondary rooms** only warm when another room has called for boiler heat; the room's Heating Reason sensor identifies that distinction.
- Summer disable, holiday Away, open window, sensor failures, boiler minimum on/off times, and room HVAC Off continue to apply.
- The room's Heating Reason attributes include `room_occupancy_sensor_state`, `early_occupancy_window_active`, `early_occupancy_heating_enabled`, and the `early_occupied_morning` target reason when the exception is active.

**Upgrade:** Copy `radiator_orchestrator/*` into `/config/custom_components/radiator_orchestrator/` and restart Home Assistant. Do not rename the integration directory or delete the integration; existing configuration is preserved.

**Validation:** 64 isolated tests passed, including Saturday 06:35 with a kitchen occupied before 08:00, the 21°C input-number target, occupied/unoccupied transitions, late-night protection, bedroom defaults, primary/secondary heating and holiday/window restrictions. This is *not* an end-to-end Home Assistant or physical-boiler validation; inspect the room Heating Reason sensor and outputs after restarting.

---

# HeatFlow v0.7.3 — holiday-return guest bedrooms and temporary thermostat overrides

This version corrects the holiday-return occupancy rule: **most rooms preheat even while the house is empty**. Only bedrooms explicitly selected as *guest bedrooms* need an active room occupancy helper in order to warm during holiday-return preparation and the configurable arrival hold period. When a bathroom is linked to bedrooms, it preheats if **any linked bedroom qualifies**. A bathroom linked exclusively to guest bedrooms that are not in use remains at the holiday minimum temperature. Unlinked bathrooms, ordinary bedrooms and living spaces are not occupancy-gated during holiday return. All window-open, room-off, boiler cycling and summer checks remain in place.

**To set it up:** open **Settings → Devices & services → HeatFlow → Configure → Holiday return: guest bedrooms**. Select only the guest bedrooms. Use an `input_boolean` occupancy helper per guest room if possible: PIR motion sensors are not reliable indicators that a bedroom is in use while somebody sleeps. Without an available occupancy entity or if it is `off`, the selected guest bedroom cannot preheat. If no guest bedrooms are selected, existing behaviour is unchanged.

The **Holiday Return Heating Reason** sensor now reports guest bedrooms requiring occupancy and rooms withheld from return preheating. Each room's **Heating Reason** includes `holiday_return_authorisation` and whether it is flagged as a guest bedroom. Note that a bathroom with both normal and guest bedroom links can preheat when the normal bedroom qualifies.

**Temporary climate setpoint:** with automatic scheduling enabled, changing a room's HeatFlow climate setpoint makes a temporary override and does not alter your existing `input_number` schedule helpers or saved manual room target. It ends on the **next valid ON/OFF occupancy state transition** for that room, or at its scheduled bedtime, whichever comes first. Unknown/unavailable occupancy states do not cancel it. When scheduling is disabled, changing the climate setpoint retains the previous persistent behaviour. The climate attributes and room reason sensor expose the override state. A temporary setpoint never overrides window-open, summer mode, room-off or an unused guest-bedroom holiday-return restriction. Temporary overrides are held only in controller memory, so a Home Assistant restart also ends them.

**Upgrade:** copy the contents of the `radiator_orchestrator` directory over `/config/custom_components/radiator_orchestrator/`, then restart Home Assistant. The integration domain stays unchanged, so existing configuration is retained. As with previous releases, this is experimental boiler-control software: validate with output helpers before connecting a physical boiler relay.

**Verification:** 53 isolated controller tests and Python compilation pass. These are not live Home Assistant/hardware tests.

---

# HeatFlow v0.7.2 — daytime occupancy and holiday-return corrections

This experimental custom integration manages Home Assistant radiator TRVs, space-heating boiler demand and separately controlled domestic hot water. Its integration **domain remains `radiator_orchestrator`** for compatibility with the existing installation.


## Fixed in v0.7.2

### Room demand versus displayed temperature

On **weekday daytime**, v0.7.1 incorrectly chose the *unoccupied* living-room target before checking the room's occupancy. As a result, an occupied kitchen at **19.2°C** could be reported as "target satisfied" even though the manually configured temperature shown by its climate card was **21°C**. This is fixed: during weekday daytime an **occupied** living space uses the `evening_target` helper (21°C by default); an **unoccupied** room can still take its individual `unoccupied_target` setback. If the whole house is absent, the frost/away restrictions still take precedence (except an active return preheat window).

A climate entity with *automatic scheduling enabled* now displays the **effective target actually used by HeatFlow**, not its potentially misleading unscheduled manual temperature. The configured manual target is retained in attributes. **Scheduled input_number helpers still control the schedule**; changing a room's climate temperature while scheduling is enabled changes its fallback manual setting, not the central scheduled profile. This is a known limitation pending a proper per-room manual override mechanism.

Room Heating Reason adds `configured_manual_target_c`, `effective_target_c`, and `error_to_effective_target_c`. It no longer calls an unsatisfied effective target "satisfied" and records target changes in the diagnostic event history.

### Holiday return

A holiday return is now a distinct **comfort-heating period** rather than inheriting the daytime/night temperature setback. The holiday detector (`holiday_enable`) **must be on** and `holiday_return` must contain a valid future **date and time**. HeatFlow computes the lead time using outdoor temperature or available learning. During the lead period it ignores room PIR inactivity, empty-house setback, and the separate Away toggle; it uses the proper living/bedroom/bathroom comfort targets. A room whose climate is deliberately switched off, or whose window is open, remains inhibited. Summer-off disables comfort preheating.

The new **Holiday return hold minutes** option (default **120 minutes**) maintains the comfort mode for a limited period after the scheduled arrival, *while the holiday detector remains on*. If the detector is automatically turned off at the return time, the normal house-occupancy rules resume; room occupancy should then maintain heating. The hold is bounded to avoid unlimited heat in an empty house.

New diagnostic entities **Holiday Return Heating Reason**, **Holiday Return Preheating**, and **Holiday Return Comfort Hold** distinguish missing return dates, holiday-detector disabled, summer mode, warming-before-return, and holding-for-arrival. They also list demanding rooms and primary rooms capable of starting the boiler.

**What to check before the next holiday:** confirm both the holiday detector and the date-and-time helper are selected; leave the detector on during the predicted preheat period; verify the Summer Heating Off toggle is off; and check the new reason sensor shows `preheating before return` before the return time. If the boiler is already running, check room temperatures. Actual heat still depends on the relay, valve response, and boiler safety limits.

**Testing:** 48 isolated/controller tests pass, including the user's kitchen scenario at 19.2°C/21°C, weekday and Sunday lunchtime holiday returns, preheating with the Away switch on, house absence, the October 2026 UK DST transition, window-open, summer-off and the limited return hold. No live Home Assistant or boiler test has been performed.

---

## New in v0.7.1: select rooms for morning warming

Open **Settings → Devices & services → HeatFlow → Configure → Morning preheating by room**. Select any radiator-equipped **bedroom, living room or bathroom** (hot-water-only rooms are deliberately excluded). Enable *Preheat this room before rising*. Repeat for each room you want warm in the morning. Existing room settings remain unchanged unless you opt in.

For a selected room with an occupancy entity of the form **`input_boolean.*`**, morning preparation is **explicitly controlled by that input boolean**:

- `on` — this room is eligible to warm in its morning preheat/hold window, provided the house is occupied and heating isn't blocked by holiday/away, summer mode, open window or unavailable room temperature.
- `off` or `unavailable` — no morning preheat for this room, **even if house presence is on**. The generic house-presence fallback cannot override it.
- **`binary_sensor.*`** (for example a PIR) — an `on` sensor authorises warming; when off, house occupancy may still authorise it if *Allow house-presence fallback* is enabled. This avoids requiring sleeping occupants to move.

Your existing `input_number` morning temperature helpers remain the targets: **bedroom target** for bedrooms, **living-room morning target** for living rooms and **bathroom morning target** for bathrooms. The Workday sensor (including configured UK bank holidays) and early-start/weekend `input_datetime` helpers determine rising time. The starting lead uses the configured per-room baseline plus outdoor compensation, or that room's learned rate after enough observations.

You can separately allow each room to **start the boiler during morning warm-up**. Leave that option off if the room should merely take advantage of heating demanded by another primary room. The room's normal *May request boiler heat* setting continues to apply. HeatFlow also adds **Morning Room Preheating** as a binary sensor, separate from the existing general work-return/holiday preheat indicator.

For **linked bathrooms**, the earlier multiple-bedroom feature is preserved. A linked bedroom whose occupancy is an `input_boolean` also acts as an explicit trigger: the bathroom's generic house-presence fallback is not used if any linked bedroom has an `input_boolean` configured. A shared bathroom can still preheat when *any* of its linked bedrooms reports occupied. Bathroom hot-water demand remains controlled independently by the bathroom's own occupancy and the house-level DHW setting.

Each room's **Heating Reason** sensor now exposes `morning_preheat_enabled`, `morning_preheat_trigger`, `morning_preheat_status`, `morning_preheat_lead_minutes` and `morning_preheat_calculation`, in addition to the existing linked-bathroom diagnostics. Room morning preparation is disabled unless the automatic schedule is enabled.

### Per-room morning options

| Setting | Default | Meaning |
|---|---:|---|
| Preheat this room before rising | Off | Opt into individual morning warm-up |
| May start boiler during morning warm-up | Off | Allow independent boiler demand in the morning window |
| House-presence fallback for binary/motion sensors | On | Does **not** override an `input_boolean` that is off |
| Base advance warming time | 45 min | Used when learning hasn't enough valid observations |
| Maximum advance warming time | 180 min | Prevents excessive preheating |
| Extra minutes per °C below reference | 3 | Outdoor-temperature allowance |
| Keep warm after rising | 90 min | Hold morning comfort target beyond scheduled rising |

## What's new

- **One bathroom → multiple bedrooms:** link any number of existing *bedroom* room configurations to one bathroom. **Any** qualifying linked bedroom can influence its bathroom; all bedroom links are optional.
- **Morning preparation:** optional bathroom heating before the existing weekday/weekend/Workday rising time. House presence can authorise morning preparation even when bedroom PIR sensors detect no movement while people sleep. Set *Warm bathroom before scheduled rising time* and *Bathroom may start boiler during morning warm-up* to allow a secondary bathroom to trigger heating in that period.
- **Variable lead time:** starts with a configurable base (45 min) and outdoor-temperature allowance (3 extra min/°C below the house preheat reference, default 15°C; capped at 180 min). If at least three valid warming observations exist close to the present outside temperature, a learned bathroom warming rate can be used instead. These are estimates and may need tuning.
- **Morning hold:** keeps the bathroom at its morning target after rising (default 90 min) while heating remains authorised by house presence or linked bedroom occupancy.
- **Opportunistic heating:** outside the nighttime/preheat period, a secondary bathroom can raise its target to the appropriate existing *scheduled bathroom target* while a linked bedroom **actually requests** boiler heat. It **does not start the boiler** unless the bathroom's existing Primary setting or the explicit morning-boiler override permits it.
- **Clear diagnostics:** a bathroom's *Heating Reason* entity now reports `linked morning preheat`, `linked morning hold`, `opportunistic linked bedroom`, `room occupied` or `room unoccupied setback` rather than only `requesting heat`. It also exposes linked bedrooms, which bedrooms are occupied or requesting heat, effective target, and whether the bathroom can start the boiler. Changes enter the persistent 300-event diagnostic history.

**Hot-water safety:** linked bedroom presence/preheating does **not** automatically trigger hot water. Only the bathroom's own occupancy entity can do that, when its *Room occupancy triggers hot water* and the separate house-level hot-water occupancy permission are enabled.

## Installation / upgrade

1. Back up Home Assistant and your current `/config/custom_components/radiator_orchestrator` directory.
2. Extract the archive and **copy the contents** of `radiator_orchestrator/` into that existing directory, replacing matching files.
3. Restart Home Assistant.
4. Go to **Settings → Devices & services → HeatFlow → Configure → Link bathrooms to bedrooms**.
5. Select a bathroom and then select **one or several bedrooms**. Configure preheating and the other options. Repeat for another bathroom if needed.
6. Confirm that **Heating schedule and targets → Enable automatic schedule** is on; pre-rise warming uses the existing weekday/weekend/Workday and `input_datetime` settings. The outdoor temperature sensor is selected under House occupancy.

Existing radiator, occupancy, PID, boiler, holiday, and hot-water configuration should remain intact. Linked morning preheating is **disabled for existing rooms by default** until explicitly configured. *Opportunistic linked heating* defaults on when links are first added, but does nothing until a bedroom is linked. Room editing and renaming preserve existing bedroom links.

### Linked-bathroom options

| Option | Default | Meaning |
|---|---:|---|
| Linked bedrooms | none | Multi-select, any number of bedrooms |
| Warm bathroom before scheduled rising | Off | Start before rise using outdoor/learned timing |
| Bathroom may start boiler during morning warm-up | Off | Temporary primary status for the preheat & morning hold window |
| Warm while a linked bedroom calls for heat | On | Secondary/opportunistic heat (only when bedroom demand exists) |
| Use house presence if bedroom motion off | On | Avoid requiring PIR motion from sleeping occupants |
| Base lead | 45 min | Minimum starting estimate if not learned, adjusted for outdoor temperature |
| Maximum lead | 180 min | Upper cap of estimated start time |
| Extra min/°C below reference | 3 | Outdoor compensation coefficient |
| Morning hold after rising | 90 min | Post-rise scheduled bathroom comfort window |

### Recommended example

For **Main en suite**, link **Main bedroom**. Enable morning preparation, independent boiler demand in morning, and house-presence fallback.

For a **shared bathroom**, link **Bedroom 2** and **Bedroom 3**. The same rules apply: either bedroom qualifies and house occupancy optionally provides the morning fallback.

## Troubleshooting: a cold bathroom at rising

Check **Developer Tools → States → `Bathroom heating reason`** and inspect the following attributes:

- `target_reason`: *why* HeatFlow chose the target (`room_unoccupied_setback` is the typical old behaviour)
- `demand_reason`: why the room is requesting heat or satisfied
- `schedule_phase` and `effective_target_c`
- `linked_bedrooms_occupied` and `linked_bedrooms_calling_heat`
- `can_start_boiler_now`, `boiler_requested` and `boiler_relay_on`
- `linked_morning_preheat_minutes` and `linked_preheat_calculation`

If the boiler has recently been switched off, anti-short-cycle minimum-off timing may delay actual boiler activation even when the bathroom is requesting heat. TRV commands may be rate limited to one per minute. Investigate missing/unavailable room sensors or windows stuck open before changing targets.

## Safety and limitations

This is an **experimental release**, not a verified boiler-control safety system. Test using `input_boolean` output helpers or other non-energising outputs before relying on live boiler switches. The boiler's own flow/pump protection, high-limit thermostat, safety interlocks and hot-water thermostatic controls remain essential. Ensure adequate water circulation if all TRVs close. The holiday return comfort window intentionally overrides the holiday/Away setback, but must not defeat a room-off setting, window-open inhibition or summer-off comfort restriction.

Rising-day selection follows the current state of the existing HA Workday binary sensor; bank holiday behaviour depends on its configuration. For unusual rising times close to midnight, verify the schedule manually. The learning model is an initial estimate, not a guarantee of reaching target by the requested time. House presence fallback must be configured sensibly: if **no house-presence entities are supplied**, the legacy controller assumes the house is occupied, so scheduled preheating can still occur when the house is actually empty.

## Tests

48 local automated tests cover the pure timing logic and simulated controller behaviour (including multi-bedroom linking, room occupancy trigger diagnosis, scheduled preheating, window-open, independent DHW, summer/away, the Workday sensor and opportunistic heating). All passed, including explicit input_boolean off/on gating for morning preheat. This code has **not** been tested inside a live Home Assistant instance or with physical boiler/TRV hardware.

To run the provided isolated tests on a machine with Python and `pytest` / `pytest-asyncio` installed:

```bash
python -m pytest -q tests
```

Home Assistant itself is not required for these stand-in tests.
