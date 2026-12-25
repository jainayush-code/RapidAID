# Engineering log

Write what you saw, the cause, the fix, and the test that now prevents it.

## 25 December 2026: Python packages would not load on Windows

- **Saw:** `ImportError: DLL load failed ... The filename or extension is too long`.
- **Cause:** the project sat in a very deep folder, and Windows limits the length of the
  path when it loads compiled files.
- **Fix:** put the virtual environment on a short path with `UV_PROJECT_ENVIRONMENT`, or
  keep the project in a shorter folder. No code change was needed.
