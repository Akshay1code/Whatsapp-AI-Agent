from pathlib import Path
import os

from dotenv import load_dotenv

import chromadb

BACKEND = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND / ".env")


def resolve_vector_path(value):
    return (BACKEND / Path(value).expanduser()).resolve()


VECTOR_DATABASE_PATH = str(resolve_vector_path(os.getenv("VECTOR_DATABASE_PATH", "./data/chroma")))
VECTOR_COLLECTION_NAME = os.getenv("VECTOR_COLLECTION_NAME", "whatsapp_messages")

client = chromadb.PersistentClient(path=VECTOR_DATABASE_PATH)
collection = client.get_or_create_collection(
    name=VECTOR_COLLECTION_NAME,
    configuration={"hnsw": {"space": "cosine"}},
    metadata={"description": "Rebuildable WhatsApp semantic index"},
)
