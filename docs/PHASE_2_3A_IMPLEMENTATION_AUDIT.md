# RepoMind — Phase 2.3A: Persistent Code Chunks, Embeddings & Incremental Indexing Implementation Audit

**Date:** 2026-11-12  
**Scope:** Existing Code Indexing, Chunk Storage, Embedding Persistence, Incremental Synchronization & Retrieval Architecture  
**Target Environment:** Python 3.14.6, FastAPI, SQLAlchemy (SQLite/PostgreSQL), Local Ollama (`llama3.2:latest`), Local Deterministic Embedding Provider (`HybridEmbeddingProvider`)  
**Status:** Step 1 Mandatory Existing-System Audit Complete

---

## 1. Executive Summary

This audit evaluates RepoMind's existing code indexing and semantic retrieval architecture prior to implementing Phase 2.3A.

The objective of Phase 2.3A is to ensure that:
1. Code chunks and their embedding vectors are persistently stored in the database.
2. Embeddings are generated once and reused across subsequent runs and retrieval queries.
3. Unchanged files are detected via content hashes and skipped (neither re-chunked nor re-embedded).
4. Modified files are incrementally re-indexed, with stale chunks safely pruned.
5. Deleted files have their obsolete chunks and embeddings removed cleanly.
6. Retrieval evaluates candidates across the complete eligible indexed repository, removing the unindexed `limit(250)` blind spot.

---

## 2. Mandatory Audit Findings (The 9 Core Questions)

### Question 1: Are chunks already stored persistently?
**Yes.**  
Code chunks are persistently stored in the `code_chunks` table (`backend/app/models/code_chunk.py`).  
The table schema contains:
- `id`: Integer primary key (indexed)
- `repository_id`: Foreign key to `repositories.id` (CASCADE, indexed)
- `file_path`: VARCHAR(500) (indexed)
- `language`: VARCHAR(50) (indexed)
- `start_line`: Integer (default 1)
- `end_line`: Integer (default 1)
- `chunk_hash`: VARCHAR(64) SHA-256 of the chunk text (indexed)
- `content`: Text of the chunk
- `commit_sha`: VARCHAR(40) (stores the GitHub blob SHA)
- `embedding`: JSON / PostgreSQL JSONB column storing the vector
- `indexed_at`: TIMESTAMP WITH TIME ZONE
- `source_type`: VARCHAR(50) (default `'code'`, indexed)
- `document_id`: VARCHAR(100)
- `source_url`: VARCHAR(500)
- `chunk_metadata`: JSON / PostgreSQL JSONB column

In `repomind.db`, there are currently **177,193 persistent chunk records** stored across multiple repositories.

### Question 2: Are embeddings already stored, or regenerated during retrieval?
**Embeddings are already stored on chunks and reused during retrieval.**
- During code indexing (`CodeIndexingService.index_repository_code`, lines 166–184), `emb = await self.embedding_service.get_embedding(chunk.content)` is generated and saved directly into `CodeChunk.embedding`.
- During retrieval (`CodeIntelligenceService.search_code` and `RAGService.retrieve_evidence`), `chunk.embedding` is loaded from the database and passed to `EmbeddingService.hybrid_relevance_score(..., content_embedding=chunk.embedding)`. Embeddings are **not** recomputed for code chunks during retrieval.
- *Exception:* In issue duplicate detection (`backend/app/routers/issues.py`), issue embeddings are *not* stored; they are regenerated on the fly per request.

### Question 3: Where are embeddings stored and in what format?
**In the `code_chunks.embedding` column.**
- **SQLAlchemy Type:** `Column(JSON().with_variant(JSONB, "postgresql"), nullable=True)`
- **SQLite Format:** Serialized JSON text string representing a 1D float array, e.g. `"[0.0883, -0.1767, ...]"`.
- **PostgreSQL Format:** Native `JSONB` array of floats.
- **Dimensionality:** 128 float values when using the default `local`/`hybrid` provider (`EMBEDDING_DIM = 128`), or 768 / 1536 when using Ollama (`nomic-embed-text`) or external models.

