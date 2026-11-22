# Phase 2.5.8D-1: Issue Investigation Pipeline Audit Report

**Audit Date:** November 19, 2026  
**Auditor:** Antigravity AI Assistant  
**Target:** RepoMind Issue Investigation Pipeline (`backend/app/routers/analysis.py`, `backend/app/services/triage_service.py`, `backend/app/agents/issue_solver/`)  
**Scope:** Read-Only Investigation of Architecture, Execution Flow, Retrieval Operations, Evidence Quality, Performance Bottlenecks, and Reliability.  
**Deliverable:** `PHASE_2_5_8D_1_ISSUE_INVESTIGATION_AUDIT.md`

---

## Executive Summary

Phase 2.5.8D begins with a comprehensive, read-only architectural and performance audit of RepoMind's issue investigation pipeline. 

Following the successful Phase 2.5.8C FTS5 migration (which accelerated database candidate selection by 6.3x to 49.8x), this audit evaluated the end-to-end investigation workflow from the initial HTTP request to final persistence.

### Key Audit Findings:
1. **Critical Dead-Code Database Bottleneck:** Prior to delegating to the LangGraph solver (`solve_issue_graph`), `TriageService.diagnose_issue()` executes a legacy synchronous heuristic pre-computation (`_repository_evidence()`) that performs an unindexed SQL `ILIKE` scan across up to 12 terms. On repositories with 50K–64K chunks, this scan wastes **3 to 6 seconds** of execution time, and its entire output is **silently discarded** because `solve_issue_graph()` recomputes all state from scratch.
2. **Excessive LLM Inference Serialization:** An issue investigation executes **5 to 6 sequential LLM calls in the nominal happy path**, expanding to **8 calls on multi-hop/patch retries** and up to **13–15 calls in worst-case scenarios**. Because each call to a local model (Ollama Llama 3.2) takes 18–26 seconds, end-to-end investigation latency is **130 to 175 seconds (~2.5 to 3 minutes)**.
3. **Retrieval Acceleration Disconnect:** While FTS5 reduced candidate selection in `RAGService` from 5.7s to ~100 ms, multi-hop retrieval queries are executed sequentially rather than concurrently, and prompt evidence inflation (up to 8 chunks / 35,000 characters) frequently overwhelms local LLM context windows, triggering formatting degradations.
4. **Evidence Grounding Strengths & Gaps:** The pipeline incorporates state-of-the-art AST patch validation (`patch_validator.py`) and suppresses code generation when evidence is absent. However, citation validation (`validate_evidence_node`) only checks if the cited file path exists in the retrieved set; it does not verify whether cited line numbers or code snippets genuinely match the source chunk.
5. **API Contract Mismatch:** The Pydantic schema `IssueAnalysisResponse` defines 4-way evidence breakdown fields (`reporter_claims`, `repository_facts`, `ai_hypotheses`, `unknowns`), but `finalize_output_node()` does not populate them from the graph state, leaving them as empty arrays in HTTP responses.

---

## 1. Actual Investigation Execution-Flow Diagram

The diagram below maps the complete execution trace from the incoming API request to database persistence:

