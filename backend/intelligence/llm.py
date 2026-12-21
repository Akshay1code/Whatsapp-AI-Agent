from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama

from intelligence.prompts import CONTEXT_PROMPT, SYSTEM_PROMPT
from intelligence.schemas import ClassifiedBatch

from config.buffer_settings import CONTEXT_OUTPUT_RESERVE, CONTEXT_TOKEN_BUDGET, PRODUCTION_MODEL
from intelligence.retrieval.context_builder import redact, estimate_tokens
from time import perf_counter
from threading import local

timing = local()


class SafeChat(ChatOllama):
    def _generate(self, messages, **kwargs):
        safe = [m.model_copy(update={"content": redact(m.content)}) for m in messages]
        size = sum(estimate_tokens(m.content) + 20 for m in safe)
        if size + CONTEXT_OUTPUT_RESERVE > min(4096, CONTEXT_TOKEN_BUDGET):
            raise OverflowError("Prompt exceeds context budget")
        start = perf_counter()
        result = super()._generate(safe, **kwargs)
        timing.seconds = getattr(timing, "seconds", 0) + perf_counter() - start
        for generation in result.generations:
            if generation.message.response_metadata.get("done_reason") == "length":
                raise OverflowError("Incomplete model output")
        return result


llm = SafeChat(client_kwargs={"timeout": 120}, reasoning=False, num_predict=CONTEXT_OUTPUT_RESERVE, model=PRODUCTION_MODEL, temperature=0.1, num_ctx=4096,
                 callbacks=[], tags=[])
structured_llm = llm.with_structured_output(ClassifiedBatch, method="json_schema")
analysis_prompt = ChatPromptTemplate.from_messages([
    ("system", SYSTEM_PROMPT),
    ("human", CONTEXT_PROMPT),
])
analysis_chain = analysis_prompt | structured_llm


def analyze_message(context, latest_message):
    result = analysis_chain.invoke({"context": context, "latest_message": latest_message})
    return result.checked_metadata(latest_message)