### Question 4: Does the database store file paths, content hashes, chunk positions and embedding metadata?
- **File Paths:** Yes (`CodeChunk.file_path`).
- **Chunk Positions:** Yes (`CodeChunk.start_line`, `CodeChunk.end_line`).
- **Content Hashes:** Partially. `CodeChunk.chunk_hash` stores the SHA-256 hash of the *chunk* content. However, **there is currently no file-level content hash** (`file_hash` / `file_sha256`) stored in `CodeChunk` or on any file tracking record.
- **Embedding Metadata:** Incomplete. Currently, `CodeChunk` does not explicitly record `embedding_provider`, `embedding_model`, `embedding_dim`, or `embedding_version`. `chunk_metadata` only stores `{"file_path": path, "size": len(chunk.content)}`. If the system embedding configuration changes, there is no mechanism to detect dimension or model mismatch on existing chunks.

### Question 5: Does indexing process every file again when a repository is ingested?
**Yes.**  
In `CodeIndexingService.index_repository_code` (lines 142–163):
1. For every file returned by GitHub's tree API up to `MAX_INDEXED_FILES_PER_REPO`, the service calls GitHub API (`get_file_content`) over HTTP, even if the file is completely unchanged.
2. It splits the file into chunks again.
3. For each chunk, it checks `db.query(CodeChunk).filter(CodeChunk.chunk_hash == chunk.chunk_hash).first()`.
4. It only skips embedding if a chunk's hash already exists.
5. However, it does not perform file-level change detection, consuming GitHub API rate limits on every run.

### Question 6: What happens when a file is modified, added or deleted?
- **Added File:** New chunks are generated, embedded, and added to `code_chunks`. (Works, but subject to file-count cap).
- **Modified File (Severe Defect):** New chunks with new `chunk_hash`es are inserted into `code_chunks`. However, **the old chunks for that file path are never deleted**. The database retains both the obsolete chunks and the new chunks simultaneously, creating duplicate, conflicting evidence and corrupting search citations.
- **Deleted File (Severe Defect):** If a file is deleted from the repository, its obsolete chunks are **never deleted from `code_chunks`**. They persist indefinitely as ghost chunks.

### Question 7: Why is retrieval restricted to 250 candidates?
In `rag_service.py` (line 290) and `code_intelligence_service.py` (line 55):
```python
candidates = chunk_query.limit(250).all()
```
The candidate limit was implemented as a safety guard to prevent loading thousands of chunk rows into Python memory when computing in-memory `hybrid_relevance_score()`.  
However, because the SQL query lacks an `ORDER BY` clause, SQLite/PostgreSQL returns the first 250 rows in primary key insertion order. In Repo 1 (64,338 chunks), these 250 rows represent only the first 30 files in `.devcontainer/` and `.github/workflows`. **The remaining 64,088 chunks across 15,329 files are permanently invisible to search and RAG.**

### Question 8: Does the application actually use PostgreSQL, SQLite, or both?
**Both are supported, but SQLite is the active runtime default.**
- `DATABASE_URL: str = "sqlite:///./repomind.db"` in `backend/app/config.py`.
- `backend/app/database.py` dynamically handles dialect differences:
  - SQLite: `connect_args["check_same_thread"] = False`, `PRAGMA foreign_keys=ON`.
  - PostgreSQL: uses `JSONB` for JSON columns and `TIMESTAMP WITH TIME ZONE`.
  - In-code schema upgrade routines (`_ensure_code_chunk_rag_columns`, `migrate_user_ownership`) support both SQLite and PostgreSQL syntax.

### Question 9: Are there existing duplicate records or indexing inconsistencies?
**Yes.**
1. **Status vs. Table Count Discrepancy:** In Repo 1 (`github/gh-aw-mcpg`), `code_index_statuses` reports `indexed_chunks = 1849`, but `code_chunks` contains 64,338 rows. This occurred because issue and PR comments were injected into `code_chunks` without incrementing status records.
2. **Missing Core Code in FastAPI:** In Repo 7 (`fastapi/fastapi`), only 68 chunks exist in `code_chunks`. 0 python files in `fastapi/*.py` exist in the index because the 150-file alphabetical limit was exhausted by `.github/` and `docs/`.

---

## 3. Existing Reusable Components

The existing codebase contains well-designed components that must be preserved and reused:

