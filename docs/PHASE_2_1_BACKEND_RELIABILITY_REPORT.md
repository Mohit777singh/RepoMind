# RepoMind — Phase 2.1: Backend Async Reliability & Retrieval Integrity Report

**Status:** Completed & Verified  
**Date:** 2026-11-07  
**Execution Environment:** Windows 11, Python 3.14.6, FastAPI 0.115.14, SQLAlchemy 2.0.41, SQLite (WAL mode)

---

## 1. Executive Summary

Phase 2.1 resolves two high-severity defects identified during the initial project audit (`REPOmind_EXISTING_PROJECT_AUDIT.md`):
1. **Threadpool Deadlocks and Event Loop Contention in Issue Triage**: The diagnostic execution pipeline previously bridged synchronous route endpoints to asynchronous RAG retrieval via an ad-hoc single-worker `ThreadPoolExecutor(max_workers=1)` calling `asyncio.run()`. Under Python 3.14 and Windows event loop semantics, this produced severe thread stalls, event loop re-entrance deadlocks, and silent unhandled request failures.
2. **Coarse Line-Bucket Evidence Suppression in RAG Retrieval**: Retrieval deduplication in `rag_service.py` and `code_intelligence_service.py` relied on coarse integer line division (`start_line // 25` and `start_line // 20`), which indiscriminately dropped distinct functions, unit tests, and nested methods occurring within the same 20-25 line window.

Both issues have been eliminated through architectural alignment:
- The entire triage execution chain (`analysis.py` -> `TriageService` -> `RAGService` -> `LLMService`) is now native `async def` with direct event loop awaiting (`await`).
- Session safety is guaranteed with strict database transaction rollback on errors (`db.rollback()`) and clear HTTP 503 error propagation when LLM providers are unavailable.
- Retrieval deduplication is unified under a conservative source-aware algorithm (`deduplicate_evidence_chunks`) that only collapses identical content hashes or identical source spans while preserving distinct functions and nested classes.

---

## 2. Root Cause Analysis

### 2.1 Async Execution Deadlock
- **Prior Pattern**:
  ```python
  # Legacy TriageService._run_async
  def _run_async(coro):
      with ThreadPoolExecutor(max_workers=1) as executor:
          future = executor.submit(asyncio.run, coro)
          return future.result()
  ```
- **Failure Mechanism**:
  When FastAPI executes an endpoint, AnyIO manages an active event loop on the main worker thread. Spawning a secondary thread to invoke `asyncio.run()` creates a nested secondary event loop. Under concurrent calls or nested coroutines, blocking the primary worker on `future.result()` starves the main loop and causes deadlock under Windows socket IPC and AnyIO portal synchronization.
- **Resolution**:
  Removed `_run_async` entirely. Converted `diagnose_single_issue`, `get_issue_analysis`, and `triage_all_repository_issues` in `app/routers/analysis.py` and `diagnose_issue` in `app/services/triage_service.py` to native asynchronous coroutines (`async def`). All async calls (`diagnose_issue_rag`, LLM prompts) are awaited directly.

### 2.2 Flawed Evidence Deduplication
- **Prior Pattern**:
  ```python
  # Legacy rag_service.py
  seen_spans = set()
  for item in scored_results:
      span_bucket = (item.get("file_path"), item.get("start_line", 0) // 25)
      if span_bucket in seen_spans:
          continue
      seen_spans.add(span_bucket)
  ```
- **Failure Mechanism**:
  Dividing `start_line` by 25 or 20 groups source code into arbitrary fixed windows (e.g., lines 0-24, lines 25-49). Two distinct functions in the same file (e.g. `def test_a()` at line 2 and `def test_b()` at line 14) share the same bucket `(file, 0)`. The second function was silently discarded regardless of its relevance score or semantic differences.
- **Resolution**:
  Implemented `deduplicate_evidence_chunks` in `app/services/rag_service.py` and reused across `code_intelligence_service.py`. A candidate chunk is only pruned if:
  1. It shares the exact same source coordinate `(repo_id, file_path, start_line, end_line)`, OR
  2. It shares the exact same content hash `(repo_id, file_path, sha256(content))` with an already-admitted higher-ranking chunk.
  Distinct methods within the same file, nested class definitions, and overlapping parent-child spans are explicitly preserved.

---

## 3. Detailed Architectural Changes

### 3.1 Asynchronous Triage Pipeline
- **`backend/app/services/triage_service.py`**:
  - Removed `ThreadPoolExecutor` and `_run_async`.
  - Signature updated:
    ```python
    async def diagnose_issue(self, issue: Issue, db: Session) -> IssueAnalysis:
    ```
  - Directly awaits `await self.rag_service.diagnose_issue_rag(db, issue, evidence_signals=evidence_signals)`.
  - Provides a safe synchronous CLI wrapper `diagnose_issue_sync` that explicitly verifies no event loop is running before invoking `asyncio.run()`, raising `RuntimeError` if invoked inside an active loop.
- **`backend/app/routers/analysis.py`**:
  - `diagnose_single_issue`: Converted from `def` to `async def`. Directly awaits `await triage_service.diagnose_issue(issue, db)`.
  - `get_issue_analysis`: Converted from `def` to `async def`. Awaits `diagnose_issue` on cache miss.
  - `triage_all_repository_issues`: Converted to `async def`. Loops sequentially over repository issues, awaiting diagnosis for each issue independently.

