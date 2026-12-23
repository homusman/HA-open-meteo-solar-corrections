# Solar Forecast Corrections v0.3.0

- Adds the bundled **Solar Daily Calibration** dashboard card, automatically registered on integration setup, with visual sensor selection and mobile layout.
- Plots original early-day predicted energy versus completed observed production, with a perfect-forecast diagonal and hover/tap/keyboard day details.
- Adds eligible sample count, correlation, signed bias, mean absolute error, and lower/middle/higher forecast-band ratio and scatter summaries to inspect cloudy-like uncertainty.
- Shows exclusion reasons and optional grey excluded points. Missing production is never treated as zero; unfinished days and later forecast leads are not mixed into Today pairs.
- Shares daily eligibility logic with calibration. Bounded evidence attributes are excluded from Recorder, avoiding duplicated training history in the database.
- Adds browser regression coverage, model eligibility tests and an actual Recorder exclusion test in both supported HA test environments.

Update through HACS, restart Home Assistant, refresh the browser, and add **Solar Daily Calibration** to a dashboard. Select each unit's **Daily calibration** sensor. See the README for YAML and interpretation. Lower predicted energy is a cloudiness proxy, not proof of cloud conditions; small sample groups should not be overinterpreted. The correction algorithm and its settings are unchanged.
