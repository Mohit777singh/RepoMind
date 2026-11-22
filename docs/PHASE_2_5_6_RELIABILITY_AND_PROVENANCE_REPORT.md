# Phase 2.5.6 — Reliability & Provenance Integration Report

**Date**: November 17, 2026  
**Status**: COMPLETE (Verified & Validated)  
**Verification Pass Rate**: 102/102 Tests Passed (100%), Frontend Build 0 Errors  

---

## Executive Summary

Phase 2.5.6 resolves the critical reliability, compatibility, and observability gaps identified in the Phase 2.5.5 read-only audit. All modifications followed strict non-destructive constraints: zero database mutations, zero framework additions, zero mocked AI introduced into production code, and zero regressions across legacy or newly structured pipelines.

### Key Achievements
1. **Historical Schema Compatibility (P0)**: Eliminated Pydantic v2 validation errors on historical records where `field_provenance` or `triage_source` were `NULL`, guaranteeing 100% backward compatibility without mutating database rows.
2. **Outdated Test Fixture & Mock Alignment**: Corrected the service ownership traversal in `test_triage.py` (`rag_service.embedding_service`) and mock prompt dispatch string in `test_phase212_langgraph_solver.py`.
3. **Cold-Start Resilience**: Isolated test-only timeouts for live Ollama inference (90s) in `test_rag_pipeline.py` while keeping production API timeout settings (`LLM_TIMEOUT_SECONDS = 30`) intact.
4. **End-to-End Field Provenance Flow**: Integrated `field_provenance` directly into `GraphInvestigationResult` (`schemas.py`), carried through `nodes.py` (`finalize_output_node`), persisted to ORM, exposed via Pydantic API response schema, and rendered in the React UI.
5. **Field-Level Provenance UI**: Added dedicated badge indicators and a diagnostic summary bar to `IssueDetailModal.tsx` distinguishing `AI Inferred` (`ai_validated`), `Rule-Based` (`deterministic_fallback`), and `Unrecorded` provenance states.

---

## 1. Detailed Implementation by Task

### Task 1 — Historical Analysis Compatibility (P0)
- **Target File**: `backend/app/schemas/issue_analysis.py`
- **Problem**: Historical records in the database have `field_provenance = NULL` and occasionally `triage_source = NULL`. Pydantic v2 rejected these records with `Input should be a valid dictionary` / `Input should be a valid string`. Additionally, mutable dictionary defaults (`default={}`) risked shared state.
- **Changes Applied**:
  - `triage_source: str | None = Field(default="ai_langgraph")`
  - `field_provenance: dict[str, str] = Field(default_factory=dict)`
  - Converted all mutable list defaults across `IssueAnalysisResponse` to `Field(default_factory=list)`.
  - Added `@field_validator("field_provenance", mode="before")` to coerce `None` to `{}`.
  - Added `@field_validator("triage_source", mode="before")` allowing explicit `None` while defaulting missing keys.
  - Added `@field_validator` for list and boolean fields (`affected_files`, `key_symbols`, `investigation_steps`, `related_pull_requests`, `similar_issue_ids`, `reproduced`) to prevent `None` validation failures from raw ORM models.
- **Regression Test Suite**: Created `backend/tests/test_issue_analysis_compatibility.py` verifying:
  - Historical record with `field_provenance = None`
  - Historical record with `triage_source = None`
  - Record with populated field-level provenance
  - Clean JSON serialization via `model_dump(mode="json")` and `model_dump_json()`

### Task 2 — Outdated Test References
- **`backend/tests/test_triage.py`**:
  - *Location*: Line 403 in `test_triage_embedding_service_injection`.
  - *Change*: Updated `triage_svc.embedding_service` to `triage_svc.rag_service.embedding_service` to reflect Phase 2.3A service modularization.
- **`backend/tests/test_phase212_langgraph_solver.py`**:
  - *Location*: Line 407 in mock prompt router.
  - *Change*: Updated condition to `elif "Investigate the issue based strictly" in prompt or "Investigate the root cause" in prompt:`. In Phase 2.5.4, prompt templates were tightened to strictly constrain evidence; the mock was failing to match the updated template, erroneously falling back to deterministic classification.

### Task 3 — Ollama Cold-Start Timeout Isolation
- **Target File**: `backend/tests/test_rag_pipeline.py`
- **Location**: Line 435 in `test_live_ollama_generation_if_available`.
- **Change**: Added `timeout_seconds=90` explicitly to the test's `llm_service.generate()` call.
- **Rationale**: On Windows with Llama 3.2 (2.0GB model weights), the initial load from disk to VRAM/RAM takes ~25–45 seconds. Production API request timeout remains at 30 seconds to maintain high responsiveness; integration tests now tolerate cold start without failing.

