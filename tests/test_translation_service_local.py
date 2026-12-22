from pathlib import Path
import sys

SERVICE_DIR = Path(__file__).resolve().parents[1] / "translation_service"
sys.path.insert(0, str(SERVICE_DIR))

from entity_protection import mask_clocks, restore_and_validate  # noqa: E402
import service  # noqa: E402


def test_service_health_does_not_eagerly_load_model():
    response = service.create_app().test_client().get("/health")
    assert response.status_code == 200
    assert response.json["revision"] == service.MODEL_REVISION
    assert response.json["device"] == "cpu"


def test_service_rejects_unsupported_language_and_bad_requests():
    client = service.create_app().test_client()
    assert client.post("/translate", json={"text": "hello", "language": "mr-Latn"}).status_code == 400
    assert client.post("/translate", json={"text": "", "language": "hi"}).status_code == 400
    assert client.post("/translate", data="not-json", content_type="application/json").status_code == 400


def test_service_uses_one_lazy_model_and_returns_validated_provenance(monkeypatch):
    class Torch:
        class inference_mode:
            def __enter__(self): return self
            def __exit__(self, *_args): return False
    class Tokenizer:
        def __call__(self, *_args, **_kwargs): return {"input_ids": "mock"}
        def batch_decode(self, *_args, **_kwargs): return ["Meet at 9911:1001 in room 204 tomorrow."]
    class Model:
        def generate(self, **_kwargs): return [1]
    class Processor:
        def preprocess_batch(self, texts, **_kwargs):
            assert "9911:1001" in texts[0]
            return texts
        def postprocess_batch(self, texts, **_kwargs): return texts
    loads = []
    cached = []
    def fake_load():
        if not cached:
            loads.append(1)
            cached.append((Torch(), Tokenizer(), Model(), Processor()))
        return cached[0]
    monkeypatch.setattr(service, "_MODEL", None)
    monkeypatch.setattr(service, "_load_model", fake_load)
    client = service.create_app().test_client()
    source = "\u0905\u092e\u093f\u0924 \u0915\u0932 5:30 room 204 \u092e\u0947\u0902 \u092e\u093f\u0932\u094b"
    one = client.post("/translate", json={"text": source, "language": "hi"})
    two = client.post("/translate", json={"text": source, "language": "hi"})
    assert one.status_code == two.status_code == 200
    assert one.json["translation_status"] == "TRANSLATED"
    assert one.json["original_text"] == source
    assert "5:30" in one.json["normalized_english_text"]
    assert one.json["entity_sidecar"][0]["verified"] is True
    assert len(loads) == 1


def test_sidecar_rejects_invalid_clock_marker_and_preserves_temporal_ambiguity():
    protected = mask_clocks("\u0915\u0932 5:30")
    marker = protected["markers"][0]["marker"]
    assert restore_and_validate("\u0915\u0932 5:30", f"Meet at {marker} tomorrow.", protected)["status"] == "TRANSLATED"
    assert "hindi_kal_temporal_direction_ambiguous" in restore_and_validate(
        "\u0915\u0932 5:30", f"Meet at {marker} tomorrow.", protected)["uncertainty_indicators"]
    assert restore_and_validate("\u0915\u0932 5:30", "Meet tomorrow.", protected)["status"] == "REJECTED"


def test_sidecar_rejects_negation_or_numeric_changes():
    protected = mask_clocks("\u0906\u091c 5:30 not cancelled")
    assert restore_and_validate("\u0906\u091c 5:30 not cancelled", "Today 5:30 is cancelled.", protected)["status"] == "REJECTED"
    marker = protected["markers"][0]["marker"]
    assert restore_and_validate("\u0906\u091c 5:30 not cancelled", f"Today {marker} is not cancelled.", protected)["status"] == "TRANSLATED"
    marathi = "\u0915\u094d\u0932\u093e\u0938 \u0930\u0926\u094d\u0926 \u0928\u093e\u0939\u0940"
    assert restore_and_validate(marathi, "The class is canceled.", {"markers": []})["status"] == "REJECTED"
    assert restore_and_validate(marathi, "The class is not canceled.", {"markers": []})["status"] == "TRANSLATED"
