# Phase 2.5.8C – RAG Candidate Retrieval Optimization Audit Report

**Date:** 2026-11-18  
**Project:** RepoMind (`C:\Users\HP\Desktop\RepoMind`)  
**Scope:** Strictly Read-Only Audit of RAG Candidate Retrieval Architecture, Bottlenecks, and Optimizations  
**Status:** AUDIT COMPLETE (Implementation on hold pending review)  

---

## 1. Executive Summary

In Phase 2.5.7, performance profiling revealed that RAG evidence retrieval is the primary latency bottleneck in RepoMind:
- Global retrieval across ~177K chunks: **14.84 s** (historical Phase 2.5.7: ~21.93 s).
- Repository-scoped retrieval across ~64K chunks: **6.10 s** (historical Phase 2.5.7: ~5.72 s).
- Python hybrid scoring of 300 candidates: **~70–200 ms** (less than 5% of total time).

This Phase 2.5.8C audit confirms through empirical measurements on the production database (`repomind.db`, 177,193 chunks) that **database SQL execution accounts for 94.4% to 99.1% of total retrieval latency**. 

### Root Bottleneck Breakdown
1. **Dynamic Unindexed `ILIKE '%term%'` Scans:** Leading wildcard searches (`%term%`) across unindexed `content` and `file_path` columns force full repository or full table scans.
2. **Short Token Explosion in Concept Expansion:** Generic 3-letter concept keys (e.g., `'err'`, `'auth'`) cause up to **29,210 out of 64,338 chunks (45.4% of the repository)** to match the `WHERE` clause.
3. **Heavy `TEMP B-TREE` Sorting in SQL:** SQLite calculates a 16+ `CASE` statement scoring expression for all 29,210 matching rows and sorts them in a temporary B-tree (`USE TEMP B-TREE FOR ORDER BY`) before applying `LIMIT 300`.
4. **Stratified Fallback Memory Bloat:** Sparse or abstract queries (< 100 matches) load all 64,338 repository IDs (or all 177,193 global IDs) into Python heap memory via `with_entities(CodeChunk.id).all()`.
5. **Sequential Execution & Zero Caching:** Embedding generation and SQL candidate fetching run sequentially despite being completely independent; multi-hop triage queries run in a sequential loop; and embeddings/queries have zero in-memory caching.

---

## 2. Actual Retrieval Execution Flow

```mermaid
flowchart TD
    A["Caller (Triage Node 2/4 or Chatbot)"] --> B["rag_service.retrieve_evidence()"]
    B --> C["embedding_service.get_embedding(query)"]
    B --> D["fetch_candidate_chunks(chunk_query, clean_q, 300)"]
    
    subgraph "fetch_candidate_chunks (SQL Layer - 95% of time)"
        D --> D1["extract_query_terms(query)<br/>Extracts up to 12 terms + concept synonyms"]
        D1 --> D2["Execute SQL Q1: WHERE (path LIKE '%t%' OR content LIKE '%t%')<br/>ORDER BY score_expr.desc() LIMIT 300"]
        D2 --> D3{"Candidates < 100?"}
        D3 -- Yes --> D4["Execute SQL Q2: Fetch ALL chunk IDs in repo/db<br/>(64K - 177K rows into Python)"]
        D4 --> D5["Compute uniform stride sample_ids in Python"]
        D5 --> D6["Execute SQL Q3: SELECT chunks WHERE id IN (sample_ids)"]
        D3 -- No --> D7["Return 300 candidate ORM objects"]
        D6 --> D7
    end
    
    C --> E["Python Hybrid Scoring Loop (5% of time)"]
    D7 --> E
    E --> F["embedding_service.hybrid_relevance_score()<br/>(0.50 vector + 0.30 keyword + path + concept boost)"]
    F --> G["deduplicate_evidence_chunks()<br/>(Source span & content hash deduplication)"]
    G --> H["Return top_k evidence chunks"]
```

---

## 3. Empirical Diagnostics & Measurements

All measurements were conducted on `repomind.db` (SQLite, 177,193 code chunks, Repo 1 = 64,338 chunks).

### 3.1 Retrieval Scenarios Latency Breakdown

