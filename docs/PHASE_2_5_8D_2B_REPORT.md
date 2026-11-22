# Phase 2.5.8D-2B: Evidence and Citation Validation Report

**Execution Date:** November 20, 2026  
**Auditor & Implementer:** Antigravity AI Assistant  
**Target:** RepoMind LangGraph Issue Solver Pipeline (`backend/app/agents/issue_solver/nodes.py`, `backend/app/services/llm_service.py`)  
**Scope:** Strict evidence grounding, citation line-range verification, source snippet authenticity matching, cross-repository isolation, and claim-versus-fact separation.  
**Deliverable:** `PHASE_2_5_8D_2B_REPORT.md`

---

## 1. Executive Summary

In Phase 2.5.8D-1, an architectural audit revealed that citation validation in `validate_evidence_node` was limited to a shallow check: verifying only whether `citation.file_path` existed in the retrieved set of file paths (`valid_paths`). It did not verify whether cited line numbers were valid integers, whether line ranges overlapped actual retrieved chunks, whether code snippets genuinely matched repository source code, or whether evidence belonged to the investigated repository.

In **Phase 2.5.8D-2B**, a rigorous, multi-tiered evidence validation engine was implemented in `validate_evidence_node` alongside robust claim grounding in `finalize_output_node`.

### Key Outcomes:
1. **Multi-Tiered Verification:** Every citation now undergoes source identity verification, repository isolation scoping, integer line-range validation, chunk line boundary overlap validation, and multi-tier whitespace-normalized snippet matching.
2. **Strict Anti-Hallucination Guardrails:** AI-generated citations with nonexistent file paths, wrong repository IDs, reversed line numbers, out-of-bounds line ranges, or fabricated code snippets are immediately rejected and flagged as `ungrounded_citations` with specific rejection reasons.
3. **Claim Grounding & Fact Integrity:** Unverified claims cannot mark a root cause as `is_confirmed`. Hallucinated or ungrounded file paths are strictly excluded from `affected_components` and `repository_facts`, and are automatically mapped to explicit `unknowns` / `assumptions`.
4. **Zero Regressions:** All 96 tests across four test suites pass cleanly:
   - `backend/tests/test_phase2_5_8d_2b_evidence_validation.py`: **12/12 passed** (1.08s)
   - `backend/tests/test_phase212_langgraph_solver.py`: **15/15 passed** (1.69s)
   - `backend/tests/test_triage.py`: **59/59 passed** (3.25s)
   - `backend/tests/test_triage_stage4.py`: **10/10 passed** (1.14s)

---

## 2. Before vs. After Validation Behavior

| Validation Dimension | Before Phase 2.5.8D-2B | After Phase 2.5.8D-2B |
| :--- | :--- | :--- |
| **File Path Checking** | Only checked `cit["file_path"] in valid_paths`. Raw strings compared without path normalization. | Normalizes paths (forward slashes, strips leading `./` and `/`). Verifies file belongs to the target repository. |
| **Repository Scoping** | Chunks from other repositories could validate if they leaked into state. | Chunks are strictly scoped by `repository_id == target_repo_id`. Evidence from another repository fails with `wrong_repository`. |
| **Line Number Validity** | Completely unchecked. Non-integers, negative numbers, and `start > end` were accepted. | Strictly checks `int(start_line) > 0` and `int(end_line) > 0`. Start line must not exceed end line (`start <= end`). Rejects with `invalid_line_numbers` or `reversed_line_range`. |
| **Chunk Range Overlap** | Unchecked. Model could cite L100-L120 even if retrieved chunk was only L10-L30. | Enforces range overlap: `max(start_line, chunk_start) <= min(end_line, chunk_end)`. Rejects out-of-bounds citations with `lines_outside_retrieved_chunk`. |
| **Snippet Verification** | Completely ignored. Model could cite fabricated or modified code. | Multi-tier verification against chunk content: (1) exact substring, (2) line-trimmed normalized, (3) whitespace-collapsed, (4) token-level subsequence with quote normalization. Rejects with `snippet_mismatch`. |
| **Claim Grounding (`is_confirmed`)** | Model could output `"is_confirmed": true` even if citations were fabricated or empty. | A root cause is confirmed **only** if it has at least one verified citation AND zero ungrounded citations. Any ungrounded citation forces `is_confirmed = False`. |
| **Affected Components** | Extracted from unvalidated `supporting_citations` or raw evidence. | Populated strictly from `confirmed_citations` or verified repository evidence chunks, never from ungrounded paths. |
| **4-Way Evidence Breakdown** | Ungrounded claims had no structured tracking. | Ungrounded citations are converted to explicit uncertainties in `unknowns`. Verified chunks form `repository_facts`. Issue text forms `reporter_claims`. AI hypotheses form `ai_hypotheses`. |