```mermaid
flowchart TD
    API["Client: POST /api/issues/{id}/diagnose"] --> AUTH["Auth Guard: Depends(get_current_user)\n(JWT Decode, User Active Check)"]
    AUTH --> ROUTE["Router: analysis.py::diagnose_single_issue()\n(Verify Issue & Repository Ownership)"]
    
    subgraph Wasted_Synchronous_Precomputation ["Legacy Synchronous Waste (TriageService)"]
        ROUTE --> TS["TriageService.diagnose_issue()"]
        TS --> H1["Heuristic Feature Extraction\n(Stack trace, error type, repro signals)"]
        H1 --> H2["CodeIndexStatus DB Query"]
        H2 --> H3["_repository_evidence()\n🚨 Unindexed SQL ILIKE Scan (3-6s waste)"]
        H3 --> H4["Rule-based Category & Priority Estimate"]
        H4 --> H5["Heuristic Root Cause & Recommendations"]
    end

    H5 --> BRANCH{"Is diagnose_issue_rag\nmonkeypatched?"}
    BRANCH -- "No (Production Standard)" --> SOLVER["solve_issue_graph(issue, db, rag_svc, llm_svc)\n(Discards H1-H5 heuristic outputs)"]
    BRANCH -- "Yes (Legacy / Unit Mock)" --> RAG_LEGACY["rag_service.diagnose_issue_rag()"]

    subgraph LangGraph_State_Machine ["LangGraph Issue Solver Pipeline"]
        SOLVER --> N1["Node 1: understand_issue_node\n(LLM Call #1: Semantic Issue Extraction)"]
        N1 -->|Fallback on retry error| N1_FB["Deterministic Signal Extractor"]
        N1 --> N2["Node 2: initial_code_retrieval_node\n(RAG: FTS5 Candidate Selection + Hybrid Scoring)"]
        
        N2 --> N3["Node 3: analyze_evidence_node\n(LLM Call #2: Sufficiency & Dependency Check)"]
        N3 --> ROUTE_HOP{"route_after_evidence_analysis\n(Hop < 3 & Next Queries Exist?)"}
        
        ROUTE_HOP -- "Yes (Insufficient Evidence)" --> N4["Node 4: multi_hop_retrieval_node\n(RAG: 1-2 FTS5 Scans for Callees)"]
        N4 --> N3
        
        ROUTE_HOP -- "No (Sufficient or Max Hops)" --> N5["Node 5: root_cause_investigation_node\n(LLM Call #3: Failure Mechanism & Citations)"]
        N5 --> N6["Node 6: validate_evidence_node\n(In-memory: Check Citation File Paths)"]
        N6 --> N7["Node 7: generate_solution_node\n(LLM Call #4: Remediation Plan & Steps)"]
        
        N7 --> N8["Node 8: generate_patch_node\n(Anti-Hallucination Guard -> LLM Call #5)"]
        N8 --> N9["Node 9: validate_patch_node\n(In-Memory AST Parsing & Unified Diff Syntax)"]
        
        N9 --> ROUTE_PATCH{"route_after_patch_validation\n(Invalid Patch & Retries < 2?)"}
        ROUTE_PATCH -- "Yes (Broken Syntax)" --> N10["Node 10: correct_patch_node\n(LLM Call: Self-Correction with AST Error)"]
        N10 --> N9
        
        ROUTE_PATCH -- "No (Valid, Suppressed, or Max Retries)" --> N11["Node 11: generate_tests_node\n(LLM Call #6: Pytest Generation, was_executed=False)"]
        N11 --> N12["Node 12: finalize_output_node\n(Persist IssueAnalysis & ActionRecommendations)"]
    end

    N12 --> RESP["HTTP 200 OK: IssueAnalysisResponse"]
```

---

## 2. File and Function Inventory

