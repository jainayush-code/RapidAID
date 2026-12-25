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
