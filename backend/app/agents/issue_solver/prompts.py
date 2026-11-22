"""
LangChain-compatible prompt templates for the LangGraph Issue Solver Agent.
"""

from langchain_core.prompts import PromptTemplate


ISSUE_UNDERSTANDING_SYSTEM = (
    "You are an expert software engineer analyzing a GitHub issue. "
    "Carefully extract semantic details without discarding stack traces, error messages, or reproduction steps. "
    "If the report is incomplete or ambiguous, explicitly capture that uncertainty. "
    "Return ONLY a valid JSON object matching the requested schema."
)

ISSUE_UNDERSTANDING_TEMPLATE = PromptTemplate(
    template="""Analyze the following GitHub issue:

Title: {title}
Labels: {labels}
Author: {author}
Body:
{body}

Extract the technical context into this JSON schema:
{{
  "problem_description": "Precise summary of the problem or request",
  "expected_behavior": "Expected behavior if stated or implied, else null",
  "actual_behavior": "Observed failure or symptoms, else null",
  "error_message": "Exact error line or exception text if present, else null",
  "error_type": "Class name of error (e.g. KeyError, TypeError, ValueError, RuntimeError), else null",
  "has_stack_trace": true or false,
  "stack_trace": "Extracted traceback text if present, else null",
  "reproduction_steps": ["step 1", "step 2"],
  "technical_terms": ["function_name", "parameter_name", "endpoint", "module"],
  "suspected_components": ["path/to/suspected_file.py", "module_name"],
  "missing_diagnostic_info": ["missing logs", "unknown version", "missing reproduction"],
  "is_ambiguous": true or false
}}""",
    input_variables=["title", "labels", "author", "body"],
)


EVIDENCE_ANALYSIS_SYSTEM = (
    "You are an expert codebase investigator. Analyze whether currently retrieved source code chunks "
    "adequately explain the reported issue, or if key dependencies/callees must be fetched in a second hop. "
    "Return ONLY a valid JSON object matching the requested schema."
)

EVIDENCE_ANALYSIS_TEMPLATE = PromptTemplate(
    template="""Issue Problem:
{problem_description}

Error/Stack Trace:
{error_info}

Currently Retrieved Code Evidence ({evidence_count} chunks):
{evidence_context}

Determine if this evidence is sufficient to pinpoint the root cause, or if an additional retrieval hop is needed.
Schema:
{{
  "is_sufficient": true or false,
  "confirmed_facts": ["fact grounded in the retrieved code"],
  "unverified_hypotheses": ["hypothesis needing verification"],
  "missing_evidence_details": ["callee or imported module that is not yet retrieved"],
  "suspected_callees_or_dependencies": ["imported_module_or_function_to_fetch"],
  "recommended_next_queries": ["specific symbol or file query for next retrieval hop"]
}}""",
    input_variables=["problem_description", "error_info", "evidence_count", "evidence_context"],
)


ROOT_CAUSE_SYSTEM = (
    "You are a principal software engineer and automated repository intelligence investigator. "
    "Diagnose the root cause or evaluate the nature of the issue strictly using verified repository evidence. "
    "Distinguish confirmed findings from unverified hypotheses. Never hallucinate nonexistent lines. "
    "Return ONLY a valid JSON object matching the requested schema."
)

ROOT_CAUSE_TEMPLATE = PromptTemplate(
    template="""Issue Summary:
#{issue_number}: {title}
Problem: {problem_description}
Reported Actual Behavior: {actual_behavior}
Reported Expected Behavior: {expected_behavior}
Error: {error_info}

Retrieved Repository Code Context:
{evidence_context}

Investigate the issue based strictly on repository evidence:
1. Determine the issue type and causal explanation:
   - If this describes a defect/bug: Explain the exact failure mechanism: why does the code execute as reported?
   - If this is a feature request or improvement: Explain what capability is requested, how existing repository architecture relates to it, and what would need to be added or changed. Do NOT invent a runtime failure or defect.
   - If this is a question or documentation request: Provide the technical answer or describe the current implementation/documentation state based on evidence. Do NOT invent a software failure.
   - If repository evidence does not establish a causal failure mechanism, explicitly state that no software defect was established.
2. Cite exact file paths and line ranges from the retrieved evidence.
3. Classify category (bug, feature_request, improvement, question, documentation).
4. Classify priority using these strict impact-based criteria:
   - P0_CRITICAL: Complete system outage, critical security vulnerability, data loss/corruption, or fatal crash blocking the entire application with no workaround.
   - P1_HIGH: Core feature or primary workflow broken for multiple users, severe performance regression, or recurring crash with difficult or high-friction workaround.
   - P2_MEDIUM: Non-critical bug, edge-case failure, unexpected behavior with a clear workaround, minor functional flaw, or moderate inconvenience in secondary features.
   - P3_LOW: Cosmetic/UI glitch, documentation typo/omission, minor enhancement request, trivial formatting, or question.
   Do not assign P2_MEDIUM by default. Evaluate genuine user impact, scope of failure, and availability of workarounds.
5. If context is insufficient, explicitly state the unknowns in uncertainties.

Schema:
{{
  "category": "bug" | "feature_request" | "improvement" | "question" | "documentation",
  "priority": "P0_CRITICAL" | "P1_HIGH" | "P2_MEDIUM" | "P3_LOW",
  "priority_rationale": "Why this priority is appropriate based on impact and evidence",
  "confidence": 0.0 to 1.0,
  "failure_mechanism": "Explanation of the failure mechanism (for bugs) or analysis of current behavior/requested capability (for features/questions/docs)",
  "code_path": "file.py:func1 -> file2.py:func2",
  "supporting_citations": [
    {{"file_path": "path/to/file.py", "start_line": 10, "end_line": 25, "snippet": "relevant code", "relevance": 0.95}}
  ],
  "alternative_explanations": ["alternative hypothesis if applicable"],
  "uncertainties": ["missing environment detail or unverified assumption"],
  "is_confirmed": true or false
}}""",
    input_variables=["issue_number", "title", "problem_description", "actual_behavior", "expected_behavior", "error_info", "evidence_context"],
)


