# Discovery before further changes

Installed: Ollama server/CLI 0.32.15, Python ollama 0.6.5,
langchain-ollama 1.2.0, langchain-core 1.9.5, langchain 1.7.0,
pydantic 2.14.4. Native `reasoning=False` maps to `think=False`.

The installed qwen3:4b template unconditionally opens `<think>` at the
assistant generation boundary. A previous actual non-thinking request
returned reasoning-like prose (12.386 seconds, 16 input and 256 output
tokens). The template needs investigation before trusting the native switch.

Current workflow already has partial routing from earlier edits. Greetings
skip model/tool calls but the service still performs MongoDB operations and
acquires the shared inference semaphore. All other tool-enabled queries
expose the entire read-tool allowlist to one planning call. No forced
tool_choice exists. A single plan cannot resolve names and then use returned
IDs in a dependent retrieval call. Analytics has no dedicated count tool.

Prompts are built in intelligence/assistant_workflow.py. The answer prompt
receives unbounded serialized tool results after the question. Session
history is saved but never passed into the workflow. Existing budgeted
context and semantic search utilities are used elsewhere, not integrated
into this assistant answer path.

The endpoint and frontend use complete JSON responses, not streaming.
Assistant.jsx renders stored content directly and displays tools_used.
Current final_answer removes think tags but does not detect untagged
reasoning-like prefixes. The renderer relies entirely on backend filtering.

No application behavior was changed during this discovery pass. The native
inference probe is explicitly not a full workflow baseline. The requested
synthetic dataset, grounding scores, workflow timing, and regressions remain
to be implemented. No Git repository exists at the workspace root.
