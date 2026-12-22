"""Bounded, schema-validating client for the loopback IndicTrans2 service."""
from __future__ import annotations

import threading
import time
import math
from urllib.parse import urlparse

import requests

from config import buffer_settings

_SLOTS = threading.BoundedSemaphore(max(1, buffer_settings.INDICTRANS_SERVICE_MAX_CONCURRENCY))


class TranslationServiceError(RuntimeError):
    pass


def translate(text: str, language: str) -> dict:
    if language not in {"hi", "mr"}:
        raise TranslationServiceError("unsupported language")
    endpoint = urlparse(buffer_settings.INDICTRANS_SERVICE_URL)
    if endpoint.scheme != "http" or endpoint.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise TranslationServiceError("translation service URL must be loopback HTTP")
    if not _SLOTS.acquire(timeout=buffer_settings.INDICTRANS_SERVICE_TIMEOUT_SECONDS):
        raise TranslationServiceError("translation concurrency limit reached")
    started = time.perf_counter()
    try:
        response = requests.post(
            buffer_settings.INDICTRANS_SERVICE_URL.rstrip("/") + "/translate",
            json={"text": text, "language": language},
            timeout=buffer_settings.INDICTRANS_SERVICE_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        body = response.json()
        required = {"original_text", "source_language", "normalized_english_text", "entity_sidecar",
                    "translation_status", "model_revision", "processing_latency_seconds",
                    "uncertainty_indicators"}
        if not isinstance(body, dict) or not required.issubset(body):
            raise TranslationServiceError("invalid translation response schema")
        if body["original_text"] != text or body["source_language"] != language:
            raise TranslationServiceError("translation response source mismatch")
        if body["translation_status"] not in {"TRANSLATED", "REJECTED", "FAILED"}:
            raise TranslationServiceError("invalid translation status")
        if not isinstance(body["entity_sidecar"], list) or not isinstance(body["uncertainty_indicators"], list):
            raise TranslationServiceError("invalid sidecar or uncertainty schema")
        if any(not isinstance(item, dict) or item.get("verified") is not True for item in body["entity_sidecar"]):
            if body["translation_status"] == "TRANSLATED":
                raise TranslationServiceError("unverified entity sidecar")
        if not all(isinstance(item, str) for item in body["uncertainty_indicators"]):
            raise TranslationServiceError("invalid uncertainty schema")
        if body.get("model_revision") != "d66a2122ad6d28184f3dc3797b652bd80ae3f65f":
            raise TranslationServiceError("unexpected model revision")
        if body.get("model") != "ai4bharat/indictrans2-indic-en-dist-200M":
            raise TranslationServiceError("unexpected translation model")
        latency = body.get("processing_latency_seconds")
        if not isinstance(latency, (int, float)) or not math.isfinite(latency) or latency < 0:
            raise TranslationServiceError("invalid processing latency")
        if body["translation_status"] == "TRANSLATED" and not isinstance(body["normalized_english_text"], str):
            raise TranslationServiceError("translated text missing")
        body["client_latency_seconds"] = round(time.perf_counter() - started, 4)
        return body
    except requests.RequestException as exc:
        raise TranslationServiceError(type(exc).__name__) from exc
    finally:
        _SLOTS.release()
