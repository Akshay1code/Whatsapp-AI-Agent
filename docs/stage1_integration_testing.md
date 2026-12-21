# Stage 1 integration tests

`test_llm.py` is a manual diagnostic. Importing it defines the structured
analysis model and prompt only; it does not contact Ollama. Run it directly to
perform the preserved live diagnostic:

```powershell
backend\venv\Scripts\python.exe test_llm.py
```

The default backend suite excludes tests marked `integration`:

```powershell
backend\venv\Scripts\python.exe -m pytest -q
```

Run live MongoDB/Ollama integration tests explicitly:

```powershell
backend\venv\Scripts\python.exe -m pytest -q -m integration -s
```

Live tests check MongoDB and the effective configured production model before
creating synthetic records. Unavailable infrastructure is reported as skipped;
the skipped count is not a pass for the Stage 1 integration gate. Tests use the
isolated MongoDB database created by `tests/conftest.py` and simulated dispatch
only. The original environment values are not modified by the test run.