---

## 3. Exact Files and Functions Changed

### 1. `backend/app/agents/issue_solver/nodes.py`
- **Added `normalize_file_path(path: str | None) -> str`**: Normalizes path separators and strips leading `./` for reliable cross-platform comparisons.
- **Added `normalize_snippet_text(text: str) -> str`**: Normalizes line-by-line whitespace and removes empty lines for robust indentation comparison.
- **Added `snippet_tokens(text: str) -> list[str]`**: Tokenizes code text and normalizes single/double quotes.
- **Added `is_token_subsequence(sub: list[str], full: list[str]) -> bool`**: Verifies contiguous token subsequence matching.
- **Added `verify_citation_snippet(snippet: str | None, chunk_content: str | None) -> bool`**: Executes the 4-tier snippet verification.
- **Added `validate_single_citation(cit, evidence, target_repo_id) -> tuple[bool, str | None, dict]`**: Validates a single citation against path, repository, line range, and snippet rules.
- **Updated `validate_evidence_node(state)`**: Validates all citations, splits into `confirmed_citations` and `ungrounded_citations`, updates `root_cause["is_confirmed"]`, records uncertainties, and computes evidence sufficiency.
- **Updated `finalize_output_node(state, db)`**: Derives `affected_files` exclusively from verified citations/evidence, scopes `repository_evidence` to `repo_id`, and appends ungrounded citations to assumptions/unknowns.

### 2. `backend/app/services/llm_service.py`
- **Updated `_generate_mock_response()`**: Updated deterministic mock citation extraction to extract the genuine evidence code snippet directly from the prompt's evidence block rather than returning a placeholder string (`"verified evidence line"`).

### 3. `backend/tests/test_phase2_5_8d_2b_evidence_validation.py`
- **Created test suite**: Implemented 12 comprehensive unit and integration tests covering all required validation scenarios.

---

## 4. New Tests and Results

The dedicated test suite `backend/tests/test_phase2_5_8d_2b_evidence_validation.py` covers 12 targeted scenarios:

| # | Test Name | Validation Scenario Tested | Result |
| :-: | :--- | :--- | :-: |
| 1 | `test_1_valid_citation_and_matching_line_range` | Valid citation overlapping retrieved chunk lines [30–60] | **PASSED** |
| 2 | `test_2_nonexistent_file_path` | Rejection of file path not present in retrieved evidence | **PASSED** |
| 3 | `test_3_wrong_repository_identity` | Rejection of evidence from another repository (`repository_id=99` vs `1`) | **PASSED** |
| 4 | `test_4_invalid_line_numbers` | Rejection of non-integer, negative, or zero line numbers | **PASSED** |
| 5 | `test_5_reversed_line_range` | Rejection of reversed ranges (`start_line=55 > end_line=35`) | **PASSED** |
| 6 | `test_6_line_range_outside_retrieved_chunk` | Rejection of lines [100–120] when chunk only covers [30–60] | **PASSED** |
| 7 | `test_7_fabricated_snippet` | Rejection of fabricated code snippet not matching chunk | **PASSED** |
| 8 | `test_8_whitespace_normalized_valid_snippet` | Acceptance of valid snippet with formatting/quote differences | **PASSED** |
| 9 | `test_9_missing_citation` | Safe failure when citations are missing (`is_confirmed=False`) | **PASSED** |
| 10 | `test_10_partial_evidence_with_mixed_valid_and_invalid_citations` | Preservation of valid citations while rejecting invalid ones | **PASSED** |
| 11 | `test_11_unsupported_claim_not_presented_as_repository_fact` | Unsupported claim forced to hypothesis/unknown; excluded from facts | **PASSED** |
| 12 | `test_12_empty_evidence` | Safe rejection of citations when retrieved evidence is empty | **PASSED** |