| Pipeline Stage | File Path | Function / Class | Primary Responsibility |
| :--- | :--- | :--- | :--- |
| **HTTP Routing** | `backend/app/routers/analysis.py` | `diagnose_single_issue()` | Authorizes user ownership, delegates to triage service, handles HTTP 503 on LLM failures. |
| **Analysis Retrieval** | `backend/app/routers/analysis.py` | `get_issue_analysis()` | Checks content/index staleness; runs diagnosis on-demand if missing or invalidated. |
| **Service Facade** | `backend/app/services/triage_service.py` | `diagnose_issue()` | Coordinates triage entry point; contains legacy pre-computation and LangGraph delegation. |
| **Legacy Evidence** | `backend/app/services/triage_service.py` | `_repository_evidence()` | Legacy SQL query using `CodeChunk.content.ilike` across tokens (**Wasted work**). |
| **Graph Coordinator** | `backend/app/agents/issue_solver/graph.py` | `solve_issue_graph()` | Prepares initial state, compiles graph, invokes async state machine, returns ORM record. |
| **Graph Builder** | `backend/app/agents/issue_solver/graph.py` | `build_issue_solver_graph()` | Compiles nodes, edges, conditional loops using official LangGraph or pure-Python fallback. |
| **Node 1: Understand** | `backend/app/agents/issue_solver/nodes.py` | `understand_issue_node()` | Extracts problem description, technical terms, error types without truncation. |
| **Node 2: Initial RAG** | `backend/app/agents/issue_solver/nodes.py` | `initial_code_retrieval_node()` | Queries `RAGService.retrieve_evidence()` using extracted terms and component names. |
| **Node 3: Analyze Ev.**| `backend/app/agents/issue_solver/nodes.py` | `analyze_evidence_node()` | Evaluates coverage of failing code path; recommends queries for dependencies. |
| **Node 4: Multi-Hop** | `backend/app/agents/issue_solver/nodes.py` | `multi_hop_retrieval_node()` | Executes bounded second/third retrieval hop; deduplicates retrieved chunks. |
| **Node 5: Root Cause** | `backend/app/agents/issue_solver/nodes.py` | `root_cause_investigation_node()` | Grounded reasoning to determine failure mechanism, category, priority, and citations. |
| **Node 6: Validate Ev.**| `backend/app/agents/issue_solver/nodes.py` | `validate_evidence_node()` | Matches root-cause citations against retrieved evidence chunk file paths. |
| **Node 7: Solution** | `backend/app/agents/issue_solver/nodes.py` | `generate_solution_node()` | Formulates remediation plan, implementation steps, and potential side-effects. |
| **Node 8: Patch** | `backend/app/agents/issue_solver/nodes.py` | `generate_patch_node()` | Generates unified diff patch; suppresses generation if target file is unverified. |
| **Node 9: Val. Patch** | `backend/app/agents/issue_solver/nodes.py` | `validate_patch_node()` | In-memory header, hunk, and AST validation (`validate_unified_diff`). |
| **Node 10: Correct** | `backend/app/agents/issue_solver/nodes.py` | `correct_patch_node()` | Feeds syntax/AST error messages back to LLM for self-correction (max 2 retries). |
| **Node 11: Tests** | `backend/app/agents/issue_solver/nodes.py` | `generate_tests_node()` | Generates pytest regression test code (`was_executed=False`). |
| **Node 12: Finalize** | `backend/app/agents/issue_solver/nodes.py` | `finalize_output_node()` | Maps provenance, flushes `IssueAnalysis`, persists `ActionRecommendation` records. |
| **Patch Validation** | `backend/app/agents/issue_solver/patch_validator.py` | `validate_unified_diff()` | Non-destructive regex, in-memory patch application, and Python AST parser. |
| **RAG Retrieval** | `backend/app/services/rag_service.py` | `retrieve_evidence()` | Fast FTS5 candidate selection + Python hybrid relevance scoring. |
| **LLM Gateway** | `backend/app/services/llm_service.py` | `LLMService.generate()` | Ollama primary with automatic Gemini fallback; handles retries and JSON extraction. |

---

## 3. LLM Call Count, Invocations & Sequence

Every LLM call in the current pipeline is **strictly sequential** (`await llm_service.generate()`).

### 3.1 LLM Call Sequence & Budget

