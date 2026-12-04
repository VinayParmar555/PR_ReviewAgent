from dotenv import load_dotenv
load_dotenv()
import os
import uuid
import httpx
from openai import OpenAI
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams, PointStruct

# ── Clients ────────────────────────────────────────────────────────
# api_key=None is fine for a local Qdrant; set QDRANT_API_KEY for Qdrant Cloud.
qdrant = QdrantClient(url=os.getenv("QDRANT_URL"), api_key=os.getenv("QDRANT_API_KEY"))

NVIDIA_API_KEY = os.getenv("NVIDIA_API_KEY")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nvidia/nemotron-3.5-embed-8b")
RERANK_MODEL = os.getenv("RERANK_MODEL", "nvidia/nemotron-3.5-rerank-8b")
RERANK_URL = os.getenv(
    "RERANK_URL",
    f"https://ai.api.nvidia.com/v1/retrieval/{RERANK_MODEL}/reranking",
)

# Embeddings go through the OpenAI-compatible /v1/embeddings endpoint.
embed_client = OpenAI(
    api_key=NVIDIA_API_KEY,
    base_url=os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
    max_retries=3,
    timeout=60,
)

# New collection name: vectors from a different embedding model are NOT compatible
# with the old Gemini ones (3072-d), so we never write into the old collection.
COLLECTION_NAME = os.getenv("QDRANT_COLLECTION", "pr_reviews_nemotron")
VECTOR_SIZE = 4096  # native dimension of nvidia/nemotron-3.5-embed-8b


def embed_text(text: str, input_type: str) -> list:
    """Embed text with Nemotron.

    input_type MUST be "passage" when indexing and "query" when searching;
    mixing them up causes large drops in retrieval accuracy.
    """
    response = embed_client.embeddings.create(
        model=EMBED_MODEL,
        input=[text],
        encoding_format="float",
        extra_body={"input_type": input_type, "modality": ["text"], "truncate": "END"},
    )
    return response.data[0].embedding


def rerank(query: str, docs: list, top_n: int = 3) -> list:
    """Return the indexes of the top_n passages, most relevant first.

    The hosted reranker returns raw logits ("rankings": [{"index", "logit"}]),
    not 0-1 relevance scores.
    """
    response = httpx.post(
        RERANK_URL,
        headers={"Authorization": f"Bearer {NVIDIA_API_KEY}", "Accept": "application/json"},
        json={
            "model": RERANK_MODEL,
            "query": {"text": query},
            "passages": [{"text": d} for d in docs],
            "truncate": "END",
        },
        timeout=60,
    )
    response.raise_for_status()
    rankings = sorted(response.json()["rankings"], key=lambda r: r["logit"], reverse=True)
    return [r["index"] for r in rankings[:top_n]]


def init_qdrant():
    """Create collection if not exists; fail loudly if its vector size is wrong."""
    if not qdrant.collection_exists(COLLECTION_NAME):
        qdrant.create_collection(
            collection_name=COLLECTION_NAME,
            vectors_config=VectorParams(
                size=VECTOR_SIZE,
                distance=Distance.COSINE
            )
        )
        print(f"Collection '{COLLECTION_NAME}' created")
        return

    size = qdrant.get_collection(COLLECTION_NAME).config.params.vectors.size
    if isinstance(size, int) and size != VECTOR_SIZE:
        raise RuntimeError(
            f"Qdrant collection '{COLLECTION_NAME}' has vector size {size}, "
            f"but the embedding model produces {VECTOR_SIZE}. "
            f"Use a new collection name (QDRANT_COLLECTION) or recreate it."
        )


def store_review(state) -> str:
    """Store PR review in Qdrant for semantic search"""
    init_qdrant()

    # Embed - summary + diff analysis combined (indexing side -> "passage")
    text_to_embed = f"""
    PR: {state.repo_name} #{state.pr_number}
    Analysis: {state.diff_analysis}
    Summary: {state.review_summary}
    """

    vector = embed_text(text_to_embed, "passage")
    point_id = str(uuid.uuid4())

    qdrant.upsert(
        collection_name=COLLECTION_NAME,
        points=[
            PointStruct(
                id=point_id,
                vector=vector,
                payload={
                    "pr_url": state.pr_url,
                    "pr_number": state.pr_number,
                    "repo_name": state.repo_name,
                    "review_summary": state.review_summary,
                    "final_review": state.final_review,
                    "comments_posted": state.comments_posted
                }
            )
        ]
    )
    return point_id


def search_similar_reviews(query: str, k: int = 10) -> list:
    """Search similar past reviews: dense vector search, then Nemotron rerank."""
    init_qdrant()

    # Dense search (query side -> "query")
    query_vector = embed_text(query, "query")
    results = qdrant.query_points(
        collection_name=COLLECTION_NAME,
        query=query_vector,
        limit=k
    ).points

    if not results:
        return []

    # Rerank with Nemotron
    docs = [r.payload["review_summary"] for r in results]
    top_indexes = rerank(query, docs, top_n=3)

    return [results[i].payload for i in top_indexes]
