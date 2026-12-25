# 7. Choose the dispatch strategy by experiment, and match the whole queue in a surge

**Status:** accepted, 25 December 2026

## Problem

"Send the nearest ambulance" sounds right. Is it? And what should change when a major accident
brings more patients than ambulances?

## Options

1. **Nearest first.** Simple, and the shortest drive for this patient.
2. **Priority aware.** P1 gets an advanced unit if one is within 15 minutes. Minor cases avoid
   advanced units, and units that are the last free one in their area.
3. **Batch matching.** Choose for all waiting cases together, so the total is the lowest.

## How it was decided

A simulator plays the same invented days with each one. It imports the real rules, so it cannot
drift from the system. The penalties were tuned on seeds 1001 to 1030, and the results come from
seeds 1 to 50. [All numbers](../../simulator/README.md).

- Priority aware does **not** make the average faster. It is slightly slower. What it does is
  bring advanced equipment to far more P1 patients in time: 50% instead of 22%.
- Batch matching makes no difference on an ordinary day, when cases arrive one at a time. After a
  major accident it cuts the average by about 1.5 minutes (4%).

## Decision

Priority aware by default, and batch matching as a surge mode that a dispatcher turns on. The
control room suggests it when more cases wait than units are free.

One urgency level is matched at a time. A single calculation for everyone could delay a P1 to
save time on several minor cases. And with more cases than units, the lowest total alone would
always leave out whoever is furthest away, so each second waited counts like a second of travel.

## What it costs

- P1 patients wait about a minute longer on average for any unit at all. Whether the better
  equipment is worth that is a medical question, which this simulation cannot answer.
- In a surge the longest wait is not shorter, and may be a little longer.

## Revisit when

Real travel times and outcomes are available.
