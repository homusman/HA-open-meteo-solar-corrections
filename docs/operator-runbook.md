# Operator setup and recovery

1. Install the release through HACS and restart HA. Keep the existing weather forecasts and HAEO sources available for rollback.
2. Add one Solar Forecast Corrections entry per solar unit. Choose only that unit's forecast days and measured gross PV power. Confirm the forecast horizon is fully covered.
3. Configure a per-unit learning guard if curtailment or inverter faults can suppress production. If PV shutdown is suspected, leave correction off for that unit until the input is trustworthy.
4. Observe original/corrected forecasts, correction status, measured/expected kW and multiplier during ordinary operation. Initial learning starts neutral and needs a continuous pair of valid observations.
5. Select the matching corrected forecast in each HAEO solar element. Confirm source units and that the time curve aligns once; do not add another +15-minute shift.
6. Watch near-term plans and acceptance decisions. This integration changes the forecast only; it cannot force HAEO acceptance or restore an empty battery.

## Symptoms

| Symptom | Check |
| --- | --- |
| Forecast unavailable | Correction status, source availability/report age, missing tomorrow/later-day inputs, point gaps or conflicting sources |
| Factor stays at 1 | Warm-up, low solar threshold, deadband, manual learning switch, guard state, actual units/age |
| Unexpectedly low correction | Check curtailment/MPPT shutdown first; a valid measured zero is learned unless inhibited |
| Slow response | Shortfall time constant and learning gaps; do not compensate for unknown inverter faults by aggressive tuning |
| Sunrise/sunset timing looks shifted | Check the upstream watts timestamp convention and the configured Open-Meteo offset |
| HAEO still follows old plan | Inspect HAEO's acceptance gate/feasibility evaluation and selected source; correction cannot force a new acceptance |

## Independent bypass

Turn the unit's **Correction enabled** switch off. The output then exactly matches the normalized original forecast, including bypassing the optional corrected-output cap. If the integration itself cannot load, choose the original forecast directly in HAEO. Neither step writes to an inverter. Use the inverter/dispatch controller's independent controls for hardware faults.

Before uninstalling, restore original inputs in HAEO. An older release can be downloaded through HACS if needed. Numeric tuning and input changes invalidate prior learned evidence; expired/corrupt evidence is ignored and restarts warm up again. The local storage key is `solar_forecast_corrections.<entry_id>`; do not edit Home Assistant storage while it is running.
