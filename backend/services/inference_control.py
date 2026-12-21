import threading

from config.buffer_settings import LLM_MAX_CONCURRENCY

INFERENCE_LOCK = threading.BoundedSemaphore(max(1, LLM_MAX_CONCURRENCY))