| Component | File | Reusable Capability |
| :--- | :--- | :--- |
| `CodeChunker` | `app/services/code_chunker.py` | Line-aware and recursive syntax splitting with language detection, line offset tracking, and SHA-256 chunk hashing. |
| `EmbeddingService` | `app/services/embedding_service.py` | Multi-provider architecture (`local`/`hybrid`, `ollama`, `gemini`), subword identifier tokenization, concept synonym mapping, and L2 normalization. |
| `HybridEmbeddingProvider` | `app/services/embedding_service.py` | 128-dimensional deterministic subword hashing with cosine similarity. |
| `CodeChunk` Model | `app/models/code_chunk.py` | Existing table schema with JSON/JSONB embedding column, language, start/end lines, chunk hash, and relationship to `Repository`. |
| `CodeIndexStatus` Model | `app/models/code_index_status.py` | Repository indexing state tracking (`not_indexed`, `indexing`, `indexed`, `partially_indexed`, `failed`). |
| In-Code Schema Migration | `app/database.py` | Inspects database columns at connection time and applies safe `ALTER TABLE` statements without destructive migrations. |

---

## 4. Key Architectural Risks

1. **GitHub API Rate Limits:** Fetching files one by one (150 calls) exhausts unauthenticated rate limits (60/hr) within 45 seconds. Content-aware indexing must check hashes before requesting content.
2. **Transaction Safety during Incremental Replacement:** If a file's new chunks fail to embed, the old chunks must not be deleted. Replacement must occur atomically within a transaction or nested savepoint (`db.begin_nested()`).
3. **Ghost / Stale Chunks:** If file deletion or modification logic does not scope deletes by `(repository_id, file_path, source_type='code')`, it could accidentally delete other repositories' chunks or issue documentation chunks.
4. **Embedding Compatibility:** If chunks were embedded with a 128-dimensional vector, and the user switches to a 768-dimensional model (or vice-versa), vector similarity calculations will fail or produce mathematical nonsense unless dimension mismatches are detected and handled.

---

## 5. Minimal Implementation Plan

### Step 2: Persistent Embedding Metadata
Extend `CodeChunk` with nullable metadata columns:
- `file_hash`: VARCHAR(64) SHA-256 of the entire normalized file content.
- `embedding_provider`: VARCHAR(50) (e.g. `'local'`, `'ollama'`).
- `embedding_model`: VARCHAR(100) (e.g. `'all-MiniLM-L6-v2'`).
- `embedding_dim`: INTEGER (e.g. 128).
- `embedding_version`: VARCHAR(30) (e.g. `'1.0'`).
Add automated schema migration hook in `database.py` (`_ensure_code_chunk_embedding_columns`) supporting both SQLite and PostgreSQL.

### Step 3: Incremental Indexing Engine
Refactor `CodeIndexingService.index_repository_code`:
1. **Discovery:** Retrieve file tree from GitHub. Compare file `path` and Git blob `sha` against existing database records for this repository.
2. **File Classification:**
   - **Unchanged:** Blob SHA matches previous record AND file content hash matches. Existing chunks and embeddings are preserved; no GitHub content fetch or embedding generation occurs.
   - **New:** File path does not exist in the index. Fetch content, calculate `file_hash`, chunk, embed, and insert.
   - **Modified:** Blob SHA or content hash differs. Fetch content, generate replacement chunks and embeddings in memory, and atomically delete old chunks and insert new chunks within a single transaction.
   - **Deleted:** File paths in `code_chunks` that no longer exist in the GitHub tree are safely purged.
3. **Dimension / Model Validation:** If an existing chunk's `embedding` is `None` or has a dimension mismatch with the current `EmbeddingService`, regenerate only that embedding without discarding chunk metadata.
4. **Source Code Prioritization:** Prioritize programming languages (`.py`, `.ts`, `.js`, `.go`, `.rs`, `.java`, etc.) ahead of documentation and configuration directories to ensure core framework logic is indexed.

### Step 4: Retrieval Beyond the 250-Candidate Limit
Refactor candidate selection in `RAGService.retrieve_evidence` and `CodeIntelligenceService.search_code`:
1. Parse query terms, code identifiers, and concept synonyms.
2. Use database-level pre-filtering with `or_(*conditions)` on `CodeChunk.content` and `CodeChunk.file_path` across the **complete repository**.
3. Rank filtered candidates using `hybrid_relevance_score()`.
4. Ensure all chunks in the repository are reachable based on relevance, eliminating the unindexed `limit(250)` truncation.

---

*Report prepared autonomously following code inspection and test suite verification.*
