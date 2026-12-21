from bson import ObjectId

from intelligence import language_processing as lp


def test_script_detection_is_distinct_from_language_and_routes_direct_languages():
    hindi = "\u0906\u0917 \u0932\u0917 \u0917\u0908 \u0939\u0948"
    marathi = "\u0906\u092a\u0918\u093e\u0924 \u091d\u093e\u0932\u093e \u0906\u0939\u0947"
    assert lp.detect_language_and_script(hindi)["script"] == "DEVANAGARI"
    assert lp.detect_language_and_script(hindi)["language"] == "hi"
    assert lp.detect_language_and_script(marathi)["language"] == "mr"
    assert lp.detect_language_and_script("kal meeting hai yaar")["language"] == "hi-Latn"
    assert lp.detect_language_and_script("esto es urgente, ayuda por favor")["language"] == "es"
    assert lp.route_language(lp.detect_language_and_script("Can you help me?")) == "DIRECT"
    assert lp.route_language(lp.detect_language_and_script("kal meeting hai yaar")) == "DIRECT"
    roman_marathi = lp.detect_language_and_script("Baba padle ani shwas ghet nahit")
    assert roman_marathi["language"] == "mr-Latn"
    assert lp.route_language(roman_marathi) == "DIRECT_WITH_UNCERTAINTY"
    assert lp.route_language(lp.detect_language_and_script(hindi)) == "TRANSLATION_ASSISTED"


def test_disabled_flag_preserves_original_and_does_not_infer(monkeypatch):
    monkeypatch.setattr(lp.buffer_settings, "ENABLE_MULTILINGUAL_NORMALIZATION", False)
    original = "\u0915\u0932 5 \u092c\u091c\u0947 \u0928\u0939\u0940\u0902 \u0906\u0928\u093e"
    result = lp.normalize_for_reasoning(original, enabled=False)
    assert result["metadata"]["translation_status"] == "DISABLED"
    assert result["text_for_reasoning"] == original


def test_translation_cache_is_versioned_and_original_is_retained(monkeypatch):
    calls = []
    class Reply:
        content = "Do not come tomorrow at 5."
    class FakeTranslator:
        def __init__(self, **kwargs):
            calls.append(kwargs["model"])
        def invoke(self, prompt):
            return Reply()
    monkeypatch.setattr(lp, "ChatOllama", FakeTranslator)
    monkeypatch.setattr(lp.buffer_settings, "MULTILINGUAL_NORMALIZATION_MODEL", "qwen3:4b")
    monkeypatch.setattr(lp.buffer_settings, "MULTILINGUAL_NORMALIZATION_MODEL_VERSION", "test-v1")
    text = "\u0915\u0932 5 \u092c\u091c\u0947 \u0928\u0939\u0940\u0902 \u0906\u0928\u093e"
    cid = ObjectId()
    first = lp.normalize_for_reasoning(text, conversation_id=cid, message_id=ObjectId(), enabled=True)
    second = lp.normalize_for_reasoning(text, conversation_id=cid, message_id=ObjectId(), enabled=True)
    assert first["metadata"]["translation_status"] == "TRANSLATED"
    assert second["metadata"]["translation_status"] == "CACHED"
    assert text in first["text_for_reasoning"] and "Do not come tomorrow at 5." in first["text_for_reasoning"]
    assert len(calls) == 1
    monkeypatch.setattr(lp.buffer_settings, "MULTILINGUAL_NORMALIZATION_MODEL_VERSION", "test-v2")
    lp.normalize_for_reasoning(text, conversation_id=cid, enabled=True)
    assert len(calls) == 2


def test_translation_quality_failure_and_runtime_failure_fall_back_to_original(monkeypatch):
    original = "\u0928\u0939\u0940\u0902 5 \u092c\u091c\u0947"
    class WrongReply:
        content = "Come at 6."
    class WrongTranslator:
        def __init__(self, **kwargs): pass
        def invoke(self, prompt): return WrongReply()
    monkeypatch.setattr(lp, "ChatOllama", WrongTranslator)
    bad = lp.normalize_for_reasoning(original, conversation_id=ObjectId(), enabled=True)
    assert bad["metadata"]["translation_status"] == "REJECTED"
    assert bad["text_for_reasoning"] == original
    class BrokenTranslator:
        def __init__(self, **kwargs): pass
        def invoke(self, prompt): raise RuntimeError("offline")
    monkeypatch.setattr(lp, "ChatOllama", BrokenTranslator)
    failed = lp.normalize_for_reasoning(original, conversation_id=ObjectId(), enabled=True)
    assert failed["metadata"]["translation_status"] == "FAILED"
    assert failed["text_for_reasoning"] == original


def test_optional_marian_backend_is_cpu_local_and_version_cached(monkeypatch):
    from intelligence import marian_translator
    monkeypatch.setattr(lp.buffer_settings,"MULTILINGUAL_TRANSLATION_BACKEND","marian_cpu")
    monkeypatch.setattr(lp.buffer_settings,"MULTILINGUAL_NORMALIZATION_MODEL_VERSION","marian-test-v1")
    calls=[]
    def fake_translate(text,language):
        calls.append((text,language))
        return {"text":"The fire has started, help quickly.",
                "model":"Helsinki-NLP/opus-mt-hi-en","model_load_seconds":0.4,"device":"cpu"}
    monkeypatch.setattr(marian_translator,"translate_to_english",fake_translate)
    text="\u0906\u0917 \u0932\u0917 \u0917\u0908 \u0939\u0948, \u091c\u0932\u094d\u0926\u0940 \u092e\u0926\u0926 \u0915\u0930\u094b\u0964"
    cid=ObjectId()
    first=lp.normalize_for_reasoning(text,conversation_id=cid,message_id=ObjectId(),enabled=True)
    second=lp.normalize_for_reasoning(text,conversation_id=cid,message_id=ObjectId(),enabled=True)
    assert first["metadata"]["translation_status"]=="TRANSLATED"
    assert first["metadata"]["translation_backend"]=="marian_cpu"
    assert first["metadata"]["translation_model"]=="Helsinki-NLP/opus-mt-hi-en"
    assert first["metadata"]["translation_device"]=="cpu"
    assert first["metadata"]["model_load_seconds"]==0.4
    assert second["metadata"]["translation_status"]=="CACHED"
    assert text in first["text_for_reasoning"]
    assert len(calls)==1


def test_missing_local_marian_checkpoint_fails_closed(monkeypatch):
    from intelligence import marian_translator
    monkeypatch.setattr(lp.buffer_settings,"MULTILINGUAL_TRANSLATION_BACKEND","marian_cpu")
    def missing(text,language):
        raise marian_translator.MarianCheckpointUnavailable("local files missing")
    monkeypatch.setattr(marian_translator,"translate_to_english",missing)
    original="\u092e\u0947\u0930\u0947 \u092a\u093f\u0924\u093e \u0917\u093f\u0930 \u0917\u090f"
    result=lp.normalize_for_reasoning(original,conversation_id=ObjectId(),enabled=True)
    assert result["metadata"]["translation_status"]=="FAILED"
    assert result["text_for_reasoning"]==original