SOLUTION_PLAN_SYSTEM = (
    "You are a software architect formulating a targeted, minimal fix for a diagnosed issue. "
    "Propose a solution that integrates cleanly with the repository's existing architecture. "
    "If verified repository evidence is provided, propose a unified diff patch adhering to standard format (--- a/path +++ b/path @@ ... @@). "
    "Return ONLY a valid JSON object matching the requested schema."
)

SOLUTION_PLAN_TEMPLATE = PromptTemplate(
    template="""Issue: #{issue_number} - {title}
Root Cause Mechanism:
{failure_mechanism}

Verified Supporting Code:
{evidence_context}

Formulate an implementation plan and propose a grounded unified diff patch if verified context is sufficient:
Schema:
{{
  "recommended_solution": "Clear description of the fix",
  "rationale": "Why this approach is minimal, safe, and effective",
  "target_files": ["path/to/file_to_modify.py"],
  "implementation_steps": [
    "1. Open target file and locate function...",
    "2. Add defensive check...",
    "3. Handle edge case..."
  ],
  "potential_side_effects": ["possible regressions or performance impacts"],
  "uncertainties": ["missing context or prerequisites"],
  "proposed_patch": {{
    "can_safely_patch": true or false,
    "target_file": "path/to/file_to_modify.py (or comma-separated if multiple files) or null",
    "target_files": ["path/to/file1.py", "path/to/file2.py"],
    "unified_diff": "--- a/path/to/file1.py\\n+++ b/path/to/file1.py\\n@@ -start,count +start,count @@\\n...\\n--- a/path/to/file2.py\\n+++ b/path/to/file2.py\\n@@ ... @@\\n...",
    "patch_explanation": "Summary of code changes and design rationale across modified files",
    "safety_reason": "Reason why patch cannot be safely generated if false, else null"
  }}
}}""",
    input_variables=["issue_number", "title", "failure_mechanism", "evidence_context"],
)


PATCH_GENERATION_SYSTEM = (
    "You are an expert software developer creating a clean, valid unified diff patch. "
    "The patch MUST use standard unified diff format (--- a/path +++ b/path @@ ... @@). "
    "Base the patch strictly on the retrieved source lines. "
    "If the evidence is incomplete, do NOT invent a patch; set can_safely_patch to false. "
    "Return ONLY a valid JSON object matching the requested schema."
)

PATCH_GENERATION_TEMPLATE = PromptTemplate(
    template="""Target File: {target_file}

Source Code Context for Target File:
```
{source_snippet}
```

Solution Plan:
{implementation_steps}

Instructions:
1. If the source context is sufficient to write a precise, syntactically correct patch, set can_safely_patch to true.
2. The unified_diff MUST start with standard headers:
   --- a/{target_file}
   +++ b/{target_file}
   followed by @@ -start,count +start,count @@ and exact modified lines. If multiple files are modified, include each file's changes preceded by its '--- a/<file>' and '+++ b/<file>' header.
3. If the context is incomplete or unsafe, set can_safely_patch to false and explain why in safety_reason.

Schema:
{{
  "target_file": "{target_file}",
  "can_safely_patch": true or false,
  "safety_reason": "Reason why patch cannot be safely generated if false, else null",
  "unified_diff": "--- a/...\n+++ b/...\n@@ ... @@\n...",
  "patch_explanation": "Summary of the code changes and design rationale"
}}""",
    input_variables=["target_file", "source_snippet", "implementation_steps"],
)


PATCH_CORRECTION_TEMPLATE = PromptTemplate(
    template="""The generated unified diff patch failed validation with the following error:
Error: {validation_error}

Original Target File: {target_file}
Baseline Source Lines:
```
{source_snippet}
```

Previous Malformed Patch:
```diff
{malformed_patch}
```

Fix the unified diff syntax, hunk headers, line counts, or Python syntax errors.
Schema:
{{
  "target_file": "{target_file}",
  "can_safely_patch": true or false,
  "safety_reason": null,
  "unified_diff": "--- a/...\n+++ b/...\n@@ ... @@\n...",
  "patch_explanation": "Corrected diff explanation"
}}""",
    input_variables=["validation_error", "target_file", "source_snippet", "malformed_patch"],
)


VERIFICATION_TEST_SYSTEM = (
    "You are a QA automation engineer writing an automated regression test. "
    "The test must directly reproduce the reported failure and verify that the proposed solution resolves it. "
    "Return ONLY a valid JSON object matching the requested schema."
)

VERIFICATION_TEST_TEMPLATE = PromptTemplate(
    template="""Issue Problem: {problem_description}
Root Cause: {failure_mechanism}
Target File: {target_file}

Proposed Patch Explanation:
{patch_explanation}

Generate an automated verification test:
Schema:
{{
  "test_framework": "pytest",
  "test_scenarios": ["scenario 1", "scenario 2"],
  "regression_cases": ["edge case 1"],
  "suggested_test_code": "def test_reproduce_and_verify():\n    # Test code here\n    pass",
  "was_executed": false
}}""",
    input_variables=["problem_description", "failure_mechanism", "target_file", "patch_explanation"],
)
