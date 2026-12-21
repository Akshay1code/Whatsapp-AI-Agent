"""Compare raw Ollama and ChatOllama inference without app context or tools."""
import json
import re
import time
from pathlib import Path

import ollama
from langchain_ollama import ChatOllama

MODEL = "qwen3:4b"
QUERIES = ["Hiiii", "Kaisa hai bhai?", "Thanks bhai", "What is RAG?",
           "Kal cricket khelega kya?", "Respond with a short greeting in Hinglish."]
LIMITS = [32, 64, 128]
SYSTEMS = [None, "Reply naturally and concisely in one sentence."]
OUT = Path(__file__).with_name("inference_diagnostic.json")
client = ollama.Client(timeout=120)


def run_direct(query, limit, system):
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": query}]
    start, ttft, content, thinking, final = time.perf_counter(), None, "", "", None
    for chunk in client.chat(model=MODEL, messages=messages, think=False, stream=True,
                             options={"num_ctx": 4096, "num_predict": limit, "temperature": 0.7,
                                      "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.1}):
        msg = chunk.message
        if (msg.content or getattr(msg, "thinking", None)) and ttft is None:
            ttft = time.perf_counter() - start
        content += msg.content or ""
        thinking += getattr(msg, "thinking", None) or ""
        final = chunk
    return {"client": "ollama", "query": query, "limit": limit, "system": system,
            "seconds": time.perf_counter()-start, "ttft": ttft,
            "prompt_tokens": final.prompt_eval_count, "output_tokens": final.eval_count,
            "done_reason": final.done_reason, "content": content, "thinking": thinking,
            "leak": bool(re.search(r"<think|the user|let me|hmm|first,? I", content, re.I)),
            "raw_fields": {k: v for k, v in final.model_dump().items() if k not in {"message"}}}


def run_langchain(query, limit, system):
    model = ChatOllama(model=MODEL, reasoning=False, num_ctx=4096, num_predict=limit,
                       temperature=0.7, top_p=0.8, top_k=20, repeat_penalty=1.1,
                       keep_alive="30m", client_kwargs={"timeout": 120})
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": query}]
    start = time.perf_counter()
    response = model.invoke(messages)
    seconds = time.perf_counter()-start
    return {"client": "langchain-ollama", "query": query, "limit": limit, "system": system,
            "seconds": seconds, "ttft": None,
            "prompt_tokens": response.usage_metadata.get("input_tokens") if response.usage_metadata else None,
            "output_tokens": response.usage_metadata.get("output_tokens") if response.usage_metadata else None,
            "done_reason": response.response_metadata.get("done_reason"),
            "content": response.content,
            "thinking": response.additional_kwargs.get("reasoning_content") or response.additional_kwargs.get("thinking"),
            "leak": bool(re.search(r"<think|the user|let me|hmm|first,? I", str(response.content), re.I)),
            "raw_fields": {k: v for k, v in response.response_metadata.items()
                           if k in {"done_reason", "prompt_eval_count", "eval_count", "total_duration", "load_duration", "prompt_eval_duration", "eval_duration"}}}


rows = []
models = ["qwen3:4b", "qwen2.5:3b", "llama3.2:1b", "gemma3:4b"]
for model_name in models:
    MODEL = model_name
    selected_limits = LIMITS if model_name == "qwen3:4b" else [64]
    selected_systems = SYSTEMS if model_name == "qwen3:4b" else ["Reply naturally and concisely in one sentence."]
    for query in QUERIES:
        for limit in selected_limits:
            for system in selected_systems:
                for fn in (run_direct, run_langchain):
                    result = fn(query, limit, system)
                    rows.append(result)
                    print(json.dumps({k: result[k] for k in ("client", "query", "limit", "system", "seconds", "ttft", "prompt_tokens", "output_tokens", "done_reason", "leak")}, ensure_ascii=True), flush=True)
dedup = {(r["client"], r["query"], r["limit"], r["system"]): r for r in rows}
OUT.write_text(json.dumps(list(dedup.values()), indent=2, ensure_ascii=False), encoding="utf-8")
