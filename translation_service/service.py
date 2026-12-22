"""Local-only IndicTrans2 translation API. Model is loaded once per process."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from flask import Flask, jsonify, request

from entity_protection import MODEL_REVISION, mask_clocks, restore_and_validate

# Transformers' dynamic model code needs a writable cache. Keep it inside this
# isolated service directory, separate from the read-only external model cache.
os.environ.setdefault("HF_MODULES_CACHE", str(Path(__file__).resolve().parent / ".cache" / "hf_modules"))

MODEL_ID = "ai4bharat/indictrans2-indic-en-dist-200M"
LANGUAGE_CODES = {"hi": "hin_Deva", "mr": "mar_Deva"}
MAX_SOURCE_BYTES = 6000
_MODEL_LOCK = threading.Lock()
_INFERENCE_LOCK = threading.Lock()
_MODEL = None
_MODEL_LOAD_SECONDS = None


def _snapshot_path() -> Path:
    root = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    snapshot = root / "hub" / "models--ai4bharat--indictrans2-indic-en-dist-200M" / "snapshots" / MODEL_REVISION
    if not snapshot.is_dir():
        raise RuntimeError(f"Pinned local model snapshot is unavailable: {snapshot}")
    return snapshot


def _load_model():
    global _MODEL, _MODEL_LOAD_SECONDS
    if _MODEL is not None:
        return _MODEL
    with _MODEL_LOCK:
        if _MODEL is not None:
            return _MODEL
        load_started = time.perf_counter()
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        from IndicTransToolkit import IndicProcessor

        snapshot = str(_snapshot_path())
        tokenizer = AutoTokenizer.from_pretrained(snapshot, trust_remote_code=True, local_files_only=True)
        model = AutoModelForSeq2SeqLM.from_pretrained(snapshot, trust_remote_code=True,
                                                       local_files_only=True, dtype=torch.float32).to("cpu").eval()
        _MODEL = (torch, tokenizer, model, IndicProcessor(inference=True))
        _MODEL_LOAD_SECONDS = round(time.perf_counter() - load_started, 4)
        return _MODEL


def create_app():
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_SOURCE_BYTES + 1024

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "service": "indictrans2-local", "model": MODEL_ID,
                        "revision": MODEL_REVISION, "loaded": _MODEL is not None,
                        "model_load_seconds": _MODEL_LOAD_SECONDS,
                        "device": "cpu", "supported_languages": sorted(LANGUAGE_CODES)})

    @app.post("/translate")
    def translate():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or set(payload) != {"text", "language"}:
            return jsonify({"error": "JSON object required"}), 400
        source = payload.get("text")
        language = payload.get("language")
        if not isinstance(source, str) or not source.strip():
            return jsonify({"error": "non-empty text is required"}), 400
        if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
            return jsonify({"error": "text exceeds byte limit"}), 413
        if not isinstance(language, str) or language not in LANGUAGE_CODES:
            return jsonify({"error": "language must be hi or mr in Devanagari script"}), 400

        started = time.perf_counter()
        protected = mask_clocks(source)
        try:
            with _INFERENCE_LOCK:
                torch, tokenizer, model, processor = _load_model()
                prepared = processor.preprocess_batch([protected["masked"]],
                    src_lang=LANGUAGE_CODES[language], tgt_lang="eng_Latn")[0]
                encoded = tokenizer([prepared], padding="longest", truncation=True,
                                    max_length=256, return_tensors="pt")
                with torch.inference_mode():
                    output_ids = model.generate(**encoded, use_cache=False, min_length=0,
                                                max_length=256, num_beams=5, num_return_sequences=1)
                raw = tokenizer.batch_decode(output_ids, skip_special_tokens=True,
                                             clean_up_tokenization_spaces=True)[0]
                decoded = processor.postprocess_batch([raw], lang="eng_Latn")[0]
            validated = restore_and_validate(source, decoded, protected)
            response = {"original_text": source, "source_language": language,
                        "translation_status": validated["status"], "model": MODEL_ID,
                        "model_revision": MODEL_REVISION,
                        "model_load_seconds": _MODEL_LOAD_SECONDS,
                        "processing_latency_seconds": round(time.perf_counter() - started, 4),
                        "uncertainty_indicators": validated.get("uncertainty_indicators", [])}
            if validated["status"] != "TRANSLATED":
                response["normalized_english_text"] = None
                response["entity_sidecar"] = []
                response["uncertainty_indicators"].append(validated.get("reason", "VALIDATION_FAILED"))
                return jsonify(response), 200
            response.update(normalized_english_text=validated["normalized_text"],
                            entity_sidecar=validated["entity_sidecar"],
                            semantic_validation=validated["semantic_validation"])
            return jsonify(response), 200
        except Exception as exc:
            # No private message content or exception details are logged/returned.
            return jsonify({"original_text": source, "source_language": language,
                            "normalized_english_text": None, "entity_sidecar": [],
                            "translation_status": "FAILED", "model": MODEL_ID,
                            "model_revision": MODEL_REVISION,
                            "model_load_seconds": _MODEL_LOAD_SECONDS,
                            "processing_latency_seconds": round(time.perf_counter() - started, 4),
                            "uncertainty_indicators": ["local_model_or_inference_unavailable", type(exc).__name__]}), 200

    return app


if __name__ == "__main__":
    host = os.getenv("INDICTRANS_SERVICE_HOST", "127.0.0.1")
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit("Translation service may bind only to loopback")
    port = int(os.getenv("INDICTRANS_SERVICE_PORT", "5001"))
    create_app().run(host=host, port=port, threaded=True, use_reloader=False)
