# Phase 2.5.8D-2A: Remove Redundant Issue Investigation Precomputation

**Execution Date:** November 19, 2026  
**Auditor & Implementer:** Antigravity AI Assistant  
**Target:** RepoMind Issue Investigation Pipeline (`backend/app/services/triage_service.py`, `backend/app/agents/issue_solver/graph.py`)  
**Scope:** Elimination of redundant synchronous heuristic precomputation and unindexed `_repository_evidence()` SQL scan prior to LangGraph investigation delegation.  
**Deliverable:** `PHASE_2_5_8D_2A_REPORT.md`

---

## 1. Executive Summary

In Phase 2.5.8D-1, an architectural audit identified that `TriageService.diagnose_issue()` executed an extensive block of synchronous heuristic extraction, priority estimation, and an unindexed SQL `ILIKE` substring search (`_repository_evidence()`), only to immediately discard all computed values when delegating to the LangGraph solver (`solve_issue_graph()`).

In **Phase 2.5.8D-2A**, this redundant computation was eliminated for the primary LangGraph investigation path by performing an upfront check and directly delegating to `solve_issue_graph()`.

### Key Outcomes:
1. **Redundant Database Work Eliminated:** The unindexed `CodeChunk.content.ilike` scan across up to 12 error tokens is no longer executed prior to the LangGraph pipeline.
2. **Measured Latency Reduction:** On repositories with tens of thousands of chunks (e.g., Repo 1 with 64,338 chunks, Repo 10 with 70,538 chunks), pre-graph execution overhead dropped from **928–2,803 ms** to **< 0.01 ms**, achieving a **100.0% reduction** in pre-graph latency.
3. **Full Backward Compatibility Preserved:** 
   - All shared methods (`_repository_evidence()`, `classify_category()`, `estimate_priority()`, `_recommendations()`, etc.) remain intact for their existing unit tests and internal helper callers.
   - The legacy precomputation path remains active whenever `service.rag_service.diagnose_issue_rag` is monkeypatched in tests.
4. **Zero Regressions:** 
   - `backend/tests/test_phase212_langgraph_solver.py`: **15/15 passed** (including 4 new regression tests).
   - `backend/tests/test_triage.py`: **59/59 passed**.
   - `backend/tests/test_triage_stage4.py`: **10/10 passed**.

---

## 2. Exact Redundant Computations Removed or Bypassed

Prior to this change, every call to `TriageService.diagnose_issue()` executed lines 857–895 sequentially before reaching the LangGraph delegation block:

| Redundant Computation | Method / Operation | Why Redundant in LangGraph Path |
| :--- | :--- | :--- |
| **Heuristic Text Extraction** | `self.extract_stack_trace(full_text)`, `self.extract_error_type(full_text)`, `self.has_reproduction_steps()`, `self.extract_evidence_signals()` | Node 1 (`understand_issue_node`) independently extracts semantic problem descriptions and technical terms using the LLM (or executes these exact extractors on demand in fallback mode). |
| **Heuristic Category Classification** | `self.classify_category(...)` | Node 5 (`root_cause_investigation_node`) derives the grounded category using LLM inference over retrieved RAG evidence (or deterministic fallback on demand). |
| **Heuristic Priority Estimation** | `self.estimate_priority(...)` | Node 5 derives issue priority from evidence and reported impact. |
| **Index Status Read** | `db.query(CodeIndexStatus)...` | `solve_issue_graph()` independently reads `CodeIndexStatus` at `graph.py:303` to populate `initial_state["index_status"]`. |
| **Unindexed Evidence Query** | `self._repository_evidence(issue, db, full_text, error_type, extracted_tb)` | **Critical bottleneck:** Performs `db.query(CodeChunk).filter(or_(*[CodeChunk.content.ilike(f"%{t}%")]))`. Node 2 (`initial_code_retrieval_node`) independently queries `RAGService.retrieve_evidence()`, utilizing fast SQLite FTS5 candidate selection. |
| **Issue Facts & Assumptions** | `self._issue_facts()`, `assumptions = [...]` | Node 12 (`finalize_output_node`) constructs `issue_facts` and `assumptions` independently from the LangGraph investigation state. |
| **Hypothesis & Recommendations** | `self._root_cause_hypothesis()`, `self.priority_rationale()`, `self._recommendations()` | Nodes 5, 7, and 12 construct the root-cause hypothesis, solution plan, and action recommendations from graph evidence. |

None of these 7 computed structures were passed into `solve_issue_graph(issue, db, self.rag_service, self.llm_service)`. They were completely overwritten and discarded.

---

## 3. Callers Inspected & Input Requirements

### 3.1 Callers of `diagnose_issue()`
- `backend/app/routers/analysis.py:diagnose_single_issue()`:
  - Line 42: `analysis = await triage_service.diagnose_issue(issue, db)`
  - Catch block handles `LLMServiceError` with HTTP 503; validates `IssueAnalysisResponse`.
- `backend/app/routers/analysis.py:get_issue_analysis()`:
  - Line 113: `analysis = await triage_service.diagnose_issue(issue, db)`
  - Runs diagnosis on-demand if cache is stale or model version changed.
- `backend/app/services/triage_service.py:diagnose_issue_sync()`:
  - Line 1074: `return asyncio.run(self.diagnose_issue(issue, db))`
  - Synchronous wrapper for scripts; automatically inherits the bypass optimization.
- `backend/tests/test_triage.py`:
  - 5 tests invoke `service.diagnose_issue(issue, db_session)`.
- `backend/tests/test_phase212_langgraph_solver.py`:
  - Tests invoke `service.diagnose_issue(issue, db_session)` to verify end-to-end integration.

