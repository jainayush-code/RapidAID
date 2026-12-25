# Engineering log

Write what you saw, the cause, the fix, and the test that now prevents it.

## 25 December 2026: Python packages would not load on Windows

- **Saw:** `ImportError: DLL load failed ... The filename or extension is too long`.
- **Cause:** the project sat in a very deep folder, and Windows limits the length of the
  path when it loads compiled files.
- **Fix:** put the virtual environment on a short path with `UV_PROJECT_ENVIRONMENT`, or
  keep the project in a shorter folder. No code change was needed.

## 25 December 2026: every booking failed, although all tests passed

- **Saw:** in the running system no driver ever got an offer. The dispatcher logged an error for
  each incident when saving the booking.
- **Cause:** the dispatcher is a separate program and never imported the `users` table, which
  bookings refer to through a foreign key. The tests load the whole app, which imports
  everything, so they could not see it.
- **Fix:** `app/models.py` loads every table, and each program imports it.
- **Test:** `test_dispatcher_books_when_run_as_its_own_program` starts the real program.

## 25 December 2026: retries of an SOS were refused as "too many requests"

- **Saw:** 20 copies of one request, sent at the same instant, sometimes got a 429.
- **Cause:** each copy checked "is this key new?" before any had been saved, so all 20 counted
  towards the limit of 5.
- **Fix:** only the copy that creates the incident counts, checked inside the same transaction.
- **Test:** `test_simultaneous_retries_create_one_incident`.

## 25 December 2026: stopping live tracking made the whole site hang

- **Saw:** with the tracking container stopped, even a new page would not load, although the web
  server was running and healthy.
- **Cause:** each reconnecting screen made the web server look up the name of the missing
  container, which takes seconds to fail. Node does name lookups and file reads on the same 4
  threads, so pages waited behind the lookups.
- **Fix:** more threads for the development server. The production server had a different form of
  the same weakness, refusing to start if any service was missing, so it now looks names up per
  request.
- **Test:** `every screen recovers when live tracking restarts`, which also books a trip while
  tracking is down.

## 25 December 2026: a case that nobody could close

- **Saw:** after a breakdown with the patient aboard, the case refused every cancel. It stayed
  open for ever and kept taking new ambulances.
- **Cause:** the rule "no cancelling once the patient has left" is right for callers, but it also
  applied to dispatchers, who may know that someone else took the patient.
- **Fix:** a dispatcher can close it. A caller still cannot.
- **Test:** `test_only_a_dispatcher_can_close_a_case_with_the_patient_aboard`.

## 25 December 2026: the alert that could not fire

- **Saw:** with Kafka stopped for two minutes, the "events are not reaching Kafka" alert stayed
  silent and the dashboard showed a backlog of zero.
- **Cause:** the relay measured its own backlog. While it waited for Kafka it could not measure,
  so the last number, zero, stayed on the screen. A dead relay would have looked healthy too.
- **Fix:** the dispatcher measures the backlog. If the dispatcher stops, its own numbers go
  missing, and missing numbers now raise an alert.
- **Test:** `test_backlog_is_measured_without_the_relay`. Checked by hand as well: the alert fired
  83 seconds after Kafka stopped and cleared 16 seconds after it returned.
- **Lesson:** never let a program be the only witness of its own health.

## 25 December 2026: sign-in could use up the memory

- **Saw:** the first dashboard showed sign-in taking up to 8 seconds while the computer was busy.
- **Cause:** each password check uses 64 MB on purpose, and nothing limited how many ran at once.
- **Fix:** at most 4 at a time. The rest wait, and other requests are not affected.

## 26 December 2026: the first load test, and one query using the whole database

- **Saw:** with 2,000 units or more, the first offer took over 40 seconds, and the database was
  at full load.
- **Cause:** the search for nearby units first listed all free units in a shared `WITH` step.
  PostgreSQL copies the result of a step that is used twice, and the copy has no index. So every
  search sorted all units, and compared them with each other to see which area would be empty.
