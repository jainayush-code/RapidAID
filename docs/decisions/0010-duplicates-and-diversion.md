# 10. Suggest duplicates, but let people decide. Call units back, but only for a P1

**Status:** accepted, 26 December 2026

## Duplicates

One accident brings several calls, and each used to get its own ambulance. But two calls from one
place can also be two patients, and closing the wrong one leaves somebody without help.

So the system only suggests. It compares place, time, kind and the words of the notes. A dispatcher
decides, and **the caller can undo it** with one press, also after a reload: only they know. A case
that is linked passes its severity on if it was the more serious one.

Notes are compared by groups of three letters, which works in any script and forgives spelling. It
does not recognise that a Hindi and an English note say the same.

## Diversion

A P1 with no free unit nearby may get one that is driving to a minor case. The rules are strict:

- only for a P1, and only from a P3 or P4;
- only if it saves at least 5 minutes against the best free unit;
- never from a unit that is within 2 minutes of its patient;
- never twice from the same patient, who also keeps the bed and the place in the queue;
- a basic unit never replaces an advanced one that is close enough.

This was built in the simulator first, with the same function the dispatcher now uses.
[Results](../../simulator/README.md): 90% of P1 patients are reached within 19.5 minutes instead of
23.2 on an ordinary day.

Both cases, the unit, the old and the new assignment change in one transaction. Cases are always
locked in the order of their numbers, so that a driver who arrives at that very moment either keeps
the trip or loses it, but never has two.

## What it costs

- P3 and P4 patients wait about 25 seconds longer on average, and the longest wait of the day grows
  by about 3 minutes.
- A driver has to change direction, and may refuse.
- `DIVERSION=false` switches it off.
