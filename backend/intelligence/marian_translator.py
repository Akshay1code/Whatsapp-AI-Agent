"""Lazy local-only CPU adapter for pretrained Helsinki-NLP Marian checkpoints."""
import time

from intelligence.retrieval.context_builder import redact

MODELS={"hi":"Helsinki-NLP/opus-mt-hi-en","mr":"Helsinki-NLP/opus-mt-mr-en"}
_LOADED={}


class MarianCheckpointUnavailable(RuntimeError):
    pass


def translate_to_english(text, language):
    """Translate with an already cached pretrained checkpoint; never downloads."""
    model_id=MODELS.get(language)
    if not model_id:
        raise MarianCheckpointUnavailable(f"No local Marian checkpoint configured for {language}")
    model_load_seconds=0.0
    if model_id not in _LOADED:
        started=time.perf_counter()
        try:
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
            tokenizer=AutoTokenizer.from_pretrained(model_id,local_files_only=True)
            model=AutoModelForSeq2SeqLM.from_pretrained(model_id,local_files_only=True).to("cpu")
            model.eval()
        except Exception as exc:
            raise MarianCheckpointUnavailable(
                f"Local CPU translation checkpoint unavailable for {model_id}: {type(exc).__name__}") from exc
        model_load_seconds=round(time.perf_counter()-started,4)
        _LOADED[model_id]=(tokenizer,model,model_load_seconds)
    tokenizer,model,load_seconds=_LOADED[model_id]
    encoded=tokenizer(redact(text),return_tensors="pt",truncation=True,max_length=512)
    import torch
    with torch.inference_mode():
        generated=model.generate(**encoded,max_new_tokens=160,num_beams=2)
    output=tokenizer.decode(generated[0],skip_special_tokens=True).strip()
    return {"text":output,"model":model_id,
            "model_load_seconds":model_load_seconds or load_seconds,"device":"cpu"}