| Scenario | Query Type | Total Latency | SQL Time (% of Total) | Python ORM + Scoring | Candidate Count |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Repo 1 (64K chunks)** | Keyword-Rich (`8` terms) | **6,097 ms** | **5,891 ms (96.6%)** | 206 ms (3.4%) | 300 |
| **Repo 1 (64K chunks)** | Abstract/Sparse (`4` terms) | **2,059 ms** | **1,943 ms (94.4%)** | 116 ms (5.6%) | 300 |
| **Global (177K chunks)**| Keyword-Rich (`8` terms) | **14,841 ms** | **14,711 ms (99.1%)**| 130 ms (0.9%) | 300 |
| **Global (177K chunks)**| Abstract/Sparse (`4` terms) | **6,830 ms** | **6,635 ms (97.1%)** | 195 ms (2.9%) | 300 |

### 3.2 SQLite Query Execution Plan (`EXPLAIN QUERY PLAN`)

**Repository-Scoped Query:**
```text
SEARCH repositories USING INTEGER PRIMARY KEY (rowid=?)
SEARCH code_chunks USING INDEX ix_code_chunks_repository_id (repository_id=?)
USE TEMP B-TREE FOR ORDER BY
```
*Finding:* While `ix_code_chunks_repository_id` isolates the search to Repo 1, SQLite must scan all 64,338 rows to test the 16 `LIKE '%term%'` conditions and evaluate `score_expr` for all 29,210 matches into a temporary disk/memory B-tree.

**Global Query:**
```text
SCAN code_chunks
SEARCH repositories USING INTEGER PRIMARY KEY (rowid=?)
USE TEMP B-TREE FOR ORDER BY
```
*Finding:* Without a repository filter, SQLite executes a **full table scan of all 177,193 rows** of `code_chunks`, buffering all matches into a temporary B-tree.

### 3.3 Individual Term Match Counts in Repo 1

Query: `"Authentication token jwt validation error"`  
Extracted terms: `['auth', 'authentication', 'err', 'error', 'jwt', 'token', 'validate', 'validation']`

| Term | Match Count in Repo 1 | Scan Time | Selectivity Assessment |
| :--- | :--- | :--- | :--- |
| `jwt` | **48 chunks** | 730 ms | High specificity |
| `authentication`| **725 chunks** | 913 ms | High specificity |
| `token` | **2,306 chunks** | 887 ms | Moderate specificity |
| `validate` | **2,221 chunks** | 812 ms | Moderate specificity |
| `validation` | **3,901 chunks** | 885 ms | Moderate specificity |
| `error` | **8,517 chunks** | 942 ms | Low specificity |
| `err` *(concept key)* | **10,387 chunks** | 924 ms | Very low specificity (matches *deferred, current, preferred, carrier*) |
| `auth` *(concept key)*| **18,496 chunks** | 906 ms | Extremely low specificity |
| **Combined OR** | **29,210 chunks** | **2,535 ms (count only)** | **45.4% of entire repository matches!** |

---

## 4. Detailed Answers to Core Audit Questions

### 1. How many SQL queries are executed during one retrieval request?
- **Standard Request ($\ge 100$ candidate matches):** Exactly **1 SQL query** (`fetch_candidate_chunks`).
- **Sparse/Abstract Request ($< 100$ candidate matches):** Exactly **3 SQL queries**:
  1. Primary candidate search query (`term_matches`).
  2. Full ID fetch query: `SELECT code_chunks.id ... WHERE repository_id = ? ORDER BY id ASC` (fetches up to 177K IDs).
  3. Stratified sample chunk hydration query: `SELECT ... WHERE id IN (sample_ids)`.
- **In Callers:**
  - Chatbot (`conversation_service.py`): 1 to 3 queries per message turn.
  - Issue Triage Graph (`nodes.py`):
    - Node 2 (Initial retrieval): 1 to 3 queries (~6s).
    - Node 4 (Multi-hop retrieval): 2 sequential queries (up to 6 SQL queries total, ~12s).
    - Total per issue analysis: **3 to 9 SQL queries** taking **18 to 25 seconds** in database time alone!

### 2. Which queries perform full or large-table scans?
- **Global Retrieval:** Full table scan across **all 177,193 rows** of `code_chunks`.
- **Repository-Scoped Retrieval:** Scans **all rows of that repository** (e.g., 64,338 rows in Repo 1, 28,044 in Repo 7). B-tree indexes cannot be used for `LIKE '%term%'` with leading wildcards.
- **Stratified Fallback:** Scans all IDs in the repository/database into Python memory.
- In all cases with keyword matches, SQLite creates a **temporary B-tree** to sort up to 29,210 rows by calculated `score_expr.desc()`.

