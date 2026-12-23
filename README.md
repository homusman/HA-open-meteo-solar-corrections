# Solar Forecast Corrections

**A read-only Home Assistant integration that corrects each solar unit's forecast using that unit's own measured production.** A sustained cloudy-day shortfall gradually reduces the upcoming forecast so HAEO can redistribute battery energy. Brief changes have less influence, and the correction fades back to the original weather forecast further ahead.

Each unit is a separate integration entry and device: Goodwe learns from Goodwe, Solis learns from Solis. There is no cross-unit fallback, shared learned multiplier, charger control, battery dispatch or inverter register writing.

## Install through HACS

1. In HACS, open **Custom repositories** and add `https://github.com/homusman/HA-open-meteo-solar-corrections`, category **Integration**.
2. Download **Solar Forecast Corrections** and restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Solar Forecast Corrections**.
4. Add one entry for each solar unit. Select its original forecast sensors, its measured production power sensor, and an optional learning-inhibit entity.
5. Review the correction settings. Inputs can be staged while unavailable; the device shows a waiting/degraded status until usable data arrives.

Requires Home Assistant 2026.1.1 or newer. Release checks cover 2026.1.1 and 2026.12.0. For manual installation, unzip the release archive into `/config/custom_components/solar_forecast_corrections/`, then restart HA. The archive contents belong directly inside that directory.

## Select the right inputs

- For **Open-Meteo**, choose the unit's daily energy forecast sensors that expose a `watts` attribute: today, tomorrow and later days as needed. Their energy state is not used; the power forecast in their attributes is. Do not select the “power now” sensor if it has no forecast attribute.
- Supply enough days to cover the configured horizon from **now**, and set this at least as long as HAEO's horizon (default 48 hours). A 24-hour horizon generally needs today and tomorrow. A 48-hour horizon generally needs today, tomorrow and day two. Missing days and large gaps make the output unavailable; unknown future solar is never silently replaced with zero.
- The **production sensor** must be gross solar production for the same unit, in W or kW. Do not use grid export, household load, battery power, or hybrid inverter AC output that includes battery discharge. Match the forecast's physical measurement basis and upstream efficiency settings.
- Open-Meteo `watts` timestamps use a configurable **+15-minute offset** by default, matching the HAEO Homusman Open-Meteo adapter. Set it to 0 when your upstream version already labels the actual instant. Generic `{forecast: [{time, value}]}` power inputs must use offset-aware timestamps and linear interpolation; those points are not shifted.
- Each physical production sensor can have one entry. Use **Reconfigure** to change inputs and **Configure** to tune parameters. Entity registry identities keep registered input renames working.

## Curtailment and fault protection

Actual production alone cannot tell a cloud from an inverter that has deliberately stopped MPPT. Bind an optional binary sensor, switch or input boolean that is **ON while learning should be blocked**: curtailment, PV shutdown, an inverter fault, or invalid production telemetry. An unknown/unavailable guard also blocks learning. Each guard belongs to its own unit.

When blocked, no new low-production evidence is learned; any existing correction fades away over its evidence-expiry period. The other unit continues independently. Without a guard, a valid measured zero during a nonzero forecast is treated as real underproduction. Until a known MPPT/control issue is resolved, turn that unit's **Correction enabled** switch off or configure its guard. The integration cannot repair an inverter control fault.

## Entities and HAEO setup

| Entity | Purpose |
| --- | --- |
| **Corrected solar forecast** | Main kW sensor with a normalized `forecast` attribute for HAEO |
| **Original solar forecast** | Same normalized times, upstream values, for comparison |
| **Correction multiplier** | Applied current multiplier (daily × residual short-term, including output cap); numeric measurement statistics |
| **Correction status** | Learning, warm-up, low solar, inhibited or unavailable reason |
| **Corrected forecast horizon energy** | Integral from now over the configured rolling horizon (48 h by default), not one calendar day |
| **Corrected energy today / tomorrow / in N days** | Calendar-day energy for each supplied day; Today uses actual-plus-remaining when configured |
| **Daily energy multiplier / Daily calibration** | Applied daily factor, comparable sample counts, lead-day model status and forecast/actual correlation |
| **Daily correction enabled** | Opt-in application of completed-day calibration; defaults off |
| **Correction enabled** | Persistent bypass: off publishes the original forecast exactly |
| **Learning enabled** | Persistent pause: off stops new learning and lets saved evidence expire |

