# Architecture and test matrix

## Data path and trust boundaries

`Original per-unit forecast sensors → timestamp/unit normalization → per-unit causal multiplier → bounded HAEO-format corrected forecast`.

Measured production influences only its own learner. Optional curtailment/fault guards, missing telemetry, daylight thresholds and sample gaps govern whether learning is permitted. The coordinator reads selected HA states and writes its own entities, local scalar Store and integration options. It has no network client, actuator calls, arbitrary service interface or Modbus dependency. Custom integration code remains trusted code with Home Assistant's broad process privileges; this design is not runtime isolation.

The numerical module has no Home Assistant imports. It validates finite nonnegative power, aware instants, conflicting overlaps, coverage gaps, and input/output size limits. Multiple daily sources are merged within an entry, never summed across independent systems. A first zero-valued Open-Meteo midnight point may cover an alignment gap of at most 15 minutes; no other missing coverage is inferred.

For each valid continuous observation interval, the previous measured/forecast ratio moves an exponential smoother toward its bounded target. Downward and upward changes use separate time constants. Excluded periods break the observation chain. Aged evidence is linearly removed, independently of the linear future-horizon fade. No physical forecast accuracy confidence or daily prediction interval is claimed.

## Threat model

| Risk | Control / limit |
| --- | --- |
| Missing sensor treated as cloud / zero | Unit/state/freshness validation; no learning; original data remains visible where valid |
| PV shutdown misread as cloud | Per-unit inhibit; unknown guard blocks learning; manual bypass; cannot automatically infer all curtailment |
| Feedback loop through corrected sensors | Registry platform and output-marker rejection |
| One array contaminates another | Separate config entries, Stores and learner instances; no global bias or cross-unit fallback |
| Malformed or enormous attributes | Bounded point counts, finite values, aware time validation, gap/conflict rejection |
| Old evidence survives overnight / restart | Finite expiry, no restored sample interval, identity tied to selected sources and numeric tuning |
| Unbounded storage / private diagnostics | Bounded scalar and daily-evidence Stores per unit; forecast excluded from Recorder; numerical-only diagnostics |
| Unexpected actuator access | No hardware services called; runtime tests intercept HA service calls |
| Reusing a bad published binary | Deterministic integration-only archive, SHA-256 file, tests and validators before release |

## Tests

| Area | Coverage |
| --- | --- |
| Numerical learning | Short cloud versus sustained shortfall, asymmetric recovery, exact time constant, no retroactive evidence, measured zero |
| Units and clocks | W/kW conversion, negative/NaN/boolean rejection, UTC offsets, naive timestamp rejection, one-time Open-Meteo shift |
| Forecast structure | Day-source merging, conflicting overlap, horizon/gap validation, bounded midnight exception, fade and cap, exact disabled bypass |
| Isolation and persistence | Separate learners, expiry, corrupt/stale restore rejection, fresh samples after restore |
| Real HA | Config and options UI, duplicate and loop prevention, sensors, switches, registry renames, degraded recovery, unload cleanup, no actuator calls |
| Recorder and diagnostics | Real serialization excludes forecast arrays; diagnostic exports omit input names and registry identities |
| Compatibility | HA 2026.1.1 / Python 3.13 and HA 2026.12.0 / Python 3.14 |
| Packaging | Ruff, syntax, hassfest, HACS validation, deterministic ZIP and SHA-256 |

Production inverter behaviour and site-specific forecast accuracy require operator observation. Tests use synthetic forecasts and HA instances, not live equipment.


## Daily calibration in v0.2

A separate per-unit daily archive stores immutable raw early forecasts, completed-day energy, and exclusions, bounded to at most 180 days and eight forecast leads. Matching-day/lead forecasts are paired with actual generation from Recorder hourly energy sum statistics. The Recorder query runs on Recorder's executor, reads no forecast arrays, and runs at startup, each local day change and at most every six hours after a successful import (15-minute retry for missing data).

Actual energy uses cumulative sums at hourly interval ends; calendar midnight boundaries are interpolated when necessary. Missing internal hourly coverage and decreasing/corrected sums invalidate that day. A configured historical guard must be known off throughout the day. Only early numeric forecast-today states can backfill lead zero; a current revised prediction or a late-day value cannot reconstruct an earlier forecast. Historical units must be declared consistently.

A weighted local ratio model compares similar predicted daily energies within each lead group. It requires minimum sample support, weights recent data more heavily, shrinks toward neutral and clips its final multiplier. This is a conditional bias model, not cloud classification or a probabilistic forecast. Future lead groups warm up from new snapshots rather than borrowing today's short-term measurements. Short-term learning uses the daily-adjusted baseline so the two layers do not double-correct.

Calendar-day output entities are independent of the rolling forecast horizon. Today uses measured production so far plus corrected remaining production when its counter is usable; otherwise the forecast-only basis is explicit. Tomorrow and later days require complete supplied curves. Partial/missing days remain unavailable. The former energy entity retains its identity but is labelled forecast-horizon energy. Correction factors declare measurement state class; forecast energy totals are not presented as cumulative production counters.

Additional tests cover cloudy-like versus sunny-like energy regimes, immutable snapshots, exclusion masks, separate leads, day totals, residual correction composition, numeric statistics, Recorder read-only import, counters, archive bounds and 23/25-hour days.

## Calibration evidence UI
The bundled local custom card reads a versioned, bounded Today-pair attribute from the Daily calibration sensor. DailyArchive.calibration_rows shares eligibility with fit; fits retain full-precision archive values. All forecast and calibration_points arrays are unrecorded attributes. Local hashed static module paths invalidate browser caches; registration uses one lock across entries and waits for frontend setup. No card action calls HA services.
