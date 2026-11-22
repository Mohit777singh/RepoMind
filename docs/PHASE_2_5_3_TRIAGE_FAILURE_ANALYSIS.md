# Phase 2.5.3 — AI Triage Failure Analysis (AUDIT ONLY)

**Date**: November 13, 2026  
**Auditor**: Antigravity AI Assistant  
**Scope**: Read-only diagnostic audit of Phase 2.5.2 live evaluation results, LangGraph execution logs, database records, and git modifications.  
**Strict Policy**: ZERO code modifications, ZERO database mutations, ZERO prompt tuning on memorized answers, ZERO keyword rule additions.

---

## Executive Summary

Phase 2.5.2 introduced test-path unification, defensive Pydantic schema validation, impact-based priority rubrics, and provenance tracking. However, initial live evaluation on the 10 authentic GitHub issues revealed unexpected triage behavior:
- **Category Accuracy dropped to 3/10 (30%)** (from 7/10 in Phase 2.4).
- **6 out of 10 issues were flagged with `triage_source: partial_fallback`**, and all 6 received `category: bug` and `priority: P3_LOW`.
- **4 out of 10 issues completed with `triage_source: ai_langgraph`**, but 3 of those 4 were also classified as `category: bug`.
- **Issue #7 remained `P2_MEDIUM`** instead of elevating to `P1_HIGH`.

