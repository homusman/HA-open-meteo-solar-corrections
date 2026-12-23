# Solar Forecast Corrections v0.2.0

- Correction multiplier now declares numeric measurement statistics. Its value is the applied current output/raw ratio, with separate daily and residual short-term factors in attributes.
- Renames the existing energy sensor to **Corrected forecast horizon energy**, clarifying that it sums the rolling configured horizon (48 hours by default).
- Adds calendar-day **Corrected energy today / tomorrow / in N days** sensors for supplied forecast dates. Today uses measured actual energy plus corrected remaining energy when configured; otherwise the forecast-only basis is explicit. Unknown days are unavailable.
- Adds optional per-unit production energy counters, historical forecast-today inputs, read-only Recorder backfill and bounded raw early-day forecast snapshots.
- Adds opt-in daily bias calibration based on comparable completed-day pairs, with recency weighting, a neutral prior, configurable bounds and minimum support. Sunny and cloudy-like daily energy regimes are compared locally, rather than applying one global average bias.
- Same-day, next-day and later forecast leads learn separately. Historical Today readings cannot reconstruct old Tomorrow forecasts, so later models warm up from new raw snapshots.
- Short-term learning evaluates the daily-calibrated baseline to avoid double-discounting. Its short projection window remains separate from multi-day calibration.
- Adds daily multiplier and calibration diagnostics with correlation, sample counts, history availability and guard exclusions.

Daily correction starts **off**. Open Configure, select this unit's production energy counter and counter type, review the inferred/explicit original forecast-today source and history units, then enable daily calibration. Keep the curtailment/fault inhibit configured where appropriate. Complete Recorder hourly sum coverage and early forecast history are required for backfill; missing data is never trained as zero.

See [the daily-calibration setup guide](https://github.com/homusman/HA-open-meteo-solar-corrections#daily-energy-calibration-v02). No production configuration or inverter commands are applied automatically.