In HAEO, change **each solar element's forecast input** to that unit's **Corrected solar forecast**. Keep the original weather integration installed. The new output is already in HAEO's linear forecast format and kW units, so no additional Open-Meteo time offset or unit conversion should be added. The original normalized forecast can be selected as a graph reference where your card supports it.

This is an input correction, so HAEO's optimiser and retained-plan feasibility evaluation can see the updated production forecast. HAEO's acceptance thresholds and dispatch policy remain separate: a corrected forecast does not itself guarantee that a new plan will be accepted.

## Correction settings

| Setting | Default | Meaning |
| --- | --- | --- |
| Shortfall learning time | 10 min | Time constant for a lower actual/forecast ratio. About 63% of a sustained change is learned in one time constant. |
| Recovery learning time | 30 min | Slower learning toward a higher ratio, reducing reactions to brief sunny breaks. |
| Correction horizon | 3 h | Full correction now, fading linearly to none at this lead time. |
| Evidence expiry | 60 min | After valid learning stops, the multiplier fades back to 1 within this period. |
| Minimum forecast for learning | 0.2 kW | Avoids unstable ratios near darkness or tiny forecasts. |
| Small-difference deadband | 0.1 kW | Treats smaller discrepancies as neutral evidence. |
| Lowest / highest learned multiplier | 0.05 / 1.25 | Bounds the learned ratio. Set highest to 1 to allow reductions only. |
| Maximum corrected output | 0 (off) | Optional physical kW cap while correction is enabled. |
| Required forecast coverage | 48 h | Output horizon; source sensors must cover it in full. |
| Maximum production reading age | 5 min | Stale measured power stops learning, rather than becoming zero. |
| Maximum forecast report age | 120 min | Stale source entities make forecasts unavailable. This checks HA report age, not weather-model issue time. |
| Longest continuous evidence gap | 5 min | No learning is inferred across a longer gap or a restart. |
| Largest forecast point gap | 90 min | Rejects holes in the combined source forecast. |
| Open-Meteo timestamp offset | +15 min | Applied only to upstream `watts` keys. |

Example: expected production is 2 kW and actual stays at 0.6 kW. Their ratio is 0.3. With the default shortfall time constant and minute updates, the learned multiplier is roughly 0.56 after 10 minutes and 0.40 after 20 minutes, approaching 0.3 while the shortfall persists. This is deliberately gradual rather than replacing the forecast with every instantaneous reading.

## Limits, recovery and privacy

- Short-term correction addresses live mismatch. Optional daily calibration learns historical energy bias; it is not a probabilistic weather model, cloud-motion forecast or guarantee of an evening battery reserve. A clear patch now is not evidence that the whole day will be sunny.
- A valid zero is different from an unavailable reading. Blocked, missing, stale and low-light samples break the learning chain. New samples are never applied retroactively to an unobserved gap.
- Recent scalar bias is saved locally per entry. Restarts require fresh observations before learning resumes. Stale, future-dated or corrupt saved evidence is discarded. Changes to the inputs or numeric tuning reset the learned identity.
- Forecast arrays remain live for HAEO but are excluded from Recorder attributes. There are no unbounded archives, API keys, direct provider requests or actuator service calls. Daily learning keeps a bounded local record of raw forecast snapshots and completed-day energy. Diagnostic downloads contain tuning and numerical health, not entity names, source identifiers or full forecasts.
- To undo: turn **Correction enabled** off for a true original-forecast pass-through, or select the original input in HAEO. Before removing the integration, restore HAEO's original sources. Delete the unit's integration entry to remove its entities; remove its stored evidence only while HA is stopped if doing a manual full cleanup.

## Daily energy calibration (v0.2)

The rolling forecast contains all points up to the configured horizon, using the selected today/tomorrow/later-day inputs. **Short-term evidence affects only its projection window (3 hours by default)**; it does not scale the whole multi-day horizon. Daily calibration is a separate opt-in model trained on completed days.

Open **Configure** for each unit:

1. Select its **production energy counter**. It can be a daily-reset counter (resetting at local midnight) or a lifetime counter; choose the matching type. Its Recorder statistic must have energy `sum` data. Hourly data is required across the entire day; incomplete days are skipped rather than assigned zero production.
2. The original **forecast-today energy** sensor is inferred from the selected Open-Meteo input whose `watts` keys belong to today. You can override it explicitly. Do not use a corrected forecast, remaining-today forecast, hourly energy sensor, or another solar unit.
3. Historical imports read numeric Recorder state history, which may be limited to Recorder's retention period even when actual generation has long-term statistics. Choose the history unit explicitly if it differed from today's sensor unit. The default `source` assumes unchanged units throughout that imported history.
4. Enable **Apply daily energy calibration** when the inputs and historical pairs look coherent. It stays neutral until enough comparable days exist (default 5). You can collect raw snapshots before enabling application; global correction/learning controls still govern collection.

