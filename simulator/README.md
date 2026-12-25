# City simulator

Plays the same invented day once per dispatch strategy: same patients, roads and drivers. So a
difference comes from the strategy and not from luck. The code is in
[`backend/app/simulation`](../backend/app/simulation), next to the real rules it imports.

```
cd backend
uv run python -m app.simulation.compare          # about 30 seconds
uv run python -m app.simulation.compare --check  # fails if the published numbers are out of date
```

The control room shows the same thing under **Compare strategies**, one day at a time.

## Results

In brackets: the 95% range of the difference from nearest first, compared day by day. If it
crosses zero, there is no clear difference.

### Ordinary day: 7,338 incidents over 50 days

| Minutes to reach the patient | Nearest first | Priority aware | Batch optimal | With diversion |
|---|---|---|---|---|
| Average | 12.2 | 12.5 (+0.1 to +0.4) | 12.5 (+0.1 to +0.4) | 12.6 (+0.2 to +0.5) |
| 90% reached within | 25.1 | 25.8 (+0.1 to +1.2) | 25.7 (+0.1 to +1.1) | 26.0 (+0.3 to +1.4) |
| Longest wait of the day | 51.0 | 51.7 (-1.3 to +2.7) | 51.5 (-1.5 to +2.5) | 54.9 (+1.3 to +6.5) |
| P1 average | 12.2 | 13.2 (+0.6 to +1.4) | 13.2 (+0.6 to +1.5) | 11.7 (-1.1 to +0.1) |
| 90% of P1 reached within | 23.3 | 23.2 (-1.5 to +1.2) | 23.2 (-1.5 to +1.2) | 19.5 (-5.5 to -2.2) |
| P3 and P4 average | 12.3 | 12.6 (+0.1 to +0.4) | 12.6 (+0.1 to +0.4) | 13.0 (+0.4 to +0.8) |
| P1 with an advanced unit in 15 min | 22.1% | 50.1% (+23.9 to +32.1) | 50.7% (+24.6 to +32.6) | 52.2% (+25.7 to +34.5) |

### Major accident: 8,838 incidents over 50 days

| Minutes to reach the patient | Nearest first | Priority aware | Batch optimal | With diversion |
|---|---|---|---|---|
| Average | 36.1 | 36.5 (+0.1 to +0.5) | 34.6 (-1.9 to -1.1) | 36.9 (+0.5 to +1.0) |
| 90% reached within | 110.0 | 109.7 (-1.2 to +0.5) | 105.5 (-5.8 to -3.3) | 111.3 (+0.1 to +2.5) |
| Longest wait of the day | 149.9 | 151.3 (+0.1 to +2.7) | 152.4 (-0.7 to +5.8) | 155.6 (+3.5 to +7.9) |
| P1 average | 19.9 | 20.9 (+0.5 to +1.5) | 20.6 (+0.2 to +1.4) | 18.6 (-2.0 to -0.5) |
| 90% of P1 reached within | 44.3 | 44.4 (-1.5 to +1.6) | 43.8 (-2.2 to +1.2) | 41.3 (-5.3 to -0.8) |
| P3 and P4 average | 29.8 | 30.1 (+0.1 to +0.5) | 27.1 (-3.4 to -1.9) | 31.1 (+1.1 to +1.7) |
| P1 with an advanced unit in 15 min | 16.8% | 36.8% (+16.6 to +23.5) | 36.9% (+16.5 to +23.8) | 39.8% (+19.4 to +26.6) |

## What this means

- **Priority aware more than doubles the P1 patients who get advanced equipment in time.** The
  average patient waits about 15 seconds longer for that, and the average P1 patient a minute.
- **Batch matching helps only when many wait at once.** After the accident the average falls by
  1.5 minutes. On an ordinary day there is no clear difference from priority aware.
- **Calling units back from minor cases for a P1 removes that cost.** On an ordinary day 90% of P1
  patients are reached within 19.5 minutes instead of 23.2. Minor cases wait 25 seconds longer on
  average, and the longest wait of the day grows by 3 minutes. This is how the system normally runs.
- **Nothing shortens the longest wait.** With 30 extra patients and 20 units, someone waits.

## What is assumed

Every number is in [`city.py`](../backend/app/simulation/city.py). They are plausible guesses,
not measurements from a real city:

- 20 units, every third one advanced, in a city of about 18 by 16 km with 4 hospitals.
- 3 to 10 incidents an hour. The rush hours are the busiest, and travel then takes 1.5 times longer.
- 5% of offers are refused and 3% get no answer. A silent driver is away for 20 minutes.
- The major accident brings 30 patients to one place within 10 minutes, at 6 pm.
- Beds never run out, units never break down, and units drive in straight lines at 30 km/h with
  30% added for bends.
- All strategies serve the queue in the same order. Only the choice of unit differs. "With
  diversion" is priority aware, and may also call a unit back.

The penalties were tuned on seeds 1001 to 1030. The results use seeds 1 to 50, which were never
used for tuning.