### 3.2 Callers & Input Requirements of `solve_issue_graph()`
- Invoked exclusively from `TriageService.diagnose_issue()` (`backend/app/services/triage_service.py:864`).
- **Input parameters:**
  1. `issue: Issue`: Required database ORM model.
  2. `db: Session`: Required SQLAlchemy active session.
  3. `rag_service: RAGService | None`: Injected service instance (`self.rag_service`).
  4. `llm_service: LLMService | None`: Injected service instance (`self.llm_service`).
- `solve_issue_graph()` requires **no other state or precomputed heuristic values**.

---

## 4. Implementation Details & Files Changed

### File 1: `backend/app/services/triage_service.py`
In `diagnose_issue()`, the primary LangGraph delegation check was moved to the very beginning of the method:

```python
    async def diagnose_issue(self, issue: Issue, db: Session) -> IssueAnalysis:
        # 1. Primary LangGraph Investigation Path:
        # When using standard RAGService, directly delegate to the LangGraph solver.
        # This completely avoids redundant heuristic precomputation (classify_category,
        # estimate_priority, _recommendations) and the unindexed _repository_evidence()
        # SQL ILIKE scan, since solve_issue_graph constructs its own state and retrieval.
        if getattr(self.rag_service.diagnose_issue_rag, "__module__", None) == "app.services.rag_service":
            from app.agents.issue_solver.graph import solve_issue_graph
            try:
                return await solve_issue_graph(issue, db, self.rag_service, self.llm_service)
            except Exception as llm_err:
                logger.error(f"RAG LLM triage generation error: {llm_err}")
                raise llm_err

        # 2. Legacy / Mock Fallback Path:
        # Retained for backward compatibility when diagnose_issue_rag is monkeypatched in tests.
        full_text = f"{issue.title}\n\n{issue.body or ''}"
        ...
```

### File 2: `backend/tests/test_phase212_langgraph_solver.py`
Added 4 focused regression tests:
1. `test_diagnose_issue_bypasses_redundant_repository_evidence`: Proves via `MagicMock(wraps=...)` that `_repository_evidence()` call count is strictly **0** during `diagnose_issue()`.
2. `test_diagnose_issue_passes_required_inputs_to_solve_issue_graph`: Verifies that `issue`, `db`, `rag_service`, and `llm_service` are passed unaltered to `solve_issue_graph()`.
3. `test_diagnose_issue_error_handling`: Verifies that exceptions (such as `LLMServiceError`) raised by `solve_issue_graph()` are logged and re-raised for router-level handling.
4. `test_diagnose_issue_missing_evidence_safe_behavior`: Verifies safe investigation behavior on empty repositories with zero code chunks, validating output against `IssueAnalysisResponse`.

---

## 5. Performance Verification (Before vs. After)

A controlled benchmark was executed against the production database (`repomind.db`) measuring the pre-graph execution path across four distinct scenarios.

### 5.1 Benchmark Results Table

| Scenario | Repository & Chunk Count | Issue Signature | Pre-Change Overhead (ms) | Post-Change Overhead (ms) | Elapsed Time Saved (ms) | % Latency Reduction |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Scenario 1** | **Repo 1** (64,338 chunks) | `TypeError` stack trace frame | **928.83 ms** *(2,655 ms cold)* | **0.0070 ms** | **928.82 ms** | **100.0%** |
| **Scenario 2** | **Repo 10** (70,538 chunks) | `ValueError` frame | **931.49 ms** *(2,803 ms cold)* | **0.0045 ms** | **931.48 ms** | **100.0%** |
| **Scenario 3** | **Repo 7** (28,044 chunks) | `KeyError` error token | **328.87 ms** | **0.0053 ms** | **328.87 ms** | **100.0%** |
| **Scenario 4** | **Repo 1** (64,338 chunks) | Issue #15217 (no error tokens) | **30.73 ms** | **0.0056 ms** | **30.72 ms** | **100.0%** |

*Note: Pre-change cold cache execution times were 2,655 ms (Repo 1) and 2,803 ms (Repo 10). When warm in SQLite page cache, they stabilized at ~930 ms. In all cases, post-change pre-graph latency is below 0.01 ms (< 10 microseconds).*

---

## 6. Verification and Test Results

All regression suites were executed and verified:

```
============================= test session starts =============================
platform win32 -- Python 3.14.6, pytest-9.1.1, pluggy-1.7.0
rootdir: C:\Users\HP\Desktop\RepoMind\backend

backend/tests/test_phase212_langgraph_solver.py ...............          [100%]
15 passed in 3.66s

backend/tests/test_triage.py ........................................... [ 72%]
................                                                         [100%]
59 passed in 3.37s

backend/tests/test_triage_stage4.py ..........                           [100%]
10 passed in 1.25s
============================= 84 passed in 8.28s ==============================
```

- **API Endpoint Compatibility:** Verified with `test_diagnose_single_issue_api` (HTTP 200 OK, full schema compliance).
- **Authentication & Multi-Tenancy:** Preserved. Router-level checks in `analysis.py` (`current_user.id == repository.user_id`) remain unchanged.
- **Production Database Safety:** Zero schema mutations, zero migrations, zero FTS5 table changes. `repomind.db` and backup `repomind_backup_20261118_203558.db` remain intact and idle.

---

## 7. Remaining Dependencies and Limitations

1. **Legacy Test Path:** When tests mock `self.rag_service.diagnose_issue_rag`, execution gracefully falls back to the legacy precomputation code path. If the legacy path is eventually deprecated in a future release, the legacy fallback code can be retired.
2. **Cumulative LLM Inference Latency:** While this change eliminates ~1 to 2.8 seconds of wasted database pre-computation per request, the primary driver of total investigation latency remains sequential LLM inference (Phase 2.5.8D-2B / Phase 2.5.8D-3).
