# Load tests

One busy minute against the whole system: 50 calls for help and 500 position reports every
second, from 3,200 ambulances. Then every booking rule is checked in the database.

```
python load-tests/run.py                       # about 3 minutes, on a separate copy
python load-tests/run.py --sos 15 --why        # smaller, and shows what the database did
```

It needs Docker and Python. On a laptop with two cores, use `--sos 15`: the test itself, the
database and Kafka all share them.

## Results

Before and after the work of phase 4, one after the other on the same GitHub machine with 4
processors. Anyone can repeat it: start the **Load test** workflow, or push to a branch named
`load-test`.

| In one busy minute | Target | Before | After |
|---|---|---|---|
| Calls for help saved, 95% within | 200 ms | 77 ms | **26 ms** |
| First ambulance offered, 95% within | 2 s | 64.8 s | **356 ms** |
| Age of the live map, 95% below | 2 s | 1.9 s | **1.7 s** |
| Patients offered an ambulance | all | 2,565 of 3,000 | **3,001 of 3,001** |
| Position reports handled per second | 500 | 496 | **497** |
| Double bookings | 0 | 0 | **0** |

The full numbers are in [`results`](results). Earlier runs differed from these, by up to
several times in single numbers, because those machines are shared. The large differences were the
same every time.

## What was changed

1. The search for nearby units uses the location index. It had read every unit, each time.
2. A missing index, and no compiling of short queries.
3. Cases are served in rounds of up to 25, side by side, in strict order of urgency.
   [Why this is safe](../docs/decisions/0008-rounds-of-bookings.md)
4. Requests for help have a process of their own, so drivers cannot hold them up.
5. Several API processes, and an answer within 5 seconds when all connections are in use.
6. Fewer database messages per SOS and per booking, and positions sent to Redis in batches.

## What the test is not

- Its clients run on the same machine and take a third of a processor from the system.
- It calls the programs directly, without HTTPS or a real network in between.
- Phones accept at once, and one in ten finishes the trip at once. Real drivers take longer.
- Travel times are estimates. A road service would add its own delay to each booking.
- One minute shows a peak. It does not show what weeks of data do.
