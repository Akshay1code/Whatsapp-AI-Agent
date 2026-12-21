"""Process-local CPU embedding model."""
from functools import lru_cache

from sentence_transformers import SentenceTransformer

MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


@lru_cache(maxsize=1)
def get_embedding_model():
    # Lazy + cached means one model per worker process, and never on the GPU.
    return SentenceTransformer(MODEL_NAME, device="cpu")


def embed_texts(texts):
    embeddings = get_embedding_model().encode(
        list(texts), normalize_embeddings=True, convert_to_numpy=True
    )
    if embeddings.ndim != 2 or embeddings.shape[1] != 384:
        raise ValueError(f"Expected 384-dimensional embeddings, got {embeddings.shape}")
    return embeddings.tolist()