| Stage / Node | LLM Prompt / Template | System Prompt | Format | Nominal Calls | Max Bound (Retries/Hops) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Node 1: Understand** | `ISSUE_UNDERSTANDING_TEMPLATE` | `ISSUE_UNDERSTANDING_SYSTEM` | JSON | 1 | 2 (1-shot retry) |
| **Node 3: Analyze Ev.**| `EVIDENCE_ANALYSIS_TEMPLATE` | `EVIDENCE_ANALYSIS_SYSTEM` | JSON | 1 | 4 (Hops 1 & 2 + retries) |
| **Node 5: Root Cause** | `ROOT_CAUSE_TEMPLATE` | `ROOT_CAUSE_SYSTEM` | JSON | 1 | 2 (1-shot retry) |
| **Node 7: Solution** | `SOLUTION_PLAN_TEMPLATE` | `SOLUTION_PLAN_SYSTEM` | JSON | 1 | 1 (fallback on error) |
| **Node 8: Patch** | `PATCH_GENERATION_TEMPLATE` | `PATCH_GENERATION_SYSTEM` | JSON | 1 (or 0 if suppressed) | 1 |
| **Node 10: Correct** | `PATCH_CORRECTION_TEMPLATE` | `PATCH_GENERATION_SYSTEM` | JSON | 0 | 2 (patch retry loop) |
| **Node 11: Tests** | `VERIFICATION_TEST_TEMPLATE` | `VERIFICATION_TEST_SYSTEM` | Text/Code | 1 | 1 |
| **TOTALS** | | | | **5 to 6 Calls** | **Up to 13 Calls** |

### 3.2 Retry Loops and Maximum Bounds

1. **Node-Level 1-Shot Schema Retries:** Nodes 1, 3, and 5 wrap the LLM call in a `try...except` block. If parsing fails, they execute a single immediate retry with an error context prompt (`max_retries = 1`). If the retry fails, they drop to deterministic heuristics.
2. **Multi-Hop Retrieval Loop:** Router `route_after_evidence_analysis` permits up to **3 hops** (`hop_count < 3`). In hop 3, line 286 immediately returns `confirmed_facts=["Max multi-hop retrieval bound reached (3 hops)."]` without invoking the LLM, strictly bounding multi-hop iterations.
3. **Patch Self-Correction Loop:** Router `route_after_patch_validation` allows up to **2 retries** (`retry_count < 2`). If the patch fails AST validation on attempt 3, the loop terminates and proceeds to `generate_tests`.
4. **LLM Provider Level Retries:** `LLMService.generate()` has internal retries (`max_retries = 1`). If Ollama fails, it retries once before checking Gemini.

---

## 4. Retrieval Operation Inventory & Behavior

### 4.1 Database Retrieval Inventory

| Step | Caller | Method / Query Type | Tables Accessed | Purpose | Opportunity / Bottleneck |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. Auth & Issue** | `analysis.py` | `db.query(Issue).join(Repository)` | `issues`, `repositories` | Authorize user ownership of repository | Essential. Fast PK/Index lookup (<1ms). |
| **2. Index Status** | `triage_service.py` | `db.query(CodeIndexStatus)` | `code_index_statuses` | Determine repository indexing state | Essential. Fast index lookup (<1ms). |
| **3. Legacy Evidence** | `triage_service.py` | `_repository_evidence()` | `code_chunks` | Legacy unindexed `ILIKE` substring search | **CRITICAL BOTTLENECK:** 3–6s unindexed scan. **100% dead code / discarded.** |
| **4. Graph Repo Info**| `graph.py` | `db.query(Repository)` | `repositories` | Get repository full name | Duplicate of Step 1; could be passed in state. |
| **5. Initial RAG** | Node 2 | `RAGService.retrieve_evidence()` | `code_chunks_fts`, `code_chunks` | Fetch top-5 candidate chunks | Fast FTS5 candidate selection (~100ms). |
| **6. Multi-Hop RAG** | Node 4 | `RAGService.retrieve_evidence()` | `code_chunks_fts`, `code_chunks` | Fetch 1–2 queries for callees | Fast FTS5 candidate selection (~100ms each). |
| **7. Final Persistence**| Node 12 | `db.query(IssueAnalysis).filter()` | `issue_analyses` | Insert or update analysis record | Essential. Fast PK lookup + flush. |
| **8. Recommendation**| Node 12 | `db.query(ActionRecommendation)` | `action_recommendations` | Delete old recs and insert new | Clean transaction flush + commit. |