### Complete Test Run Summary:
```
backend/tests/test_phase2_5_8d_2b_evidence_validation.py ............    [100%]
12 passed in 1.08s

backend/tests/test_phase212_langgraph_solver.py ...............          [100%]
15 passed in 1.69s

backend/tests/test_triage.py ........................................... [ 72%]
................                                                         [100%]
59 passed in 3.25s

backend/tests/test_triage_stage4.py ..........                           [100%]
10 passed in 1.14s

============================= 96 passed in 7.16s ==============================
```

---

## 5. Examples of Citations Now Rejected

### Example 1: Line Range Outside Retrieved Chunk
- **Retrieved Chunk:** `app/auth/session.py` (L30–L60)
- **AI Citation:** `{"file_path": "app/auth/session.py", "start_line": 100, "end_line": 120}`
- **Before:** Accepted (because `session.py` existed in chunk list).
- **After:** **REJECTED** with reason: `lines_outside_retrieved_chunk`.

### Example 2: Fabricated Code Snippet
- **Retrieved Chunk:** `app/auth/session.py` containing `payload = decode_jwt(token)`
- **AI Citation:** `{"file_path": "app/auth/session.py", "start_line": 30, "end_line": 40, "snippet": "def delete_all_accounts(): db.drop_all()"}`
- **Before:** Accepted without inspection.
- **After:** **REJECTED** with reason: `snippet_mismatch`.

### Example 3: Cross-Repository Leaked Evidence
- **Investigation Scope:** Repository ID `1`
- **Leaked Chunk:** `app/auth/session.py` with `repository_id = 99`
- **AI Citation:** `{"file_path": "app/auth/session.py", "start_line": 30, "end_line": 40}`
- **Before:** Accepted without checking repository ownership.
- **After:** **REJECTED** with reason: `wrong_repository`.

### Example 4: Reversed or Malformed Line Numbers
- **AI Citation:** `{"file_path": "app/auth/session.py", "start_line": 55, "end_line": 35}` or `{"start_line": "unknown"}`
- **Before:** Passed to database/API or crashed during downstream parsing.
- **After:** **REJECTED** with reason: `reversed_line_range` or `invalid_line_numbers`.

---

## 6. Remaining Grounding Limitations

1. **Semantic Drift:** Token-level and whitespace-normalized snippet matching verifies that the code text genuinely exists in the repository. However, it cannot verify whether the LLM's natural language explanation of what that snippet does is logically correct.
2. **Chunk Boundary Truncation:** If a bug spans 80 lines and the chunk is capped at 60 lines, lines 61–80 will not be verified unless retrieved in a separate chunk. This is the intended behavior: RepoMind does not guess lines outside verified context.

---

## 7. API Compatibility Results

- **Pydantic Schema Compliance:** `IssueAnalysisResponse.model_validate(analysis)` verified across all test suites.
- **4-Way Evidence Breakdown:**
  - `reporter_claims`: Populated from issue title, body, and extracted stack trace frames.
  - `repository_facts`: Populated strictly from verified chunks belonging to the repository under investigation.
  - `ai_hypotheses`: Populated from `root_cause_hypothesis` and alternative explanations.
  - `unknowns`: Populated from explicit uncertainties, assumptions, and ungrounded citation notices.
- **Production Database Safety:** Zero schema changes, zero database mutations. `repomind.db` and backup `repomind_backup_20261118_203558.db` remain untouched and idle.
