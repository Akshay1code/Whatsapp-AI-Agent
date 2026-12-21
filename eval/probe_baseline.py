"""Read-only live inference probe; no database access or dispatch."""
import json
import re
import time
from pathlib import Path
import ollama

client = ollama.Client(timeout=120)
rows = []
for query in ('Hiiii', 'Thanks bhai', 'What is RAG?'):
    start = time.perf_counter()
    first = None
    content = ''
    final = None
    for chunk in client.chat(model='qwen3:4b', messages=[{'role': 'user', 'content': query}],
                             think=False, stream=True,
                             options={'num_ctx': 4096, 'num_predict': 256, 'temperature': 0.1}):
        if chunk.message.content:
            if first is None:
                first = time.perf_counter() - start
            content += chunk.message.content
        final = chunk
    rows.append({'query': query, 'seconds': time.perf_counter()-start,
                 'ttft_seconds': first, 'input_tokens': final.prompt_eval_count,
                 'output_tokens': final.eval_count, 'llm_calls': 1, 'tool_calls': 0,
                 'reasoning_leak_detected': bool(re.search(r'<think|the user|let me|hmm', content, re.I)),
                 'done_reason': final.done_reason})
    print(json.dumps(rows[-1]), flush=True)
Path(__file__).with_name('baseline.json').write_text(json.dumps({
    'scope': 'Native Ollama inference probe only; NOT the full workflow benchmark',
    'model': 'qwen3:4b', 'think': False, 'cases': rows}, indent=2), encoding='utf-8')