New raw snapshots use the first complete forecast available between local midnight and the configurable cutoff (default 04:00; choose before local sunrise). They are fixed once captured, so later revisions cannot replace the prediction being evaluated. Historical Today backfill uses the first recorded value in that same early window; missing early readings are not replaced with a late-day forecast.

Daily fitting compares days with similar **predicted daily energy**, weighted toward recent days. This is a practical proxy for separating lower-energy cloudy forecasts from high-energy sunny ones; it does not directly measure cloud cover. A neutral prior limits changes when evidence is scarce, and configurable minimum/maximum daily multipliers bound the result. Forecast/actual Pearson correlation and sample counts are exposed in **Daily calibration** attributes; correlation alone does not validate a forecast.

Each forecast lead learns separately: early same-day forecasts train Today; snapshots made one day ahead train Tomorrow; and so on. The existing Today history cannot honestly reconstruct what yesterday's Tomorrow forecast said. Later lead models therefore remain at 1 until sufficient new snapshots have completed. A few hours of live production never train an entire future-day multiplier.

The short-term learner compares actual power with the **daily-calibrated baseline**, preventing the same shortfall from being discounted twice. The applied **Correction multiplier** is the resulting current output/raw ratio; attributes also show the residual short-term and daily factors.

Daily energy sensors follow supplied calendar dates, independently of the rolling output's cutoff. With three Open-Meteo day inputs you normally get Today, Tomorrow and In 2 days. A generic source containing several days can expose several daily sensors too. Incomplete days are unavailable. Today is `measured production so far + corrected remaining production` when the energy input is usable; otherwise it is labelled `forecast_only`. Attributes include the date, basis, raw energy, remaining energy, actual energy and day length (including DST). These are forecasts, not cumulative Energy-dashboard counters.

Daily history is bounded to the chosen window (default 60 days, maximum 180). Curtailment/fault days and unknown historical guard coverage are excluded. Scalar short-term evidence and completed-day evidence are isolated per solar unit. Numeric tuning can be changed without rewriting past raw snapshots; changing sources or snapshot timing resets the affected daily evidence.

See [architecture and test matrix](docs/architecture.md), [operator runbook](docs/operator-runbook.md), and [release notes](docs/release-notes.md).


## Solar Daily Calibration card (v0.3)

Bundled with the integration and loaded automatically after a Home Assistant restart. Refresh the browser, edit a dashboard, **Add card → Solar Daily Calibration**, then select the unit's **Daily calibration** sensor in its visual editor. No extra HACS frontend repository or manual resource entry is needed. Use one card per unit, or switch units in the card.

```yaml
type: custom:solar-calibration-card
entity: sensor.your_unit_daily_calibration
title: Goodwe calibration evidence
```

The scatter plot uses fixed **raw forecast for Today** snapshots against the same day's completed production energy. X is predicted kWh; Y is observed kWh. The dashed diagonal is a perfect forecast. Orange points below it are overestimates; blue points above it are underestimates. Hover, tap, or keyboard-focus a point for its date, energies, signed error, ratio, snapshot timestamp and origin.

The card shows eligible-day count, Pearson correlation, mean signed error (actual minus predicted), and mean absolute error. The lower/middle/higher forecast-energy table splits the forecast range into equal thirds and reports average actual/predicted percentage plus its sample standard deviation in percentage points. Higher standard deviation means more scatter. Small groups are weak evidence; fewer than two days cannot give a sample standard deviation. Low forecast energy is a **cloudiness proxy**, affected by season and shading too, not a measured cloud classification.

All eligible Today pairs appear in the chart, including days outside the current model's similar-energy neighbourhood. The actual calibration also applies forecast similarity, age weighting, minimum support, neutral prior and bounds. Later forecast leads remain separate internally and are not mixed into this Today comparison.

Excluded paired days can be shown in grey. Incomplete days have no fabricated zero and are listed with their reason. The same shared eligibility rules feed the card and model. Today's unfinished production is excluded. Collection/backfill must have matching early raw forecast and complete production energy history; the card cannot reconstruct missing original forecasts. Daily calibration can remain off while you inspect collected evidence.

The bounded training rows are kept in the existing local archive and published only on the Daily calibration sensor. They are explicitly excluded from Recorder attributes, like forecast arrays, to avoid database growth and attribute-size warnings. The card makes no service calls or external network requests.
