from __future__ import annotations

from pathlib import Path

import chromadb
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.config import CHROMA_DIR, COLLECTION_NAME, FOLDER_TYPES, KB_ROOT, RETRIEVE_K
from app.documents import iter_docx, load_docx_text
from app.errors import KnowledgeError
from app.logging_setup import get_logger
from app.models import EvidenceHit

log = get_logger()

_splitter = RecursiveCharacterTextSplitter(
    chunk_size=1100,
    chunk_overlap=180,
    separators=["\n\n", "\n", ". ", " | ", " "],
)


def _client() -> chromadb.PersistentClient:
    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(CHROMA_DIR))


def collection():
    return _client().get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=DefaultEmbeddingFunction(),
        metadata={"hnsw:space": "cosine"},
    )


def collection_count() -> int:
    try:
        return collection().count()
    except Exception:
        return 0


def reset_collection() -> None:
    client = _client()
    try:
        client.delete_collection(COLLECTION_NAME)
    except Exception:
        pass


def discover_kb_root() -> Path:
    if KB_ROOT.exists():
        return KB_ROOT
    matches = list(Path(__file__).resolve().parents[1].glob("Documents_team-zero*/**/Capability_docs"))
    if matches:
        return matches[0].parent
    raise FileNotFoundError("Could not find Documents_team-zero knowledge folder.")


def document_type_for(path: Path, kb_root: Path) -> str:
    try:
        folder = path.relative_to(kb_root).parts[0]
    except ValueError:
        folder = path.parent.name
    return FOLDER_TYPES.get(folder, "other")


def ingest_knowledge_base(rebuild: bool = False) -> dict[str, int]:
    kb_root = discover_kb_root()
    log.info("ingest.start rebuild=%s root=%s", rebuild, kb_root)
    if rebuild:
        reset_collection()
    col = collection()
    existing = set(col.get().get("ids") or [])
    files = iter_docx(kb_root)
    added_chunks = 0
    skipped_files = 0
    ingested_files = 0
    for path in files:
        rel = path.relative_to(kb_root).as_posix()
        prefix = rel.replace(" ", "_")
        if any(eid.startswith(prefix + "::") for eid in existing):
            skipped_files += 1
            continue
        try:
            text = load_docx_text(path)
        except Exception as exc:
            log.warning("ingest.skip file=%s error=%s", path.name, exc)
            skipped_files += 1
            continue
        if len(text) < 40:
            skipped_files += 1
            continue
        chunks = _splitter.split_text(text)
        ids = []
        documents = []
        metadatas = []
        doc_type = document_type_for(path, kb_root)
        for index, chunk in enumerate(chunks):
            chunk_id = f"{prefix}::{index}"
            if chunk_id in existing:
                continue
            ids.append(chunk_id)
            documents.append(chunk)
            metadatas.append(
                {
                    "document_id": rel,
                    "filename": path.name,
                    "document_type": doc_type,
                    "chunk_index": index,
                }
            )
        if ids:
            col.add(ids=ids, documents=documents, metadatas=metadatas)
            added_chunks += len(ids)
            ingested_files += 1
        else:
            skipped_files += 1
    stats = {
        "files_seen": len(files),
        "files_ingested": ingested_files,
        "files_skipped": skipped_files,
        "chunks_added": added_chunks,
        "chunks_total": col.count(),
    }
    log.info("ingest.done %s", stats)
    return stats


def retrieve(
    query: str,
    k: int = RETRIEVE_K,
    document_types: tuple[str, ...] | None = None,
    exclude_document_ids: set[str] | None = None,
) -> list[EvidenceHit]:
    col = collection()
    if col.count() == 0:
        log.warning("retrieve.skip empty collection query_chars=%s", len(query))
        return []
    where = None
    if document_types:
        if len(document_types) == 1:
            where = {"document_type": document_types[0]}
        else:
            where = {"document_type": {"$in": list(document_types)}}
    kwargs = {
        "query_texts": [query],
        "n_results": max(k * 3, k),
        "include": ["documents", "metadatas", "distances"],
    }
    if where:
        kwargs["where"] = where
    try:
        result = col.query(**kwargs)
    except Exception as exc:
        raise KnowledgeError(f"Retrieval failed: {exc}", step="retrieve") from exc
    hits: list[EvidenceHit] = []
    docs = (result.get("documents") or [[]])[0]
    metas = (result.get("metadatas") or [[]])[0]
    dists = (result.get("distances") or [[]])[0]
    exclude = exclude_document_ids or set()
    seen: set[str] = set()
    for text, meta, dist in zip(docs, metas, dists):
        meta = meta or {}
        doc_id = str(meta.get("document_id") or meta.get("filename") or "")
        if doc_id in exclude:
            continue
        excerpt = (text or "").strip()
        key = f"{doc_id}:{excerpt[:80]}"
        if key in seen:
            continue
        seen.add(key)
        similarity = max(0.0, 1.0 - float(dist or 1.0))
        hits.append(
            EvidenceHit(
                source=str(meta.get("filename") or doc_id),
                document_type=str(meta.get("document_type") or "other"),
                excerpt=excerpt[:900],
                relevance=round(similarity, 3),
            )
        )
        if len(hits) >= k:
            break
    log.info("retrieve.ok hits=%s query_chars=%s types=%s", len(hits), len(query), document_types)
    return hits


def list_sample_rfps() -> list[Path]:
    kb_root = discover_kb_root()
    rfp_dir = kb_root / "Past_rfps"
    if not rfp_dir.exists():
        return []
    return iter_docx(rfp_dir)


if __name__ == "__main__":
    stats = ingest_knowledge_base()
    print(stats)