### 4.2 Repository Scoping & Evidence Flow
- **Scoping Integrity:** Repository scoping (`repository_id == issue.repository_id`) is strictly preserved across all RAG queries. Cross-repository leakage was not observed in any query.
- **Evidence Movement:** Chunks retrieved in Node 2 and Node 4 are placed in `state["evidence"]`. They are formatted into text prompts via `_format_evidence_context()` and supplied to nodes 3, 5, 7, and 8.
- **Caching Opportunity:** Multi-hop queries within the same investigation do not cache intermediate token vectors or overlapping candidate sets. However, FTS5 execution is fast enough (<1 ms engine-space) that candidate querying is no longer the primary bottleneck.

---

## 5. Evidence & Reasoning Quality Findings

### 5.1 Evidence Selection & Ranking
- Evidence chunks are ranked by `RAGService.hybrid_relevance_score()`, combining:
  1. Dense semantic cosine similarity (128-dim embedding hash).
  2. Sparse lexical BM25 / token match.
  3. File path keyword match bonus.
- While effective for single-file bugs, this ranking penalizes architectural issues whose description spans documentation or interface definitions without matching specific function identifiers.

### 5.2 Strengths in Grounding & Anti-Hallucination
1. **Target File Verification:** In Node 8 (`generate_patch_node`), the model verifies `target_file` against `matching_chunk = next((c for c in evidence if c.get("file_path") == target_file), None)`. If the target file is absent from the verified context, it refuses to generate a patch (`can_safely_patch = False`).
2. **AST Syntax Validation:** In Node 9 (`validate_patch_node`), the patch is applied in-memory to the source snippet and parsed with `ast.parse()`. Malformed Python code is caught before persisting or returning.
3. **Execution Honesty:** `generate_tests_node` hardcodes `was_executed = False`. It never falsely claims that generated tests were executed against a live test harness.

### 5.3 Quality Gaps & Failure Modes
1. **Shallow Citation Verification:** `validate_evidence_node` only verifies that `citation.file_path` is present in `valid_paths = {c["file_path"] for c in evidence}`. It does **not** check whether `start_line` and `end_line` exist within that chunk's line span, nor does it verify that the cited snippet text matches the source chunk.
2. **Hypothesis vs. Confirmed Finding Ambiguity in Storage:** While `RootCauseAnalysis` contains `is_confirmed: bool`, the persisted `IssueAnalysis` table only provides a single text column `root_cause_hypothesis`. The database schema does not store whether the root cause was verified against source code or remained a speculative hypothesis.
3. **Prompt Dilution with Large Chunks:** When multi-hop retrieval retrieves up to 8 chunks (accumulating 30KB–35KB of text), smaller models (Llama 3.2 3B) experience severe context dilution, often dropping JSON formatting or hallucinating file paths.
4. **Dropped API Separation Fields:** As noted in Section 2, `reporter_claims`, `repository_facts`, `ai_hypotheses`, and `unknowns` are omitted in `finalize_output_node()`, returning empty arrays to the frontend.

---

## 6. Performance Bottlenecks: Measured vs. Inferred

### 6.1 Telemetry & Measurements Summary

