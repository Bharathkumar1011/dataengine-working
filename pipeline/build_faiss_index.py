# pipeline/build_faiss_index.py
import os
import json
import glob
import argparse
from typing import List, Dict, Any
import faiss

from utils.embeddings import embed_texts


def chunk_text(text: str, chunk_size: int = 900, overlap: int = 150) -> List[str]:
    text = (text or "").strip()
    if not text:
        return []
    chunks = []
    i = 0
    while i < len(text):
        chunk = text[i:i+chunk_size].strip()
        if len(chunk) >= 80:  # skip tiny junk chunks
            chunks.append(chunk)
        i += max(1, chunk_size - overlap)
    return chunks

def load_investor_json(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def build_index(scraped_dir: str, out_dir: str, embed_model: str, limit: int = 0):
    os.makedirs(out_dir, exist_ok=True)

    json_files = sorted(glob.glob(os.path.join(scraped_dir, "*.json")))
    if limit and limit > 0:
        json_files = json_files[:limit]

    all_texts: List[str] = []
    docstore: List[Dict[str, Any]] = []

    for fp in json_files:
        data = load_investor_json(fp)
        uuid = data.get("uuid")
        name = data.get("name")
        pages = data.get("scraped_pages", []) or []

        for pidx, page in enumerate(pages):
            content = (page.get("content") or "").strip()
            if not content:
                continue

            chunks = chunk_text(content)
            for cidx, ch in enumerate(chunks):
                all_texts.append(ch)
                docstore.append({
                    "uuid": uuid,
                    "name": name,
                    "source_type": page.get("source_type"),
                    "url": page.get("url"),
                    "final_url": page.get("final_url") or page.get("url"),
                    "title": page.get("title"),
                    "page_index": pidx,
                    "chunk_index": cidx,
                    "text": ch
                })

    if not all_texts:
        raise SystemExit(f"No text found in {scraped_dir}. Did cleaning/scraping run successfully?")

    print(f"Chunks to embed: {len(all_texts)}")

    emb = embed_texts(all_texts, model_name=embed_model)  # (N, D), normalized
    dim = emb.shape[1]

    index = faiss.IndexFlatIP(dim)  # cosine via normalized vectors
    index.add(emb)

    faiss_path = os.path.join(out_dir, "index.faiss")
    faiss.write_index(index, faiss_path)

    docstore_path = os.path.join(out_dir, "docstore.jsonl")
    with open(docstore_path, "w", encoding="utf-8") as f:
        for row in docstore:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    meta_path = os.path.join(out_dir, "meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({
            "chunks": len(all_texts),
            "dim": int(dim),
            "embed_model": embed_model,
            "scraped_dir": scraped_dir,
        }, f, ensure_ascii=False, indent=2)

    print("✅ FAISS index saved:")
    print(" -", faiss_path)
    print(" -", docstore_path)
    print(" -", meta_path)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--scraped_dir", default="cleaned_scraped_data")
    ap.add_argument("--out_dir", default="vector_store")
    ap.add_argument("--embed_model", default="sentence-transformers/all-MiniLM-L6-v2")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    build_index(args.scraped_dir, args.out_dir, args.embed_model, args.limit)