### Task 4 — GraphInvestigationResult Schema Integration
- **`backend/app/agents/issue_solver/schemas.py`**:
  - Added `field_provenance: dict[str, str] = Field(default_factory=dict)` to `GraphInvestigationResult`.
- **`backend/app/agents/issue_solver/nodes.py`**:
  - Updated `finalize_output_node` to pass `field_provenance=field_provenance` when instantiating `GraphInvestigationResult`.
  - Provenance map accurately records `"ai_validated"` or `"deterministic_fallback"` for:
    - `category`
    - `priority`
    - `priority_rationale`
    - `root_cause`
    - `recommended_solution`

### Task 5 — Frontend Field-Level Provenance Visibility
- **Target File**: `frontend/src/components/IssueDetailModal.tsx`
- **Changes Applied**:
  - Implemented `renderFieldProvenanceBadge(source?: string, label?: string)` helper with custom styling and tooltips:
    - `ai_validated`: Emerald badge (`bg-emerald-500/15 text-emerald-400 border-emerald-500/30`), tooltip: *"AI Inferred: Generated and validated by model reasoning"*.
    - `deterministic_fallback`: Amber badge (`bg-amber-500/15 text-amber-400 border-amber-500/30`), tooltip: *"Rule-Based: Applied via fallback heuristics"*.
    - Unrecorded / Missing: Slate badge (`bg-slate-800 text-slate-400 border-slate-700`), tooltip: *"Unrecorded: Historical analysis without granular field provenance"*.
  - Added **Field Provenance Summary Bar** at the top of the Diagnosis Tab, displaying the classification, priority, rationale, root cause, and solution provenance badges side-by-side.
  - Added inline provenance badges adjacent to:
    - Classification category header
    - Priority triage header
    - Priority rationale block
    - Root cause analysis section
    - Actionable recommendations header
    - Proposed code patch / solution header

---

## 2. Test Verification Summary

| Test Suite | Tests Run | Passed | Failed | Duration | Scope |
|---|---|---|---|---|---|
| `test_phase2_5_4_structured_output.py` | 10 | 10 | 0 | 1.48s | Structured JSON enforcement, 1-shot retry, fallback safety |
| `test_issue_analysis_compatibility.py` | 5 | 5 | 0 | 0.14s | Backward compatibility with NULL field_provenance & triage_source |
| `test_phase212_langgraph_solver.py` | 11 | 11 | 0 | 1.75s | LangGraph issue solver workflow, mock routing & fallback |
| `test_triage.py` | 59 | 59 | 0 | 4.17s | Triage service classification, priority rubrics, RAG injection |
| `test_rag_pipeline.py` | 17 | 17 | 0 | 177.83s | Full RAG pipeline, live Ollama generation (cold start), schema checks |
| **Backend Total** | **102** | **102** | **0** | **~185s** | **100% Pass Rate** |
| **Frontend Build** (`npm run build`) | — | **0 Errors** | **0** | **7.83s** | **TypeScript strict type check & Vite bundle generation** |

---

## 3. Backward Compatibility & Data Integrity Confirmation

1. **Zero Database Modifications**: No SQLite or PostgreSQL migrations were run; no table schemas or existing records were modified.
2. **Schema Resilience**: Historical analyses that lack field provenance return `{}` cleanly; historical records with `triage_source = NULL` serialize without crashing API endpoints.
3. **No Breaking Frontend Contract**: TypeScript definitions (`types.ts`) define `field_provenance?: Record<string, string>`, gracefully handling both historical and newly analyzed issues.

---

## 4. End-to-End Provenance Trace

```mermaid
flowchart LR
    A["LLM Inference / Fallback Node\n(nodes.py)"] -->|"tracks source per field"| B["GraphInvestigationResult\n(schemas.py)"]
    B -->|"persists field_provenance"| C["IssueAnalysis ORM\n(models/issue_analysis.py)"]
    C -->|"validates with safe defaults"| D["IssueAnalysisResponse\n(schemas/issue_analysis.py)"]
    D -->|"GET /api/v1/issues/{id}/analysis"| E["React Frontend\n(IssueDetailModal.tsx)"]
    E -->|"renders badges"| F["User UI\n(AI Inferred vs Rule-Based)"]
```

---

## 5. Remaining Items & Recommendations

1. **Repo 7 (FastAPI) Code Indexing**:
   - The read-only audit revealed that Repo 7 only has 12 documentation chunks indexed because tree-sitter Python bindings were previously unbuilt in the environment.
   - Now that tree-sitter / ast-based parsing is supported, running an incremental re-index of Repo 7 Python files will enable code-grounded retrieval for Python issues.
2. **Controlled 10-Issue Live Evaluation**:
   - With structured output enforced, 1-shot retry fixed, prompt evidence bounded, and provenance transparently displayed, the system is primed for the controlled Phase 2.6 live evaluation across the benchmark issues.