| Pipeline Component | Measurement Status | Measured Latency | Latency Driver |
| :--- | :--- | :--- | :--- |
| **Pre-Computation ILIKE Scan** | **Measured** (Phase 2.5.7) | **3,000 to 5,720 ms** | Unindexed `CodeChunk.content.ilike` scan in `_repository_evidence()`. |
| **FTS5 Candidate Retrieval** | **Measured** (Phase 2.5.8C-4/5) | **81 to 614 ms** | SQLite FTS5 index match + ORM joins. |
| **Node 1: Understand Issue** | **Measured** (Phase 2.5.7) | **18,200 ms** | Local Ollama JSON generation. |
| **Node 3: Analyze Evidence** | **Measured** (Phase 2.5.7) | **22,400 ms** | Local Ollama JSON generation. |
| **Node 5: Root Cause** | **Measured** (Phase 2.5.7) | **26,100 ms** | Local Ollama JSON generation. |
| **Node 7: Solution Plan** | **Measured** (Phase 2.5.7) | **21,800 ms** | Local Ollama JSON generation. |
| **Node 8: Generate Patch** | **Measured** (Phase 2.5.7) | **25,600 ms** | Local Ollama JSON generation. |
| **Node 11: Generate Tests** | **Measured** (Phase 2.5.7) | **22,100 ms** | Local Ollama JSON generation. |
| **Node 9: AST Patch Validation** | **Measured** (Phase 2.5.7) | **5 to 8 ms** | In-memory Python `ast.parse()`. |
| **Node 12: DB Finalize** | **Measured** (Phase 2.5.7) | **15 to 25 ms** | SQLite transaction commit. |
| **Total End-to-End Latency** | **Measured** (Phase 2.5.7) | **143 to 175 seconds** | **Cumulative serialization of 6 LLM calls.** |

### 6.2 Key Bottlenecks Identified

1. **Dead Pre-Computation Work in `TriageService`:**
   Lines 857–895 in `triage_service.py` execute full heuristic classification, regex searches, and a 3–6 second SQL scan that are **completely unused** when the LangGraph pipeline is engaged. Removing this synchronous waste will immediately yield a **3–6 second reduction** in response time with zero architectural risk.
2. **Excessive Node Granularity (Over-Chaining):**
   Generating a solution plan (Node 7), a unified diff patch (Node 8), and verification tests (Node 11) as 3 distinct sequential LLM turns costs **~70 seconds** of inference time.
3. **LLM Evidence Sufficiency Check:**
   `analyze_evidence_node` spends **~22 seconds** of LLM inference merely to evaluate whether retrieved chunks contain symbols matching the issue description. A fast deterministic Python heuristic could make this decision in **<5 milliseconds**.

---

## 7. Reliability Gaps

1. **Client HTTP Timeout Vulnerability:**
   A full investigation requires 140–175 seconds. Standard reverse proxies (Nginx, Cloudflare) and frontend development servers (Vite) default to 60-second timeouts. If the HTTP client times out while the backend is on Node 5, the server continues executing in the background, wasting compute.
2. **Cascading Failure on Offline Ollama:**
   When Ollama is offline and `GEMINI_API_KEY` is unset:
   - Each node's call to `llm_service.generate()` fails twice (`max_retries = 1`).
   - Node-level 1-shot retries trigger another 2 failed attempts.
   - Across 6 nodes, the system makes **up to 24 doomed socket/connection attempts**, causing an artificial 10–20 second delay before falling back to heuristics.
3. **Prompt Length Overflow on Multi-Hop Retrieval:**
   When `multi_hop_retrieval_node` accumulates 8 chunks without truncation guards, prompts can reach 35,000 characters. Small local models fail JSON schema constraints on prompts of this scale.

---

## 8. Prioritized Recommendations

