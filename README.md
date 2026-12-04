# AI_PR Review Agent

> An autonomous multi-agent system that automatically reviews GitHub Pull Requests using LangGraph orchestration, semantic memory, and specialized AI agents - delivering structured code reviews directly as PR comments.

[![Python](https://img.shields.io/badge/Python-3.11+-blue)](https://python.org)
[![LangGraph](https://img.shields.io/badge/LangGraph-latest-green)](https://langchain-ai.github.io/langgraph/)
[![FastAPI](https://img.shields.io/badge/FastAPI-latest-teal)](https://fastapi.tiangolo.com)
[![MongoDB](https://img.shields.io/badge/MongoDB-Database-green)](https://www.mongodb.com/)
[![Qdrant](https://img.shields.io/badge/Qdrant-VectorDB-red)](https://qdrant.tech/)

---

## What It Does

When a Pull Request is opened or updated on GitHub, this system:

1. **Fetches the PR diff** from GitHub and searches for similar past reviews
2. **Analyzes the changes** — what files changed, what was added/removed
3. **Detects bugs** — syntax errors, logical issues, security vulnerabilities, edge cases
4. **Reviews code style** — PEP 8, type hints, docstrings, naming conventions
5. **Synthesizes a final verdict** — APPROVE / REQUEST_CHANGES / NEEDS_DISCUSSION
6. **Posts a concise summary** directly as a PR comment on GitHub
7. **Stores the full review** in MongoDB and Qdrant for future context

---

## Architecture

![Architecture](https://raw.githubusercontent.com/VinayParmar555/RyzenDOC/main/Untitled-2026-05-31-1911.svg)

---

## Key Features

- **Multi-agent pipeline** — 4 specialized agents, each with a distinct role
- **Semantic memory** — Qdrant stores past reviews; similar PRs surface relevant context automatically
- **Two-stage retrieval** — Dense embeddings (Nemotron Embed 8B) + Nemotron Rerank 8B for better retrieval quality
- **Background processing** — FastAPI acknowledges the GitHub webhook immediately; the review runs asynchronously
- **Webhook security** — GitHub payloads are verified with an HMAC-SHA256 signature
- **Full observability** — Every agent run traced in LangSmith with latency breakdowns
- **Checkpointing** — SQLite-backed LangGraph state; failed reviews can resume mid-pipeline
- **Structured storage** — MongoDB with Beanie ODM stores full review history and acceptance rate analytics

---

## Tech Stack

| Layer | Technology |
|---|---|
| Agent Orchestration | LangGraph |
| LLM | NVIDIA Nemotron 3.5 Super VL (nvidia/nemotron-3.5-super-vl-120b-a12b) |
| Embeddings | NVIDIA Nemotron 3.5 Embed 8B |
| Reranking | NVIDIA Nemotron 3.5 Rerank 8B |
| Vector Store | Qdrant |
| Document Store | MongoDB + Beanie ODM |
| Checkpointing | SQLite |
| API | FastAPI |
| GitHub Integration | PyGithub |
| Observability | LangSmith |
| Containerization | Docker Compose |

---

## Project Structure

```
PR_ReviewAgent/
├── agents/
│   ├── diff_analyzer.py      # Agent 1 — PR diff analysis + past context
│   ├── bug_detector.py       # Agent 2 — Bug, security & edge case detection
│   ├── style_reviewer.py     # Agent 3 — PEP 8, type hints, docstrings
│   └── judge.py              # Agent 4 — Synthesize, verdict, post comment
├── graph/
│   ├── workflow.py           # LangGraph state machine + SQLite checkpointing
│   └── background.py         # Async background review task
├── memory/
│   ├── mongo_store.py        # MongoDB CRUD operations
│   └── qdrant_store.py       # Qdrant vector store + dense search + rerank
├── schema/
│   ├── state.py              # PRReviewState — Pydantic LangGraph state
│   └── review.py             # PRReview — Beanie document model
├── tools/
│   ├── github_tools.py       # GitHub API — fetch diff, post comments
│   └── github_utils.py       # Webhook signature verification
├── utils/
│   └── llm.py                # Shared LLM client, retries, diff truncation
├── evaluation/               # Evaluation dataset, evaluators and runner
├── tests/                    # Unit tests
├── main.py                   # FastAPI endpoints
├── docker-compose.yml
├── DockerFile
├── .dockerignore
├── requirements.txt
└── .env.example
```

---

## Getting Started

### Prerequisites

- Python 3.11+
- Docker & Docker Compose
- ngrok (for local webhook testing)

### 1. Clone the repository

```bash
git clone https://github.com/VinayParmar555/PR_ReviewAgent.git
cd PR_ReviewAgent
```

### 2. Set up environment variables

```bash
cp .env.example .env
```

Fill in your API keys in `.env`:

```env
NVIDIA_API_KEY=your_nvidia_api_key
GITHUB_TOKEN=your_github_pat
GITHUB_WEBHOOK_SECRET=a_random_secret_you_choose
MONGO_URI=mongodb://admin:admin@mongodb:27017
QDRANT_URL=http://vector-db:6333
LANGCHAIN_API_KEY=your_langsmith_key
LANGCHAIN_TRACING_V2=true
LANGCHAIN_PROJECT=pr-review-agent
```

Notes:

- `mongodb` and `vector-db` are the Docker Compose service names, which is what the API container uses to reach them. If you run the API outside Docker, use `localhost` instead.
- Set `LANGCHAIN_TRACING_V2=false` if you don't use LangSmith.
- The model names can be overridden with `LLM_MODEL`, `EMBED_MODEL` and `RERANK_MODEL` (see `.env.example`).

### 3. Start with Docker

```bash
docker compose up --build
```

The API is published on `http://localhost:8002` (container port 8000).

### 4. Set up GitHub Webhook

```bash
# Expose local server (host port 8002)
ngrok http 8002
```

GitHub -> Repository -> Settings -> Webhooks -> Add webhook:
- **Payload URL:** `https://your-ngrok-url/webhook/github`
- **Content type:** `application/json`
- **Secret:** the same value as `GITHUB_WEBHOOK_SECRET` in your `.env`
- **Events:** Pull requests

The free ngrok URL changes every time ngrok restarts, so update the Payload URL when that happens.

### 5. Raise a PR and watch the magic

Open a Pull Request on your repository — the agent will automatically post a review comment on it.

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Health check |
| `POST` | `/webhook/github` | GitHub webhook receiver |
| `GET` | `/review/{owner}/{repo}/{pr}` | Manually trigger a review |
| `GET` | `/stats` | Review history & acceptance rate |

### Manual trigger example

```bash
curl http://localhost:8002/review/VinayParmar555/PR_ReviewAgent/3
```

---

## Observability

All agent runs are traced in LangSmith, with a latency breakdown per node:

```
LangGraph
  ├── diff_analyzer    (GitHub API + Nemotron embedding & rerank + LLM)
  ├── bug_detector     (LLM analysis)
  ├── style_reviewer   (LLM analysis)
  └── judge            (2x LLM + MongoDB + Qdrant)
```

---

## Future Improvements

- **Inline comments** — Post line-specific comments instead of general PR comments
- **Multi-language support** — Extend style reviewer to JavaScript, Go, Java
- **Dashboard** — React frontend for review history and analytics

---

## License

MIT License — see [LICENSE](LICENSE) for details.