### 3.2 Database Session Safety & Error Isolation
- In `analysis.py`:
  - When `diagnose_issue` raises `LLMServiceError` (e.g., Ollama offline and Gemini fallback unconfigured), the transaction is rolled back (`db.rollback()`), logged, and an HTTP 503 (`SERVICE_UNAVAILABLE`) with descriptive detail is returned to the client.
  - When an unhandled exception occurs, `db.rollback()` is executed and HTTP 500 is returned.
  - In batch triage (`triage_all_repository_issues`), each issue triage is wrapped in a per-issue `try/except` block with isolated rollback (`db.rollback()`). A failure on issue $i$ no longer aborts the entire batch; remaining issues continue processing and the summary response accurately reports partial successes and failures.

### 3.3 Conservative Source-Aware Deduplication
- Shared utility function in `app/services/rag_service.py`:
  ```python
  def deduplicate_evidence_chunks(
      chunks: list[dict[str, Any]],
      limit: int = 5,
  ) -> list[dict[str, Any]]:
  ```
  - Calculates `content_hash = hashlib.sha256(content.strip().encode("utf-8")).hexdigest()`.
  - Validates uniqueness using `(repo_id, file_path, start_line, end_line)` and `(repo_id, file_path, content_hash)`.
  - Enforces result `limit` after deduplication.
- Adopted in:
  - `RAGService.search_relevant_code`
  - `CodeIntelligenceService.search_code`

---

## 4. File Modification Inventory

| File Path | Action | Description of Changes |
|---|---|---|
| `backend/app/services/rag_service.py` | Modified | Added `deduplicate_evidence_chunks`; replaced integer line bucketing (`start_line // 25`). |
| `backend/app/services/code_intelligence_service.py` | Modified | Imported and applied `deduplicate_evidence_chunks`; replaced `start_line // 20`. |
| `backend/app/services/triage_service.py` | Modified | Removed `_run_async` and `ThreadPoolExecutor`; converted `diagnose_issue` to `async def`; added `diagnose_issue_sync`. |
| `backend/app/routers/analysis.py` | Modified | Converted endpoints to `async def`; awaited `diagnose_issue`; added `db.rollback()` and HTTP 503 error handling. |
| `backend/tests/test_triage.py` | Modified | Updated test call sites to `async def` and awaited `diagnose_issue`. |
| `backend/tests/test_triage_stage4.py` | Modified | Updated test call sites to `async def` and awaited `diagnose_issue`. |
| `backend/tests/test_phase21_async_and_dedup.py` | Created | Comprehensive regression suite (14 tests) covering deduplication and async execution. |

---

## 5. Verification & Test Results

### 5.1 Focused Phase 2.1 Regression Suite
`pytest backend/tests/test_phase21_async_and_dedup.py -v`:
- `test_deduplication_preserves_distinct_functions_in_same_25_line_bucket`: **PASSED**
- `test_deduplication_removes_exact_content_duplicate`: **PASSED**
- `test_deduplication_removes_exact_source_range_duplicate`: **PASSED**
- `test_deduplication_preserves_overlapping_chunks_with_different_functions`: **PASSED**
- `test_deduplication_preserves_parent_class_and_nested_method`: **PASSED**
- `test_deduplication_preserves_different_files_with_similar_content`: **PASSED**
- `test_deduplication_preserves_different_repositories_with_similar_file_paths`: **PASSED**
- `test_code_intelligence_service_search_code_uses_conservative_deduplication`: **PASSED**
- `test_async_route_diagnose_single_issue_success`: **PASSED**
- `test_async_route_llm_failure_propagates_503`: **PASSED**
- `test_async_triage_service_direct_execution_no_thread_deadlock`: **PASSED**
- `test_async_concurrent_diagnoses_on_same_session`: **PASSED**
- `test_async_triage_all_partial_failure_resilience`: **PASSED**
- `test_diagnose_issue_sync_raises_when_called_inside_event_loop`: **PASSED**
**Result: 14 passed in 1.52s (100% success rate)**

### 5.2 Complete Backend Test Suite
Execution command: `pytest backend -v`
- Total Tests: **228**
- Passed: **228 (100%)**
- Failed: **0**
- Duration: **31.03s**

Key Test Subsystems:
- `tests/test_phase21_async_and_dedup.py`: **14 passed** (Phase 2.1 async & deduplication regression)
- `tests/test_triage.py` + `tests/test_triage_stage4.py`: **68 passed** (AI triage & async execution)
- `tests/test_chunking_benchmark.py`: **26 passed** (Chunking strategies & benchmark contracts)
- `tests/test_auth.py`: **9 passed** (Authentication & token flows)
- `tests/test_issues.py`: **9 passed** (Issue querying & status management)
- `tests/test_security.py`: **4 passed** (Password hashing & authorization)
- `tests/test_rag_pipeline.py`: **17 passed** (RAG embeddings & retrieval)
- `tests/test_jobs_and_ingestion.py`: **12 passed** (Background jobs & ingestion)
- `tests/test_triage_stage3_evaluation.py`: **70 passed** (Triage evaluation criteria)

---

## 6. Scope Boundaries & Next Phase Readiness

- **Frontend Boundaries**: No frontend code was touched; existing API schemas and response structures are preserved.
- **Database Schema**: No migrations or schema changes were introduced.
- **Chunking Pipeline**: The experimental `HybridLanguageRoutedChunker` remains strictly in `backend/experiments/chunking_benchmark/` pending controlled pilot activation in Phase 2.3.
- **Phase 2.2 Preparation**: The codebase is now prepared for Phase 2.2 (AST Symbol Indexing and Tree-sitter integration) without risk of async deadlocks or retrieval loss.
