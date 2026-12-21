from sentence_transformers import SentenceTransformer

model = SentenceTransformer(
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    device="cpu"
)

messages = [
    "Bhai kal cricket khelega kya?",
    "Let's play cricket tomorrow.",
    "Project submission kal hai.",
    "Professor ne assignment diya hai.",
    "Aaj dinner mein kya banaya?",
    "Kal ground book kar liya hai."
]

embeddings = model.encode(
    messages,
    normalize_embeddings=True
)

print("Embedding shape:", embeddings.shape)

query = "कल क्रिकेट खेलने जाना है क्या?"  

query_embedding = model.encode(
    [query],
    normalize_embeddings=True
)

scores = model.similarity(query_embedding, embeddings)[0]

ranked_results = sorted(
    zip(messages, scores),
    key=lambda item: float(item[1]),
    reverse=True
)

for message, score in ranked_results:
    print(f"{float(score):.4f} | {message}")