| Priority | Recommendation | Impact | Complexity |
| :--- | :--- | :--- | :--- |
| **P0 (Critical)** | **Eliminate Wasted Heuristic Pre-Computation in `triage_service.py`:** Directly invoke `solve_issue_graph()` without running the redundant `_repository_evidence()` unindexed SQL scan. | **Saves 3–6s immediately**; stops unindexed database scans. | Low (5 lines changed) |
| **P0 (Critical)** | **Fast-Fail on Offline Ollama:** If Ollama is detected as offline on the first node and no fallback key exists, short-circuit subsequent LLM calls to immediate fallback rather than retrying 24 times. | **Saves 15–20s** during offline/fallback operations. | Low |
| **P1 (High)** | **Deterministic Evidence Analysis:** Replace Node 3 LLM call with a deterministic symbol/citation completeness validator. | **Saves 22s**; eliminates 1 full LLM call per run. | Medium |
| **P1 (High)** | **Consolidate Solution & Patch Generation:** Merge Node 7 (Solution Plan) and Node 8 (Patch Generation) into a unified LLM prompt. | **Saves 22–26s**; reduces sequential LLM turns by 1. | Medium |
| **P2 (Medium)** | **Parallelize Test Generation:** Execute Node 11 (Generate Tests) concurrently with Node 8 (Generate Patch) using `asyncio.gather()`. | **Saves 22s** on happy path. | Medium |
| **P2 (Medium)** | **Strict Line-Range Citation Verification:** Upgrade `validate_evidence_node` to verify that citation start/end lines fall within the retrieved chunk's line boundaries. | Prevents ungrounded citation hallucinations. | Low |
| **P3 (Low)** | **Populate 4-Way Evidence Breakdown in API Schema:** Populate `reporter_claims`, `repository_facts`, `ai_hypotheses`, and `unknowns` in `finalize_output_node`. | Restores frontend UI contract fidelity. | Low |

---

## 9. Verification & Test Suite Inventory

The following automated test suites are active and available to verify issue investigation behavior:

- `backend/tests/test_phase212_langgraph_solver.py`:
  - **11 tests** covering patch validation, AST parsing, issue understanding, multi-hop bounds, evidence validation, and end-to-end graph execution.
  - Verified: **11/11 passed in 1.59s**.
- `backend/tests/test_triage.py`:
  - **59 tests** covering stack trace extraction, error classification, reproduction detection, triage routing, caching, and model versioning.
  - Verified: **59/59 passed in 3.71s**.
- `backend/tests/test_triage_stage4.py`:
  - **4 tests** covering edge cases in issue text extraction and category assignment.

---

## 10. Items That Could Not Be Verified

1. **Live Multi-Hop Routing Behavior on Authentic Large Models:**
   Because Ollama was offline during this audit phase, live multi-hop routing frequency and real-world token consumption could not be remeasured live; figures cited reflect historical measurements from Phase 2.5.7.
2. **Frontend UI Rendering of `ActionRecommendations`:**
   The frontend user interface was not probed via browser in this read-only backend audit.

---

## 11. Proposed Minimal Implementation Plan (Phase 2.5.8D-2)

> [!NOTE]
> This plan is proposed for review only. In strict accordance with the prompt guidelines, **no code has been modified**.

### Step 1: Pre-Computation Bypass in `TriageService`
- In `backend/app/services/triage_service.py:diagnose_issue()`, check immediately if the LangGraph solver is active.
- If active, bypass lines 857–895 (`_repository_evidence()`, heuristic classification, and dummy recommendations) and delegate directly to `solve_issue_graph()`.
- Estimated benefit: **Eliminates 3–6 seconds of wasted unindexed database scans.**

### Step 2: Deterministic Evidence Analysis (Node 3 Optimization)
- In `backend/app/agents/issue_solver/nodes.py:analyze_evidence_node()`, check whether extracted technical terms and error symbols appear in the retrieved chunks.
- If all key symbols are covered, immediately mark `is_sufficient = True` without making an LLM call. Only invoke the LLM if symbols are completely missing.
- Estimated benefit: **Saves ~22 seconds of inference time.**

### Step 3: Citation Span Validation Enhancement
- In `backend/app/agents/issue_solver/nodes.py:validate_evidence_node()`, check that `cit["start_line"] >= chunk["start_line"]` and `cit["end_line"] <= chunk["end_line"]`.
- Estimated benefit: **Eliminates line-number hallucination vulnerabilities.**

### Step 4: Verification Suite Execution
- Run `backend/tests/test_phase212_langgraph_solver.py` and `backend/tests/test_triage.py`.
- Benchmark end-to-end investigation latency on a sample issue.
