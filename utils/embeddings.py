from sentence_transformers import SentenceTransformer
import numpy as np
from typing import List, Dict

_MODELS: Dict[str, SentenceTransformer] = {}

def get_embedder(model_name: str = "sentence-transformers/all-MiniLM-L6-v2") -> SentenceTransformer:
    model_name = (model_name or "").strip() or "sentence-transformers/all-MiniLM-L6-v2"
    if model_name not in _MODELS:
        _MODELS[model_name] = SentenceTransformer(model_name)
    return _MODELS[model_name]

def embed_texts(texts: List[str], model_name: str = "sentence-transformers/all-MiniLM-L6-v2") -> np.ndarray:
    if not texts:
        return np.zeros((0, 384), dtype="float32")  # safe default; dim may vary by model

    model = get_embedder(model_name)

    # Normalize embeddings => cosine similarity works with IndexFlatIP
    emb = model.encode(
        texts,
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    return np.asarray(emb, dtype="float32")
