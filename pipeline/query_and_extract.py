# pipeline/query_and_extract.py
from dotenv import load_dotenv
load_dotenv()

import os
import json
import argparse
from typing import List, Dict, Any
import faiss

from utils.embeddings import embed_texts
from utils.llm_client import LLMClient
from utils.prompts import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE


def load_docstore(path: str) -> List[Dict[str, Any]]:
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def build_context(hits_by_field: Dict[str, List[Dict[str, Any]]], max_chars: int = 9000) -> str:
    seen = set()
    blocks = []
    for field, hits in hits_by_field.items():
        blocks.append(f"\n===== FIELD: {field} =====\n")
        for h in hits:
            key = (
                h.get("uuid"),
                h.get("final_url") or h.get("url"),
                h.get("chunk_index"),
                (h.get("text") or "")[:120],
            )
            if key in seen:
                continue
            seen.add(key)

            blocks.append(
                f"({h.get('source_type')}) {h.get('title') or ''} | {h.get('final_url') or h.get('url')}\n"
                f"\"{h.get('text')}\""
            )
    out = "\n\n".join(blocks)
    return out[:max_chars]


def strip_code_fences(s: str) -> str:
    s = (s or "").strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        if "```" in s:
            s = s.rsplit("```", 1)[0]
    return s.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uuid", required=True, help="Investor UUID to extract for (must exist in docstore)")
    ap.add_argument("--vector_dir", default="vector_store")
    ap.add_argument("--embed_model", default="sentence-transformers/all-MiniLM-L6-v2")
    ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--out", default="extractions.jsonl")
    ap.add_argument("--max_tokens", type=int, default=1200)
    args = ap.parse_args()

    docstore_path = os.path.join(args.vector_dir, "docstore.jsonl")
    docstore = load_docstore(docstore_path)

    uuid_rows = [r for r in docstore if r.get("uuid") == args.uuid]
    if not uuid_rows:
        raise SystemExit(f"UUID not found in docstore: {args.uuid}")

    name = uuid_rows[0].get("name") or ""

    # mini index per-uuid
    texts = [r["text"] for r in uuid_rows]
    emb = embed_texts(texts, model_name=args.embed_model)
    dim = emb.shape[1]
    mini = faiss.IndexFlatIP(dim)
    mini.add(emb)

    queries = {
        "ticket_size": "cheque size ticket size minimum investment amount per investment commitment",
        "fund_size": "AUM fund size corpus assets under management total capital raised raise Rs crore",
        "stage_focus": "stage focus seed early stage growth stage late stage pre-IPO strategy",
        "sector_focus": "sector focus industry focus invests in sectors themes real estate private equity credit",
        # ✅ IMPORTANT: no Mumbai / no hardcoding
        "location": "headquarters registered office corporate office address based in located in city state country",
    }

    hits_by_field: Dict[str, List[Dict[str, Any]]] = {}
    for field, q in queries.items():
        q_emb = embed_texts([q], model_name=args.embed_model)
        D, I = mini.search(q_emb, args.k)

        hits = []
        for idx in I[0]:
            if idx < 0:
                continue
            hits.append(uuid_rows[int(idx)])
        hits_by_field[field] = hits

    context = build_context(hits_by_field)

    user_prompt = USER_PROMPT_TEMPLATE.format(uuid=args.uuid, name=name, context=context)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    client = LLMClient(model="meta-llama/llama-4-maverick-17b-128e-instruct")
    resp = client.chat(messages, temperature=0.0, max_tokens=args.max_tokens)

    clean = strip_code_fences(resp)

    try:
        parsed = json.loads(clean)
    except Exception:
        raise SystemExit("LLM did not return valid JSON. Raw response:\n" + resp)

    with open(args.out, "a", encoding="utf-8") as f:
        f.write(json.dumps(parsed, ensure_ascii=False) + "\n")

    print("✅ Extraction written to", args.out)
    print(json.dumps(parsed, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