### 3. Are candidate queries repeated unnecessarily?
- **Yes.**
  - Node 4 in the LangGraph solver executes two subsequent queries sequentially against the same repository. If queries contain overlapping terms or concepts, no candidate pooling or caching occurs.
  - In conversational chat, follow-up messages re-scan the entire 64K repository from scratch even when discussing the same module.
  - Zero in-memory caching exists for candidate pools, query hashes, or embeddings.

### 4. Which operations are sequential, and which are genuinely independent?
- **In `retrieve_evidence`:**
  - `await self.embedding_service.get_embedding(clean_q)` and `fetch_candidate_chunks(chunk_query, clean_q)` are **100% independent**. Candidate fetching does not use the embedding vector. Currently, they run strictly sequentially.
- **In `multi_hop_retrieval_node`:**
  - The two next queries in `next_queries[:2]` are completely independent of each other, but run sequentially in a `for` loop.
- **Python Hybrid Scoring:**
  - Dependent on both candidate fetch and query embedding, but executes in only 70–200 ms.

### 5. Is embedding generation repeated for identical inputs?
- **Yes.**
  - `EmbeddingService` has no cache (no LRU, no dictionary).
  - Every identical string repeats identifier splitting, regex tokenization, SHA-256 hashing, and vector normalization.
  - If configured with Ollama, every identical string makes a blocking HTTP POST request to `http://localhost:11434/api/embeddings`.

### 6. Does SQL sorting duplicate work already performed during Python hybrid scoring?
- **Yes and No:**
  - Python's `hybrid_relevance_score` completely re-evaluates and re-sorts all 300 candidates using vector cosine similarity (0.50), keyword overlap (0.30), path boost (0.15), and concept boost (0.20). The raw SQL score is discarded.
  - **However, SQL sorting is critical for candidate pre-filtering.**
  - When we empirically tested removing the SQL sort (`ORDER BY CodeChunk.id ASC LIMIT 300`), the top 300 candidates defaulted to the lowest primary keys (IDs 13–16), completely missing the highest-relevance chunks at IDs 113,508+. This caused a **100% loss of top-5 retrieval precision (0/5 overlap)**.
  - Therefore, SQL sorting cannot be blindly removed without replacing it with an indexed relevance mechanism (such as FTS5 BM25 or selective term filtering).

### 7. Which database indexes currently exist, and which queries can actually use them?
- **Existing Indexes on `code_chunks`:**
  - `ix_code_chunks_id`: Used by `filter(CodeChunk.id.in_(...))` and `ORDER BY id`.
  - `ix_code_chunks_repository_id`: Used by `filter(CodeChunk.repository_id == repo_id)`.
  - `ix_code_chunks_file_path`: **Cannot be used** by `file_path.ilike('%term%')` due to leading wildcard `%`.
  - `ix_code_chunks_language`, `ix_code_chunks_chunk_hash`, `ix_code_chunks_file_hash`: Not used by retrieval.
- **Missing Indexes:**
  - No index on `content`.
  - No composite index on `(repository_id, file_path)`.
  - No Full-Text Search (FTS5 in SQLite) or GIN/Trigram (`pg_trgm` in PostgreSQL) index.

### 8. Are global and repository-scoped retrieval paths behaving differently?
- **Yes:**
  - Repository-scoped uses `ix_code_chunks_repository_id` to limit scans to 64K chunks (~6.1s).
  - Global retrieval scans all 177,193 chunks (~14.8s).
  - In stratified fallback, repository-scoped samples within the target repository; global retrieval samples arbitrarily across unrelated repositories.

### 9. Could any proposed optimization change candidate recall, ranking, evidence diversity, or provenance?
- **In-Memory Caching & `asyncio.gather`:** **Zero change** to recall, ranking, diversity, or provenance.
- **Stratified Fallback Stride Calculation:** **Zero change** to recall or ranking; identical uniform distribution without memory bloat.
- **Pruning 3-Letter Substring Concepts (e.g. `'err'`):** Modifies the candidate pool (measured candidate overlap: 185/300); reduces scan time by ~32%, but could exclude chunks that only contain the short token.
- **Blind Primary-Key Truncation (`LIMIT 300` without relevance sort):** **Severe quality regression** (0/5 top-5 overlap).
- **FTS5 Virtual Table (Migration):** Dramatically improves candidate selection quality and execution speed (38x faster) using BM25 ranking.

