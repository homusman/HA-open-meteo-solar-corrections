# Solar Forecast Corrections v0.1.0

First HACS release for short-term solar forecast correction from each unit's own measured production.

- Separate unit configuration, evidence, sensors and persistence. No shared weather-bias learner or fallback to another inverter's readings.
- Configurable downward/upward smoothing, correction fade, evidence expiry, limits, freshness, coverage and timestamp alignment.
- Optional curtailment/fault inhibit, persistent correction bypass and learning pause.
- Normalized original/corrected kW forecasts for HAEO, with status, current multiplier, numerical diagnostics and forecast-horizon energy.
- No network API calls or inverter/battery writes. Forecast arrays are excluded from Recorder attributes; diagnostic downloads omit input identities.
- Tested release workflow covers numerical behaviour, Home Assistant lifecycle, HACS/hassfest validation and reproducible packaging.

Read the [installation and tuning guide](https://github.com/homusman/HA-open-meteo-solar-corrections#readme) before changing HAEO's input. Add today/tomorrow/later-day forecast sensors to cover your chosen horizon. Configure the Solis learning inhibit if MPPT suppression or curtailment is present: low measured output alone cannot identify clouds.

This version improves short-term input responsiveness; daily-energy uncertainty and cloud-motion prediction remain future work. No production installation or hardware commands were performed during development.