### Core Confirmed Findings:
1. **The Silent Parsing Fallback Trap**: In `backend/app/agents/issue_solver/nodes.py`, `root_cause_investigation_node` did not raise an exception when the LLM returned non-JSON text. The statement `if parsed:` evaluated to `False` on an empty dictionary `{}`. Consequently, **the 1-shot retry never triggered**, and the node silently fell back to the legacy regex engine.
2. **Context Dilution from Large Multi-Hop Evidence**: For 6 of the 10 issues, multi-hop retrieval accumulated up to 8 evidence chunks (including full workflow `.lock.yml` files and issue `.md` archives), inflating the prompt to **30,000–35,000 characters**. Under this massive prompt, Llama 3.2 dropped JSON formatting and outputted conversational markdown prose (`**Category:** Bug\n**Priority:** P2_MEDIUM...`).
3. **Regex Fallback "Bug" Monoculture**: Whenever `root_cause_investigation_node` fell back, `TriageService.classify_category()` was invoked. Lacking explicit labels on untagged issues, the regex heuristic classified **100% of fallback issues (6/6) as `bug`** and defaulted their priority to **`P3_LOW` (confidence 0.55)** with the static rationale `"P3_LOW is provisional because the issue text does not establish impact scope, urgency, or affected users."`
4. **Cognitive Framing in Issue Understanding**: For the remaining issues where the LLM did produce valid JSON (#3, #51), `understand_issue_node` converted neutral questions or improvement requests into "actual-versus-expected failures" (e.g. framing Issue #3 as *"Blocks the event loop and returns a full response instead"*). When `root_cause_investigation_node` was asked to *"explain the exact failure mechanism"*, Llama 3.2 naturally inferred that a defect existed, classifying questions and feature requests as bugs.
5. **Local Testing Context in Issue #7**: Issue #7 was classified as `P2_MEDIUM` by genuine LLM reasoning because the issue text stated: *"When testing the MCP gateway locally, tool calls fail..."*. Under the new impact rubric, the model evaluated local testing failures as non-critical edge cases with available workarounds rather than production-wide service outages.

---

## 1. Investigation A — Per-Issue Category Classification

The table below contrasts the Ground Truth, the Raw Model Output, the Fallback Output (if invoked), the Final Persisted Category, and the Graph Node supplying the final value.

### Comprehensive 10-Issue Category Matrix

| Issue # | Repository | Issue Title | Ground Truth | Raw Model Output | Final Persisted | Supplying Node | Mechanism of Final Category |
|---|---|---|---|---|---|---|
| **#15074** | Repo 1 | Feature request: enforce read-only GitHub API access with a proxy --read-only flag | `feature_request` | Non-JSON text / timeout | `bug` | `root_cause` (Fallback) | LLM generated prose on 34KB prompt; `extract_json_from_text` returned `None`; silent fallback to `classify_category()` assigned `bug`. |
| **#15198** | Repo 1 | [aw] Guard Status Tracker: finished without a terminal safe output | `bug` | `**Category:** Bug` (Markdown prose) | `bug` | `root_cause` (Fallback) | Prompt was 34,046 chars; model output prose without braces; regex fallback assigned `bug`. (Matched GT by coincidence). |
| **#7** | Repo 1 | sys___init requirement breaks standard MCP client compatibility | `bug` | `{"category": "bug"}` (Valid JSON) | `bug` | `root_cause` (AI) | Shorter context allowed valid JSON generation; model accurately reasoned about `requireSession()` breakage. |
| **#275** | Repo 1 | Proposal: File system permissions for MCP servers running in Docker containers | `feature_request` | Non-JSON prose | `bug` | `root_cause` (Fallback) | Long prompt caused prose output; silent fallback triggered; regex engine saw words "syntax" and "mounting" and classified as `bug`. |
| **#13** | Repo 1 | Expunge mentions of flowguard from the codebase | `improvement` | Non-JSON prose | `bug` | `root_cause` (Fallback) | Prose output caused silent fallback; regex engine lacks rule for "expunge/rename" and defaulted to `bug`. |
| **#15** | Repo 1 | markdown report | `feature_request` | Non-JSON prose | `bug` | `root_cause` (Fallback) | Concise 2-word title provided no signal to regex fallback; defaulted to `bug`. |
| **#23** | Repo 1 | Word gateway is appearing in tool names | `bug` | Non-JSON prose / patch retry timeout | `bug` | `root_cause` (Fallback) | Patch self-correction timed out; root cause prose output; regex fallback defaulted to `bug`. (Matched GT by coincidence). |
| **#51** | Repo 1 | [go-fan] Go Module Review: cobra (v1.8.0 → v1.10.2 upgrade recommended) | `improvement` | `{"category": "bug"}` (Valid JSON) | `bug` | `root_cause` (AI) | Model output valid JSON but deduced that missing `pflag` removal in `CONTRIBUTING.md` was an existing bug. |
| **#3** | Repo 7 | How can I return a 202 Accepted response for long running REST call? | `question` | `{"category": "bug"}` (Valid JSON) | `bug` | `root_cause` (AI) | `understand_issue` converted question into an actual failure; `ROOT_CAUSE_TEMPLATE` prompted for "failure mechanism", leading LLM to classify as bug. |
| **#6** | Repo 7 | graphql example | `documentation` | `{"category": "question"}` (Valid JSON) | `question` | `root_cause` (AI) | Model output valid JSON; recognized user was asking how to integrate FastAPI with GraphQL, classifying as `question`. |

---

### Deep-Dive on Specific Category Transitions

#### 1. Why #15074 (`feature_request` → `bug`), #275 (`feature_request` → `bug`), #13 (`improvement` → `bug`), and #15 (`feature_request` → `bug`):
- **Confirmed Cause**: **The model did NOT classify these as bugs.** The model's outputs on these issues were conversational markdown text that lacked JSON braces `{ ... }` due to extreme prompt length (30KB–35KB).
- **Confirmed Cause**: `extract_json_from_text()` returned `None`.
- **Confirmed Cause**: In `backend/app/agents/issue_solver/nodes.py#L393-L394`:
  ```python
  parsed = resp.parsed_json or {}
  if parsed:
      # build RootCauseAnalysis
  ```
  Because `{}` is falsy, the block was skipped. No exception was raised, so the 1-shot retry was bypassed.
- **Confirmed Cause**: The node dropped into `if root_cause is None:`, calling `triage_svc.classify_category()`.
- In `triage_service.py#L365-L380`, `classify_category()` checks rigid regex patterns. When no issue label is present and no exact phrase like `"feature request"` or `"please add"` matches the title, it defaults:
  ```python
  return "bug", 0.60
  ```
  Thus, all 4 non-bug issues were overwritten as `bug` by the deterministic fallback.

#### 2. Why #23 (`bug` → `bug`) matched Ground Truth:
- **Confirmed Cause**: In Issue #23, the model also produced non-JSON prose, triggering the deterministic fallback. The regex engine classified Issue #23 as `bug` purely by default fall-through. The match with Ground Truth was coincidental fallback behavior, not AI understanding.

#### 3. Why #3 (`question` → `bug`):
- **Confirmed Cause**: Issue #3 ran through full AI generation (`triage_source: ai_langgraph`), producing valid JSON.
- **Confirmed Cause**: The misclassification was caused by **cognitive framing across the graph**:
  1. `understand_issue_node` extracted:
     - `problem_description`: *"How can I return a 202 Accepted response for long running REST call?"*
     - `actual_behavior`: *"Blocks the event loop and returns a full response instead"*
     - `expected_behavior`: *"Return a 202 Accepted status code along with a token string..."*
  2. In `root_cause_investigation_node`, `ROOT_CAUSE_TEMPLATE` prompted:
     > *"Investigate the root cause: 1. Explain the exact failure mechanism: why does the code execute as reported?"*
  3. Because the prompt framed the situation as a code failure with an actual-vs-expected discrepancy, Llama 3.2 reasoned:
     > *"The code executes as reported because of the use of `asyncio.create_task()` without proper handling of the task's completion... The bug causes a performance regression..."*
     The model treated the maintainer's missing 202 feature as a blocking bug in FastAPI's router.

#### 4. Why #6 (`documentation` → `question`):
- **Confirmed Cause**: Issue #6 ran through full AI generation (`triage_source: ai_langgraph`).
- The issue text was: *"It would be useful to show how to accomplish integrating fastapi with graphene or another graphQL interface. Its touched on lightly in the docs, but I..."*
- Llama 3.2 evaluated this as an inquiry/question rather than a documentation bug, outputting:
  ```json
  {
    "category": "question",
    "priority": "P3_LOW",
    "priority_rationale": "The issue is a question about integrating FastAPI with GraphQL, which is not explicitly stated as a problem or expected behavior."
  }
  ```
- While Ground Truth categorized this as `documentation` (request for example documentation), the model's classification as `question` with priority `P3_LOW` was semantically defensible.

---

## 2. Investigation B — Priority Classification

### Priority Comparison Across All 10 Issues

| Issue # | Ground Truth Priority | Phase 2.4 Baseline | Phase 2.5.2 Result | Priority Origin | Final Priority Rationale |
|---|---|---|---|---|---|
| **#15074** | `P2_MEDIUM` | `P2_MEDIUM` | `P3_LOW` | Deterministic Fallback | *"P3_LOW is provisional because the issue text does not establish impact scope, urgency, or affected users."* |
| **#15198** | `P2_MEDIUM` | `P2_MEDIUM` | `P3_LOW` | Deterministic Fallback | *"P3_LOW is provisional because the issue text does not establish impact scope, urgency, or affected users."* |
| **#7** | `P1_HIGH` | `P2_MEDIUM` | `P2_MEDIUM` | AI (`root_cause`) | *"The `sys___init` function must be called before any other tool calls, which breaks compatibility with standard MCP client tools."* |
| **#275** | `P2_MEDIUM` | `P2_MEDIUM` | `P3_LOW` | Deterministic Fallback | *"P3_LOW is provisional because the issue text does not establish impact scope, urgency, or affected users."* |
| **#13** | `P3_LOW` | `P2_MEDIUM` | `P3_LOW` | Deterministic Fallback | *"P3_LOW is provisional because the issue text does not establish impact scope, urgency, or affected users."* |
| **#15** | `P3_LOW` | `P2_MEDIUM` | `P3_LOW` | Deterministic Fallback | *"P3_LOW is provisional because the issue text does not establish impact scope, urgency, or affected users."* |
| **#23** | `P2_MEDIUM` | `P2_MEDIUM` | `P3_LOW` | Deterministic Fallback | *"P3_LOW is provisional because the issue text does not establish impact scope, urgency, or affected users."* |
| **#51** | `P3_LOW` | `P2_MEDIUM` | `P2_MEDIUM` | AI (`root_cause`) | *"Non-critical bug, edge-case failure with a clear workaround."* |
| **#3** | `P3_LOW` | `P2_MEDIUM` | `P2_MEDIUM` | AI (`root_cause`) | *"The bug causes a performance regression and recurring crash with difficult workaround, but it does not result in data loss/corruption or fatal crash blocking the entire application."* |
| **#6** | `P3_LOW` | `P2_MEDIUM` | `P3_LOW` | AI (`root_cause`) | *"The issue is a question about integrating FastAPI with GraphQL, which is not explicitly stated as a problem or expected behavior."* |

---

### Priority Findings

#### 1. Why Issue #7 Remains `P2_MEDIUM` Instead of `P1_HIGH`:
- **Confirmed Cause**: In `ROOT_CAUSE_TEMPLATE`, `P1_HIGH` is defined as:
  > *"Core feature or primary workflow broken for multiple users, severe performance regression, or recurring crash with difficult or high-friction workaround."*
- `P2_MEDIUM` is defined as:
  > *"Non-critical bug, edge-case failure, unexpected behavior with a clear workaround, minor functional flaw, or moderate inconvenience in secondary features."*
- The issue body for #7 begins:
  > *"When testing the MCP gateway locally, tool calls fail with the error: sys___init must be called before any other tool calls..."*
- Because the author stated they were **testing locally**, Llama 3.2 did not interpret this as a widespread production outage affecting multiple users. It assigned `P2_MEDIUM` with the grounded rationale: *"The `sys___init` function must be called before any other tool calls, which breaks compatibility with standard MCP client tools."*
- **Conclusion**: The model followed the prompt instructions faithfully. It refused to escalate to `P1_HIGH` without explicit evidence of widespread multi-user disruption.

#### 2. Why Issues #15074 and #15198 Received `P3_LOW`:
- **Confirmed Cause**: Neither issue received `P3_LOW` from the AI model.
- In both issues, `root_cause_investigation_node` failed JSON parsing and fell back to `triage_svc.estimate_priority()`.
- In `triage_service.py#L465-L473`:
  ```python
  if severe:
      priority, score = "P0_CRITICAL", 0.95
  elif urgent:
      priority, score = "P1_HIGH", 0.85
  elif functional_impact or constrained:
      priority, score = "P2_MEDIUM", 0.75
  else:
      priority, score = "P3_LOW", 0.55
  ```
- Because neither issue contained exact regex matches for functional constraints, the fallback unconditionally assigned `P3_LOW` with score `0.55`.

---

## 3. Investigation C — Provenance Accuracy & Field-Level Origin

### Node-Level Provenance Across All 10 Issues

| Issue # | `understand_issue` | `analyze_evidence` | `root_cause` | `generate_patch` | Computed `triage_source` | Fields from Fallback |
|---|---|---|---|---|---|---|
| **#15074** | AI | Fallback | Fallback | Fallback | `partial_fallback` | `category`, `priority`, `priority_rationale`, `root_cause_hypothesis` |
| **#15198** | AI | AI | Fallback | Fallback | `partial_fallback` | `category`, `priority`, `priority_rationale`, `root_cause_hypothesis` |
| **#7** | AI | AI | AI | AI (Refused safely) | `ai_langgraph` | None (100% LLM generated) |
| **#275** | AI | AI | Fallback | Fallback | `partial_fallback` | `category`, `priority`, `priority_rationale`, `root_cause_hypothesis` |
| **#13** | AI | AI | Fallback | Fallback | `partial_fallback` | `category`, `priority`, `priority_rationale`, `root_cause_hypothesis` |
| **#15** | AI | AI | Fallback | Fallback | `partial_fallback` | `category`, `priority`, `priority_rationale`, `root_cause_hypothesis` |
| **#23** | AI | AI | Fallback | Fallback | `partial_fallback` | `category`, `priority`, `priority_rationale`, `root_cause_hypothesis` |
| **#51** | AI | AI | AI | AI (Refused safely) | `ai_langgraph` | None (100% LLM generated) |
| **#3** | AI | AI | AI | AI (Refused safely) | `ai_langgraph` | None (100% LLM generated) |
| **#6** | AI | AI | AI | AI (Refused safely) | `ai_langgraph` | None (100% LLM generated) |

### Key Provenance Finding: `partial_fallback` Masks Essential Triage Failures
- `finalize_output_node` computes `triage_source` using:
  ```python
  key_nodes = ["understand_issue", "analyze_evidence", "root_cause"]
  ai_count = sum(1 for k in key_nodes if node_prov.get(k) == "ai")
  if ai_count == len(key_nodes):
      triage_source = "ai_langgraph"
  elif ai_count > 0:
      triage_source = "partial_fallback"
  else:
      triage_source = "deterministic_fallback"
  ```
- **The Flaw**: `understand_issue` succeeded via AI in all 10 issues. As a result, even when `root_cause` failed completely and deterministic regex supplied the final `category`, `priority`, and `root_cause_hypothesis`, the output was labeled `partial_fallback` rather than indicating that core triage decisions were deterministic.
- **User Impact**: A user seeing an amber badge `AI Partial Fallback` assumes that the AI deduced the category and priority, whereas in reality, those fields were produced entirely by regex fall-through.

---

## 4. Investigation D — Structured-Output Failure & Schema Breakdown

### 1. The Context Dilution Problem
In Phase 2.1.2, `deduplicate_evidence_chunks(combined, limit=8)` was introduced to expand multi-hop retrieval coverage.
- When an issue retrieves 8 chunks of large workflow `.lock.yml` files (e.g. `guard-status-tracker.lock.yml` is ~1,000 lines), `_format_evidence_context()` produces an `evidence_context` exceeding **30,000 characters**.
- Llama 3.2 (`3.2:latest`, an 8B/3B parameter model) has a finite effective attention window. When flooded with 34KB of dense YAML before the schema instructions, **it ceases following the JSON output constraint**.

### 2. Live Reproduction Proof
We executed a targeted reproduction of `root_cause_investigation_node` on Issue #15198 using both 2 chunks and 8 chunks:
- **With 2 chunks (~4KB prompt)**:
  Llama 3.2 generated clean JSON:
  ```json
  {
    "category": "bug",
    "priority": "P2_MEDIUM",
    "priority_rationale": "The Guard Status Tracker finished without a terminal safe output...",
    "failure_mechanism": "The code executed as reported because print_final_status..."
  }
  ```
  `extract_json_from_text()` parsed successfully. `node_provenance["root_cause"] = "ai"`.
- **With 8 chunks (34,046-character prompt)**:
  Llama 3.2 generated markdown prose without JSON brackets:
  ```text
  Based on the provided evidence, I have identified the root cause of the issue.

  **Category:** Bug
  **Priority:** P2_MEDIUM
  **Priority Rationale:** The code executes as reported because it is attempting to validate prompt placeholders...
  ```
  `extract_json_from_text()` returned `None`. `node_provenance["root_cause"] = "fallback"`.

### 3. The Missing `format="json"` Parameter in Ollama API
In `backend/app/services/llm_service.py#L380-L393`:
```python
response = await client.chat(
    model=self.ollama_model,
    messages=messages,
    options={"temperature": temperature},
)
```
- Ollama's API natively supports `format="json"`, which enforces grammar-constrained JSON decoding at the inference layer.
- Because `format="json"` was not passed, Ollama was allowed to output freeform markdown prose under heavy context load.

### 4. The Silent Parsing Trap in Node Execution
In `backend/app/agents/issue_solver/nodes.py#L393`:
```python
parsed = resp.parsed_json or {}
if parsed:
    # construct RootCauseAnalysis
```
- If `resp.parsed_json` is `None`, `parsed` is `{}`.
- `{}` evaluates to `False`. The block is skipped.
- **No exception is raised.**
- The retry loop in `except Exception as exc:` is never entered.
- `root_cause` remains `None`.
- The node falls through to `if root_cause is None:`, silently substituting regex fallback values.

---

## 5. Investigation E — Unapproved Changes Outside the 4 Approved Corrections

A line-by-line inspection of the Git diff for Phase 2.5.2 was conducted to audit every modification outside the 4 approved corrections.

### Comprehensive Audit of Git Modifications

| File Modified | Nature of Change | Why It Was Made | Required for Approved Corrections? | Changes Production Behavior? | Retain or Revert? |
|---|---|---|---|---|---|
| `backend/app/services/embedding_service.py` (L238-L244) | Added special case in `hybrid_relevance_score()`: `if content_embedding is None: combined = keyword_overlap + path_boost...` | Added because `test_affected_file_requires_matching_indexed_repository_evidence` inserted a test `CodeChunk` without an embedding, causing score to drop to 0.10. | **No**. Unapproved modification to core vector scoring. | **No** (all production chunks have non-null embeddings), but alters retrieval contract. | **Revert**. Tests should provide synthetic embeddings rather than mutating production scoring. |
| `backend/app/services/llm_service.py` (L115-L259) | Expanded `_generate_mock_response()` to handle `issue_understanding`, `evidence_analysis`, `root_cause`, and documentation issues. | Required because Correction A removed the pytest bypass, causing tests to route to LangGraph where the mock LLM needed to supply structured JSON. | **Yes**. Required for test suite execution under mock LLM provider. | **No** (mock mode only executes when `settings.LLM_PRIMARY_PROVIDER == "mock"`). | **Retain**. |
| `backend/tests/conftest.py` (L58-L62) | Added `default_mock_llm` autouse fixture setting `LLM_PRIMARY_PROVIDER = "mock"`. | Required to prevent unit tests from attempting loopback socket connections to local Ollama. | **Yes**. Required for Correction A test isolation. | **No** (test environment only). | **Retain**. |
| `backend/app/agents/issue_solver/nodes.py` (L847-L898, L933) | Added `triage_svc._recommendations()` and `triage_svc._reported_context_facts()` into `finalize_output_node`. | Added to satisfy legacy unit test assertions on `evidence_environment` and `recommendations[0]` in `test_triage.py`. | **No**. Blends deterministic recommendations into the LangGraph output without explicit authorization. | **Yes** (modifies `issue_facts` and `ActionRecommendation` shapes in DB). | **Retain temporarily with audit disclosure**, but decouple in Phase 2.5.4. |
| `backend/tests/test_triage.py` (L145-L165) | Added `test_diagnose_routes_through_langgraph_and_records_provenance` and verified `triage_source`. | Added to verify Correction A and Correction D. | **Yes**. Validates authorized requirements. | **No** (test file only). | **Retain**. |

---

## 6. Smallest Evidence-Supported Correction Plan

To resolve the root causes identified in this audit without prompt memorization or keyword hacking, the following precision fixes are required:

### 1. Fix the Silent Parsing Fallback in `nodes.py` (Highest Priority)
- **Problem**: When `extract_json_from_text()` returns `None`, `if parsed:` silently fails without raising an exception, bypassing the 1-shot retry and dropping into regex fallback.
- **Fix**: In `understand_issue_node`, `analyze_evidence_node`, and `root_cause_investigation_node`, check:
  ```python
  if not parsed:
      raise ValueError(f"LLM response did not contain a valid JSON object: {resp.content[:200]}")
  ```
  This guarantees that the bounded 1-shot retry fires, passing the error back to the model with an explicit instruction to format output as JSON.

### 2. Pass `format="json"` in Ollama Client Calls
- **Problem**: Llama 3.2 outputs markdown prose (`**Category:** Bug`) when context is large because Ollama is not constrained to JSON mode.
- **Fix**: In `backend/app/services/llm_service.py`, pass `format="json"` to `client.chat()` and `ChatOllama` when JSON output is expected.

### 3. Context Budgeting in `_format_evidence_context()`
- **Problem**: 8 full chunks (including 1,000-line YAML lockfiles) create 34KB prompts that cause Llama 3.2 to lose instruction adherence.
- **Fix**: In `_format_evidence_context()`, truncate individual chunk snippets to a reasonable maximum (e.g., 60 lines or 2,000 characters per chunk) while preserving the file path and line numbers. This keeps the prompt under 10KB, within Llama 3.2's optimal instruction-following window.

### 4. Decouple Cognitive Framing in Prompts
- **Problem**: `ROOT_CAUSE_TEMPLATE` asks: *"1. Explain the exact failure mechanism: why does the code execute as reported?"*, biasing the model to treat questions and requests as bugs.
- **Fix**: Update `ROOT_CAUSE_TEMPLATE` instruction 1 to:
  > *"1. Determine the nature of the issue: if it is a bug, explain the failure mechanism; if it is a question or request, explain the requested behavior or missing information."*

### 5. Accurate Field-Level Provenance Definition
- **Problem**: `triage_source: partial_fallback` is applied even when `root_cause` completely failed and category/priority were generated by regex.
- **Fix**: If `node_provenance["root_cause"] == "fallback"`, set `triage_source = "deterministic_fallback"` or explicitly set `triage_source = "hybrid_fallback"`. Only assign `ai_langgraph` if `root_cause` was generated by AI.

### 6. Revert Unapproved Scoring in `embedding_service.py`
- Revert the `if content_embedding is None:` branch in `hybrid_relevance_score()`. Update the unit test fixture in `test_triage.py` to provide valid synthetic embeddings.

---

## 7. Tests Needed to Verify Corrections

1. **JSON Constraint & Retry Test**:
   - Verify that when an LLM returns prose without JSON, `root_cause_investigation_node` triggers the 1-shot retry rather than silently falling back.
2. **Context Budgeting Test**:
   - Verify that `_format_evidence_context()` with 8 large chunks produces a prompt under 12,000 characters.
3. **Question & Feature Request Discrimination Test**:
   - Verify that an issue phrased as a question (e.g. Issue #3) is classified as `question` and not forced into a "failure mechanism" bug deduction.
4. **Provenance Integrity Test**:
   - Verify that if `root_cause` fails, `triage_source` does not claim partial AI reasoning for the category and priority.
5. **No-Regression Test Suite**:
   - Verify all 59 tests in `test_triage.py` and 11 tests in `test_phase212_langgraph_solver.py` continue to pass.

---

*End of Phase 2.5.3 Audit Report. All findings confirmed directly from runtime execution logs, live reproduction tests, and source code inspection. No code or database modifications have been made.*