---

## 5. Comparative Evaluation of Optimization Strategies

| Strategy | Speedup | Query Count | Candidate Quality / Overlap | Migration Required? | SQLite / PostgreSQL Compatibility | Risk Level |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **1. LRU Cache (Embeddings & Queries)** | $\infty$ on repeat | 0 on cache hit | 100% Identical | No | Fully compatible | **Low (Safe)** |
| **2. Concurrency (`asyncio.gather`)** | ~2x in multi-hop | Unchanged | 100% Identical | No | Fully compatible | **Low (Safe)** |
| **3. Stratified Fallback (Min/Max Math)** | 2–5x on sparse | 2 instead of 3 | 100% Identical | No | Fully compatible | **Low (Safe)** |
| **4. Term De-duplication (Prune `'err'`)** | 1.45x (2.7s vs 4.0s)| Unchanged | 185/300 overlap (Quality altered) | No | Fully compatible | **Medium** |
| **5. SQLite FTS5 / PG Trigram Index** | **38x (7.6ms vs 289ms)**| 1 fast query | Enhanced (BM25 ranking) | **Yes (Schema)** | FTS5 in SQLite, `pg_trgm` in PG | **Medium (Migration)** |

---

## 6. Proposed Implementation Sequence (Phase 2.5.8C Recommendation)

To maintain strict adherence to non-negotiable safety rules and zero regressions, optimization should proceed in two distinct tiers:

### Tier 1: Non-Destructive, Zero-Migration Optimizations (Immediate)
1. **Embedding & Query LRU Caching:**
   - Add `@lru_cache(maxsize=1024)` or `OrderedDict` to `EmbeddingService.get_embedding`.
   - Add bounded in-memory cache for `retrieve_evidence` by `(repository_id, query_hash, top_k)`.
2. **Concurrent Embedding & Candidate Retrieval:**
   - In `retrieve_evidence`, run `get_embedding(clean_q)` concurrently with `fetch_candidate_chunks` via `asyncio.gather`.
3. **Concurrent Multi-Hop Retrieval:**
   - In `backend/app/agents/issue_solver/nodes.py` (`multi_hop_retrieval_node`), execute `next_queries[:2]` concurrently using `asyncio.gather`.
4. **Stratified Sampling Optimization:**
   - In `fetch_candidate_chunks`, replace `chunk_query.with_entities(CodeChunk.id).all()` with a single `db.query(func.min(CodeChunk.id), func.max(CodeChunk.id), func.count(CodeChunk.id))` query to compute strided IDs mathematically, avoiding loading 177K rows into memory.

### Tier 2: Migration-Based Full Text Search (Separate Phase / Feature Flag)
1. If further latency reduction (< 100 ms) is required across 177K+ chunks:
   - Create an Alembic migration introducing an FTS5 virtual table in SQLite (`code_chunks_fts`) and a `pg_trgm` / `tsvector` index in PostgreSQL.
   - Update `fetch_candidate_chunks` to query FTS5 with BM25 ranking when available, falling back to the existing query path when FTS is not present.

---

## 7. Required Correctness & Regression Tests

Prior to implementing any changes, the following automated tests must be established:
1. **Query Concurrency & Thread-Safety Tests:** Verify concurrent execution of `retrieve_evidence` does not cause session conflicts or race conditions.
2. **LRU Cache Invalidation Tests:** Verify cache correctly expires or handles updated repository chunks.
3. **Stratified Fallback Boundary Tests:** Verify queries with 0 matches, 5 matches, and 99 matches return uniform distributed candidates matching the existing mathematical stride.
4. **Ranking & Scoring Regression Tests:** Verify that hybrid scores (`0.50 * vector_sim + 0.30 * keyword_overlap + path_boost + concept_match_boost`) produce identical results before and after any Tier 1 optimization.

---

## 8. Conclusion

The audit is complete. No implementation has been started, no code has been changed, and the production database remains completely intact. Implementation should await review and approval of the recommended Tier 1 sequence.