- **Fix:** find the nearest ten through the index first, and check only their surroundings. The
  average search fell from 64 ms to 1.3 ms. An index on `assignments` was missing
  too, and compiling queries (JIT) cost more than it saved.
- **Lesson:** it was correct, readable, and fast enough with the 20 units of the demo city. Only
  realistic amounts of data showed the problem.

## 26 December 2026: a faster dispatcher made calls for help slower

- **Saw:** after that fix every patient got a unit, but saving an SOS became several times slower.
- **Cause:** more offers mean more drivers answering. Their taps and the calls for help waited in
  one line, for the same process and the same database connections.
- **Fix:** new requests for help have a process of their own. A busy fleet can now slow down only
  itself. The main API takes over if that process stops.
- **Lesson:** removing one limit moves the load to the next. Measure everything again after each
  fix, not only the number you wanted to improve.

## 26 December 2026: a fallback that did not work the first time

- **Saw:** with the SOS process stopped, the web server answered "502" although the main API was
  healthy and configured as the fallback.
- **Cause:** two at once. Finding out that the first process was gone took longer than the time
  allowed for trying again. And the second attempt had an empty body, because the first had
  already used it up. The healthy API was then marked as broken as well.
- **Fix:** a short limit for connecting, health checks, and keeping the body for a second attempt.
  Sending twice is safe, because each request carries its own key.
- **Test:** `infra/live/test-fallback.sh`, on every push.
- **Lesson:** a fallback that has never been tried is a guess.

## 26 December 2026: a minor case could take the last bed

- **Saw:** after bookings of one round ran side by side, one test failed about hospitals.
- **Cause:** units were still shared out in strict order, but beds were not. The last bed went to
  whichever booking was quickest, so a P3 could take it from a P1.
- **Fix:** beds are shared out in memory in the same strict order, before anything is booked.
- **Test:** `test_the_last_bed_goes_to_the_most_urgent_case`. It fails without the fix.
- **Lesson:** when work starts to run side by side, list everything it competes for.

## 26 December 2026: live, and then too slow to answer

- **Saw:** the first start on AWS succeeded, but minutes later the site answered "the database is
  down". The database was fine.
- **Cause:** small AWS servers save up credits for running at full speed. Building the programs,
  eight times the same image, used them all, and AWS then took away 79% of the processor. All demo
  drivers signed in together, which is slow on purpose, timed out, and tried again within
  seconds. The retries kept the server too busy to recover.
- **Fix:** one shared image, fewer health checks, and demo accounts that sign in one at a time,
  keep their sign-in, and wait twice as long after each failure. The whole system now needs 18% of
  one processor when nobody is visiting, below the 40% that such a server may always use.
- **Test:** `test_demo_accounts_keep_their_sign_in_and_back_off`.
- **Lesson:** "started" is not "working". And retrying quickly turns a slow moment into an outage.

## 26 December 2026: a result that was too good

- **Saw:** the word list for danger signs missed almost nothing: 2 of 57 held-out serious calls.
- **Cause:** the same person had written the calls and the list, and uses the same words for the
  same things. Splitting the calls into two halves does not help against that.
- **Fix:** a third group of calls that describe danger in a roundabout way, written before the list
  was improved and never used for it. There the list misses 19 of 20, and raises 3 false alarms:
  each is about someone who "had a stroke last year" and only needs a lift.
- **Lesson:** before trusting a good number, ask who wrote the test.

## 26 December 2026: a caller could lose the way back

- **Saw:** while testing the linking of duplicates, a reload showed the caller an empty form instead
  of "Mine is a different emergency".
- **Cause:** the screen remembered in its own memory which closed request to show.
- **Fix:** a request that was closed as a duplicate is shown until the caller closes it.
- **Test:** `the choice survives a reload`.
- **Lesson:** where a mistake could cost someone their ambulance, the way back must survive anything
  the person does with their phone.
