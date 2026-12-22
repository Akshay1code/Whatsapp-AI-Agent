# Isolated IndicTrans2 service (experimental)

This service has a separate Python environment because the backend currently uses Transformers 5.27.1 while the verified IndicTrans2 stack uses Transformers 4.57.6. It binds to loopback only, loads the pinned model revision once per process from the existing Hugging Face cache, and never downloads model files at startup. It does not log request text.

## Create and run its virtual environment

From the repository root in PowerShell:

```powershell
py -3.11 -m venv translation_service/.venv
translation_service/.venv/Scripts/python.exe -m pip install -r translation_service/requirements.lock
$env:HF_HOME = "$env:USERPROFILE/.cache/huggingface"
$env:INDICTRANS_SERVICE_HOST = "127.0.0.1"
$env:INDICTRANS_SERVICE_PORT = "5001"
translation_service/.venv/Scripts/python.exe translation_service/service.py
```

The service expects the existing snapshot at
`$HF_HOME/hub/models--ai4bharat--indictrans2-indic-en-dist-200M/snapshots/d66a2122ad6d28184f3dc3797b652bd80ae3f65f`.
It uses `local_files_only=True`; if that snapshot is missing, startup remains available but requests return `FAILED`.

## API

`GET http://127.0.0.1:5001/health` reports readiness and pins. `POST /translate` accepts `{"text":"...","language":"hi"}` or `language="mr"`; the source must be Devanagari. Romanized Marathi and mixed/unsupported routes must not be sent.

The new `ENABLE_ISOLATED_INDIC_TRANS2=true` flag enables this route on its own; `ENABLE_MULTILINGUAL_NORMALIZATION` continues to control the existing Ollama/Marian routes. Both default to false. Configure `INDICTRANS_SERVICE_URL`, `INDICTRANS_SERVICE_TIMEOUT_SECONDS`, and `INDICTRANS_SERVICE_MAX_CONCURRENCY` as needed. Start backend and translation service in separate terminals. Real WhatsApp dispatch remains disabled.

No message bodies are logged. Error responses contain only a coarse exception class and uncertainty code; the original text is returned only to the authenticated local caller.
