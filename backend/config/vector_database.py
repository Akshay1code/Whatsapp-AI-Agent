import os

import chromadb

VECTOR_DATABASE_PATH = os.getenv("VECTOR_DATABASE_PATH", "./data/chroma")
VECTOR_COLLECTION_NAME = os.getenv("VECTOR_COLLECTION_NAME", "whatsapp_messages")

client = chromadb.PersistentClient(path=VECTOR_DATABASE_PATH)
collection = client.get_or_create_collection(
    name=VECTOR_COLLECTION_NAME,
    configuration={"hnsw": {"space": "cosine"}},
    metadata={"description": "Rebuildable WhatsApp semantic index"},
)
