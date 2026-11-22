from datetime import datetime, timezone
import json
import logging
import re
from typing import Any
from sqlalchemy.orm import Session

from app.agents.issue_solver.patch_validator import split_multi_file_diff, validate_unified_diff
from app.agents.issue_solver.prompts import (
    EVIDENCE_ANALYSIS_SYSTEM,
    EVIDENCE_ANALYSIS_TEMPLATE,
    ISSUE_UNDERSTANDING_SYSTEM,
    ISSUE_UNDERSTANDING_TEMPLATE,
    PATCH_CORRECTION_TEMPLATE,
    PATCH_GENERATION_SYSTEM,
    PATCH_GENERATION_TEMPLATE,
    ROOT_CAUSE_SYSTEM,
    ROOT_CAUSE_TEMPLATE,
    SOLUTION_PLAN_SYSTEM,
    SOLUTION_PLAN_TEMPLATE,
    VERIFICATION_TEST_SYSTEM,
    VERIFICATION_TEST_TEMPLATE,
)
from app.agents.issue_solver.schemas import (
    CodeCitation,
    EvidenceAnalysisResult,
    GraphInvestigationResult,
    IssueUnderstanding,
    PatchProposal,
    PatchValidationResult,
    RootCauseAnalysis,
    SolutionPlan,
    VerificationTestPlan,
)
from app.agents.issue_solver.state import IssueSolverState
from app.models.action_recommendation import ActionRecommendation
from app.models.code_chunk import CodeChunk
from app.models.issue import Issue
from app.models.issue_analysis import IssueAnalysis
from app.services.llm_service import LLMService, extract_json_from_text
from app.services.rag_service import RAGService, deduplicate_evidence_chunks
from app.services.triage_service import TriageService

logger = logging.getLogger(__name__)


def _format_evidence_context(
    evidence_chunks: list[dict[str, Any]],
    max_chars_per_chunk: int = 2000,
    max_lines_per_chunk: int = 60,
    max_total_chars: int = 12000,
) -> str:
    """
    Formats evidence chunks into clean numbered citation blocks with bounded context budgeting.
    Preserves file paths, exact line ranges, and relevant diagnostic code while preventing
    oversized prompts that dilute LLM attention and trigger structured-output failures.
    Reports when evidence was truncated.
    """
    if not evidence_chunks:
        return "No relevant repository source code or documentation evidence found."

    blocks = []
    total_chars = 0

    for i, c in enumerate(evidence_chunks, 1):
        file_path = c.get("file_path", "unknown")
        start_line = c.get("start_line", 0)
        end_line = c.get("end_line", 0)
        raw_content = (c.get("content") or "").strip()

        # Check line-level and char-level bounds
        lines = raw_content.splitlines()
        is_truncated = False
        trunc_reason = []

        if len(lines) > max_lines_per_chunk:
            lines = lines[:max_lines_per_chunk]
            is_truncated = True
            trunc_reason.append(f"capped at {max_lines_per_chunk} lines")

        truncated_content = "\n".join(lines)
        if len(truncated_content) > max_chars_per_chunk:
            truncated_content = truncated_content[:max_chars_per_chunk].rstrip()
            is_truncated = True
            trunc_reason.append(f"capped at {max_chars_per_chunk} characters")

        if is_truncated:
            trunc_notice = f"\n... [Truncated: {', '.join(trunc_reason)}; original range L{start_line}-L{end_line}]"
            truncated_content += trunc_notice
            logger.debug(f"Evidence chunk [{i}] {file_path} (L{start_line}-L{end_line}) truncated: {trunc_reason}")

        block_str = f"[{i}] {file_path} (L{start_line}-L{end_line}):\n```\n{truncated_content}\n```"

        # Check total budget
        if total_chars + len(block_str) > max_total_chars and blocks:
            # Over budget: retain file path, line numbers, and truncation notice
            summary_notice = (
                f"[{i}] {file_path} (L{start_line}-L{end_line}):\n"
                f"... [Content omitted from prompt to preserve context budget; file path and line numbers preserved]"
            )
            blocks.append(summary_notice)
            logger.debug(f"Evidence chunk [{i}] {file_path} summarized due to global budget ({max_total_chars} chars)")
        else:
            blocks.append(block_str)
            total_chars += len(block_str)

    return "\n\n".join(blocks)


# ==============================================================================
# Node 1: Issue Understanding Node
# ==============================================================================

async def understand_issue_node(state: IssueSolverState, llm_service: LLMService) -> dict[str, Any]:
    """
    Extracts semantic structure from the issue description without 600-character truncation.
    Preserves stack traces, error messages, and reproduction steps.
    """
    title = state.get("title", "")
    body = state.get("body", "") or ""
    labels = state.get("labels", [])
    author = state.get("author", "unknown")

    prompt = ISSUE_UNDERSTANDING_TEMPLATE.format(
        title=title,
        labels=json.dumps(labels),
        author=author,
        body=body if body.strip() else "No description provided.",
    )

    node_provenance = dict(state.get("node_provenance") or {})
    understanding = None

    try:
        resp = await llm_service.generate(
            prompt=prompt,
            system_prompt=ISSUE_UNDERSTANDING_SYSTEM,
            temperature=0.0,
            response_format="json",
        )
        parsed = resp.parsed_json
        if not parsed or not isinstance(parsed, dict) or not parsed.get("problem_description"):
            raise ValueError(f"Issue understanding LLM returned invalid or empty JSON: {resp.content[:150]}")

        understanding = IssueUnderstanding(
            problem_description=parsed.get("problem_description", title),
            expected_behavior=parsed.get("expected_behavior"),
            actual_behavior=parsed.get("actual_behavior"),
            error_message=parsed.get("error_message"),
            error_type=parsed.get("error_type"),
            has_stack_trace=bool(parsed.get("has_stack_trace")),
            stack_trace=parsed.get("stack_trace"),
            reproduction_steps=parsed.get("reproduction_steps", []),
            technical_terms=parsed.get("technical_terms", []),
            suspected_components=parsed.get("suspected_components", []),
            missing_diagnostic_info=parsed.get("missing_diagnostic_info", []),
            is_ambiguous=bool(parsed.get("is_ambiguous")),
        )
        node_provenance["understand_issue"] = "ai"
    except Exception as exc:
        logger.warning(f"LLM issue understanding failed ({exc}); attempting bounded 1-shot retry.")
        try:
            retry_prompt = (
                f"{prompt}\n\nYour previous response caused an error: {exc}. "
                "Ensure all list fields are arrays of strings and return ONLY a valid JSON object matching the schema."
            )
            resp = await llm_service.generate(
                prompt=retry_prompt,
                system_prompt=ISSUE_UNDERSTANDING_SYSTEM,
                temperature=0.0,
                response_format="json",
            )
            parsed = resp.parsed_json
            if not parsed or not isinstance(parsed, dict) or not parsed.get("problem_description"):
                raise ValueError(f"Issue understanding retry returned invalid or empty JSON: {resp.content[:150]}")

            understanding = IssueUnderstanding(
                problem_description=parsed.get("problem_description", title),
                expected_behavior=parsed.get("expected_behavior"),
                actual_behavior=parsed.get("actual_behavior"),
                error_message=parsed.get("error_message"),
                error_type=parsed.get("error_type"),
                has_stack_trace=bool(parsed.get("has_stack_trace")),
                stack_trace=parsed.get("stack_trace"),
                reproduction_steps=parsed.get("reproduction_steps", []),
                technical_terms=parsed.get("technical_terms", []),
                suspected_components=parsed.get("suspected_components", []),
                missing_diagnostic_info=parsed.get("missing_diagnostic_info", []),
                is_ambiguous=bool(parsed.get("is_ambiguous")),
            )
            node_provenance["understand_issue"] = "ai"
        except Exception as retry_exc:
            logger.warning(f"1-shot retry failed ({retry_exc}); falling back to deterministic signal extractor.")
            understanding = None

    if understanding is None:
        node_provenance["understand_issue"] = "fallback"
        triage_svc = TriageService()
        signals = triage_svc.extract_evidence_signals(title, body)
        has_st, extracted_tb = triage_svc.extract_stack_trace(f"{title}\n\n{body}")
        error_type = triage_svc.extract_error_type(f"{title}\n\n{body}")
        repro = triage_svc.has_reproduction_steps(body)
        comps = triage_svc.extract_mentioned_paths(f"{title}\n\n{body}")

        understanding = IssueUnderstanding(
            problem_description=title,
            expected_behavior="; ".join(signals.get("expected_behavior", {}).get("excerpts", [])) or None,
            actual_behavior="; ".join(signals.get("observed_results", {}).get("excerpts", [])) or None,
            error_message=error_type,
            error_type=error_type,
            has_stack_trace=has_st,
            stack_trace=extracted_tb,
            reproduction_steps=["Reported reproduction steps detected"] if repro else [],
            technical_terms=[t for t in title.split() if len(t) >= 4],
            suspected_components=comps,
            missing_diagnostic_info=[],
            is_ambiguous=not (has_st or error_type or repro or body.strip()),
        )

    return {
        "understanding": understanding.model_dump(),
        "node_provenance": node_provenance,
    }


# ==============================================================================
# Node 2: Initial Code Retrieval Node
# ==============================================================================

async def initial_code_retrieval_node(
    state: IssueSolverState,
    db: Session,
    rag_service: RAGService,
) -> dict[str, Any]:
    """
    Executes hybrid retrieval using extracted technical terms, error symbols,
    and suspected components without arbitrary 600-character truncation.
    """
    repo_id = state.get("repository_id")
    understanding = state.get("understanding", {})

    terms = understanding.get("technical_terms", [])
    components = understanding.get("suspected_components", [])
    error_type = understanding.get("error_type")
    prob_summary = understanding.get("problem_description", state.get("title", ""))

    query_parts = [prob_summary]
    if error_type:
        query_parts.append(error_type)
    if components:
        query_parts.extend(components[:2])
    if terms:
        query_parts.extend(terms[:4])

    primary_query = " ".join(query_parts)

    evidence_chunks = await rag_service.retrieve_evidence(
        db=db,
        query=primary_query,
        repository_id=repo_id,
        top_k=5,
        threshold=0.15,
    )

    return {
        "evidence": evidence_chunks,
        "retrieval_history": [primary_query],
        "retrieval_hop_count": 1,
    }


# ==============================================================================
# Node 3: Evidence Analysis Node
# ==============================================================================

async def analyze_evidence_node(state: IssueSolverState, llm_service: LLMService) -> dict[str, Any]:
    """
    Analyzes whether retrieved code covers the failure path or whether
    related callees/dependencies should be retrieved in a bounded second hop.
    """
    understanding = state.get("understanding", {})
    evidence = state.get("evidence", [])
    hop_count = state.get("retrieval_hop_count", 1)
    node_provenance = dict(state.get("node_provenance") or {})

    # 1. Deterministic fast-path: Empty evidence
    if not evidence:
        node_provenance["analyze_evidence"] = "ai"
        return {
            "evidence_analysis": EvidenceAnalysisResult(
                is_sufficient=False,
                confirmed_facts=["Initial retrieval returned no matching repository code chunks."],
                unverified_hypotheses=[],
                missing_evidence_details=["Repository code chunks are missing for the reported failure path."],
                suspected_callees_or_dependencies=[c for c in understanding.get("suspected_components", []) if c][:2],
                recommended_next_queries=[t for t in understanding.get("technical_terms", []) if len(t) >= 3][:2],
            ).model_dump(),
            "node_provenance": node_provenance,
        }

    # 2. Deterministic fast-path: Multi-hop retrieval already completed (bounded to 2 hops)
    if hop_count >= 2 and evidence:
        node_provenance["analyze_evidence"] = "ai"
        return {
            "evidence_analysis": EvidenceAnalysisResult(
                is_sufficient=True,
                confirmed_facts=[f"Multi-hop retrieval completed ({len(evidence)} evidence chunks gathered). Proceeding to root cause investigation."],
                unverified_hypotheses=[],
                missing_evidence_details=[],
                suspected_callees_or_dependencies=[],
                recommended_next_queries=[],
            ).model_dump(),
            "node_provenance": node_provenance,
        }

    # 3. If already at max hops or evidence is already comprehensive, mark sufficient
    if hop_count >= 3:
        node_provenance["analyze_evidence"] = node_provenance.get("analyze_evidence", "ai")
        return {
            "evidence_analysis": EvidenceAnalysisResult(
                is_sufficient=bool(evidence),
                confirmed_facts=["Max multi-hop retrieval bound reached (3 hops)."],
                suspected_callees_or_dependencies=[],
                recommended_next_queries=[],
            ).model_dump(),
            "node_provenance": node_provenance,
        }

    evidence_ctx = _format_evidence_context(evidence)
    error_info = f"{understanding.get('error_type') or 'None'}: {understanding.get('error_message') or 'None'}"

    prompt = EVIDENCE_ANALYSIS_TEMPLATE.format(
        problem_description=understanding.get("problem_description", state.get("title", "")),
        error_info=error_info,
        evidence_count=len(evidence),
        evidence_context=evidence_ctx,
    )

    result = None
    try:
        resp = await llm_service.generate(
            prompt=prompt,
            system_prompt=EVIDENCE_ANALYSIS_SYSTEM,
            temperature=0.0,
            response_format="json",
        )
        parsed = resp.parsed_json
        if not parsed or not isinstance(parsed, dict):
            raise ValueError(f"Evidence analysis LLM returned invalid or empty JSON: {resp.content[:150]}")
        result = EvidenceAnalysisResult(
            is_sufficient=bool(parsed.get("is_sufficient", False)),
            confirmed_facts=parsed.get("confirmed_facts", []),
            unverified_hypotheses=parsed.get("unverified_hypotheses", []),
            missing_evidence_details=parsed.get("missing_evidence_details", []),
            suspected_callees_or_dependencies=parsed.get("suspected_callees_or_dependencies", []),
            recommended_next_queries=parsed.get("recommended_next_queries", []),
        )
        node_provenance["analyze_evidence"] = "ai"
    except Exception as exc:
        logger.warning(f"Evidence analysis LLM call failed ({exc}); attempting bounded 1-shot retry.")
        try:
            retry_prompt = (
                f"{prompt}\n\nYour previous response caused an error: {exc}. "
                "Ensure all list fields are arrays of strings and return ONLY valid JSON."
            )
            resp = await llm_service.generate(
                prompt=retry_prompt,
                system_prompt=EVIDENCE_ANALYSIS_SYSTEM,
                temperature=0.0,
                response_format="json",
            )
            parsed = resp.parsed_json
            if not parsed or not isinstance(parsed, dict):
                raise ValueError(f"Evidence analysis retry returned invalid or empty JSON: {resp.content[:150]}")
            result = EvidenceAnalysisResult(
                is_sufficient=bool(parsed.get("is_sufficient", False)),
                confirmed_facts=parsed.get("confirmed_facts", []),
                unverified_hypotheses=parsed.get("unverified_hypotheses", []),
                missing_evidence_details=parsed.get("missing_evidence_details", []),
                suspected_callees_or_dependencies=parsed.get("suspected_callees_or_dependencies", []),
                recommended_next_queries=parsed.get("recommended_next_queries", []),
            )
            node_provenance["analyze_evidence"] = "ai"
        except Exception as retry_exc:
            logger.warning(f"Evidence analysis 1-shot retry failed ({retry_exc}); using fallback.")
            result = None

    if result is None:
        node_provenance["analyze_evidence"] = "fallback"
        # Bounded fallback: do NOT prematurely claim evidence is sufficient
        result = EvidenceAnalysisResult(
            is_sufficient=False,
            confirmed_facts=["Fallback: analyzed evidence using direct chunks."],
            recommended_next_queries=[t for t in understanding.get("technical_terms", []) if len(t) >= 3][:2],
        )

    return {
        "evidence_analysis": result.model_dump(),
        "node_provenance": node_provenance,
    }


# ==============================================================================
# Node 4: Multi-Hop Retrieval Node
# ==============================================================================

async def multi_hop_retrieval_node(
    state: IssueSolverState,
    db: Session,
    rag_service: RAGService,
) -> dict[str, Any]:
    """
    Executes a bounded second or third retrieval hop for discovered callees/dependencies.
    Filters out already-executed queries and deduplicates newly retrieved chunks.
    """
    repo_id = state.get("repository_id")
    analysis = state.get("evidence_analysis", {})
    history = list(state.get("retrieval_history", []))
    current_evidence = list(state.get("evidence", []))
    hop_count = state.get("retrieval_hop_count", 1)

    next_queries = [
        q for q in (analysis.get("recommended_next_queries", []) + analysis.get("suspected_callees_or_dependencies", []))
        if q and q not in history
    ]

    newly_retrieved: list[dict[str, Any]] = []
    for query in next_queries[:2]:  # Limit to 2 additional queries per hop
        history.append(query)
        chunks = await rag_service.retrieve_evidence(
            db=db,
            query=query,
            repository_id=repo_id,
            top_k=3,
            threshold=0.15,
        )
        newly_retrieved.extend(chunks)

    # Merge and conservatively deduplicate evidence
    combined = current_evidence + newly_retrieved
    merged_evidence = deduplicate_evidence_chunks(combined, limit=8)

    return {
        "evidence": merged_evidence,
        "retrieval_history": history,
        "retrieval_hop_count": hop_count + 1,
    }


# ==============================================================================
# Node 5: Root-Cause Investigation Node
# ==============================================================================

async def root_cause_investigation_node(
    state: IssueSolverState,
    llm_service: LLMService,
) -> dict[str, Any]:
    """
    Performs genuine LLM-based root-cause reasoning grounded in retrieved code.
    Connects the failure mechanism to concrete source evidence.
    """
    understanding = state.get("understanding", {})
    evidence = state.get("evidence", [])
    evidence_ctx = _format_evidence_context(evidence)
    node_provenance = dict(state.get("node_provenance") or {})

    error_info = (
        f"{understanding.get('error_type') or 'None'}: {understanding.get('error_message') or 'None'}"
    )

    prompt = ROOT_CAUSE_TEMPLATE.format(
        issue_number=state.get("issue_number", 0),
        title=state.get("title", ""),
        problem_description=understanding.get("problem_description", state.get("title", "")),
        actual_behavior=understanding.get("actual_behavior") or "Not explicitly stated",
        expected_behavior=understanding.get("expected_behavior") or "Not explicitly stated",
        error_info=error_info,
        evidence_context=evidence_ctx,
    )

    root_cause = None
    try:
        resp = await llm_service.generate(
            prompt=prompt,
            system_prompt=ROOT_CAUSE_SYSTEM,
            temperature=0.1,
            response_format="json",
        )
        parsed = resp.parsed_json
        if not parsed or not isinstance(parsed, dict) or not (parsed.get("category") and parsed.get("priority")):
            raise ValueError(f"Root cause LLM returned invalid or empty JSON: {resp.content[:150]}")

        citations = [
            CodeCitation(**c) for c in parsed.get("supporting_citations", []) if isinstance(c, dict)
        ]
        mechanism = (
            parsed.get("failure_mechanism")
            or parsed.get("root_cause")
            or parsed.get("root_cause_hypothesis")
            or parsed.get("explanation")
            or "Failure mechanism could not be determined."
        )
        root_cause = RootCauseAnalysis(
            category=parsed.get("category", "bug"),
            priority=parsed.get("priority", "P2_MEDIUM"),
            priority_rationale=parsed.get("priority_rationale", "Provisional based on reported impact"),
            confidence=float(parsed.get("confidence", 0.85)),
            failure_mechanism=mechanism,
            code_path=parsed.get("code_path"),
            supporting_citations=citations,
            alternative_explanations=parsed.get("alternative_explanations", []),
            uncertainties=parsed.get("uncertainties", []),
            is_confirmed=bool(parsed.get("is_confirmed", False)),
        )
        node_provenance["root_cause"] = "ai"
        logger.info(f"Root cause analyzed: {mechanism[:120]}")
    except Exception as exc:
        logger.warning(f"Root cause investigation LLM call failed ({exc}); attempting bounded 1-shot retry.")
        try:
            retry_prompt = (
                f"{prompt}\n\nYour previous response caused an error: {exc}. "
                "Ensure valid JSON schema with exact priority (P0_CRITICAL, P1_HIGH, P2_MEDIUM, P3_LOW) and valid category."
            )
            resp = await llm_service.generate(
                prompt=retry_prompt,
                system_prompt=ROOT_CAUSE_SYSTEM,
                temperature=0.1,
                response_format="json",
            )
            parsed = resp.parsed_json
            if not parsed or not isinstance(parsed, dict) or not (parsed.get("category") and parsed.get("priority")):
                raise ValueError(f"Root cause retry returned invalid or empty JSON: {resp.content[:150]}")

            citations = [
                CodeCitation(**c) for c in parsed.get("supporting_citations", []) if isinstance(c, dict)
            ]
            mechanism = (
                parsed.get("failure_mechanism")
                or parsed.get("root_cause")
                or parsed.get("root_cause_hypothesis")
                or parsed.get("explanation")
                or "Failure mechanism could not be determined."
            )
            root_cause = RootCauseAnalysis(
                category=parsed.get("category", "bug"),
                priority=parsed.get("priority", "P2_MEDIUM"),
                priority_rationale=parsed.get("priority_rationale", "Provisional based on reported impact"),
                confidence=float(parsed.get("confidence", 0.85)),
                failure_mechanism=mechanism,
                code_path=parsed.get("code_path"),
                supporting_citations=citations,
                alternative_explanations=parsed.get("alternative_explanations", []),
                uncertainties=parsed.get("uncertainties", []),
                is_confirmed=bool(parsed.get("is_confirmed", False)),
            )
            node_provenance["root_cause"] = "ai"
        except Exception as retry_exc:
            logger.warning(f"Root cause 1-shot retry failed ({retry_exc}); using fallback analysis.")
            root_cause = None

    if root_cause is None:
        node_provenance["root_cause"] = "fallback"
        triage_svc = TriageService()
        error_type = understanding.get("error_type")
        signals = triage_svc.extract_evidence_signals(state.get("title", ""), state.get("body", ""))
        category, cat_score = triage_svc.classify_category(
            state.get("title", ""), state.get("body", ""), state.get("labels", []), bool(error_type), signals
        )
        priority, pri_score = triage_svc.estimate_priority(
            category, f"{state.get('title')}\n{state.get('body')}", bool(error_type), False, state.get("labels", []), signals
        )
        mechanism = triage_svc._root_cause_hypothesis(category, error_type, f"{state.get('title')}\n{state.get('body')}", evidence)

        root_cause = RootCauseAnalysis(
            category=category,
            priority=priority,
            priority_rationale=triage_svc.priority_rationale(priority, state.get("labels", []), state.get("title", ""), category),
            confidence=round((cat_score + pri_score) / 2, 2),
            failure_mechanism=mechanism,
            code_path=None,
            supporting_citations=[],
            alternative_explanations=[],
            uncertainties=["Analysis generated using deterministic signal fallback."],
            is_confirmed=False,
        )

    return {
        "root_cause": root_cause.model_dump(),
        "node_provenance": node_provenance,
    }


# ==============================================================================
# Node 6: Evidence Validation Node & Helpers
# ==============================================================================

def normalize_file_path(path: str | None) -> str:
    """Normalizes relative or absolute file paths for consistent comparison."""
    if not path:
        return ""
    clean = str(path).strip().replace("\\", "/")
    while clean.startswith("./"):
        clean = clean[2:]
    return clean.lstrip("/")


def normalize_snippet_text(text: str) -> str:
    """Normalizes snippet lines by trimming per-line whitespace and stripping blank lines."""
    lines = [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(l for l in lines if l)


def snippet_tokens(text: str) -> list[str]:
    """Tokenizes code text while standardizing single/double quotes."""
    text = text.replace("'", '"')
    return re.findall(r"\w+|[^\w\s]", text)


def is_token_subsequence(sub: list[str], full: list[str]) -> bool:
    """Checks whether token list sub appears contiguously in token list full."""
    n, m = len(sub), len(full)
    if n == 0:
        return True
    if n > m:
        return False
    for i in range(m - n + 1):
        if full[i : i + n] == sub:
            return True
    return False


def verify_citation_snippet(snippet: str | None, chunk_content: str | None) -> bool:
    """
    Verifies that a citation snippet genuinely derives from chunk content.
    Multi-tier strategy:
    1. Exact verbatim match.
    2. Line-trimmed normalized match.
    3. Contiguous whitespace-collapsed match.
    4. Token-level contiguous subsequence match.
    Rejects fabricated or unrelated code.
    """
    if not snippet or not snippet.strip():
        return True
    clean_snip = snippet.strip()
    clean_chunk = (chunk_content or "").strip()
    if not clean_chunk:
        return False

    # 1. Exact verbatim substring
    if clean_snip in clean_chunk:
        return True

    # 2. Line-trimmed normalized substring
    norm_snip = normalize_snippet_text(clean_snip)
    norm_chunk = normalize_snippet_text(clean_chunk)
    if norm_snip and norm_snip in norm_chunk:
        return True

    # 3. Contiguous whitespace-collapsed substring
    collapsed_snip = " ".join(clean_snip.split())
    collapsed_chunk = " ".join(clean_chunk.split())
    if collapsed_snip and collapsed_snip in collapsed_chunk:
        return True

    # 4. Token-level contiguous subsequence match
    sub_toks = snippet_tokens(clean_snip)
    full_toks = snippet_tokens(clean_chunk)
    if is_token_subsequence(sub_toks, full_toks):
        return True

    return False


def validate_single_citation(
    cit: dict[str, Any],
    evidence: list[dict[str, Any]],
    target_repo_id: int | None = None,
) -> tuple[bool, str | None, dict[str, Any]]:
    """
    Validates a single CodeCitation against retrieved repository evidence.
    Returns: (is_valid: bool, rejection_reason: str | None, citation_record: dict)
    """
    cit_copy = dict(cit)
    raw_path = cit.get("file_path")
    if not raw_path or not str(raw_path).strip():
        cit_copy["is_verified"] = False
        cit_copy["rejection_reason"] = "missing_file_path"
        return False, "missing_file_path", cit_copy

    norm_path = normalize_file_path(str(raw_path))
    cit_copy["file_path"] = norm_path

    # Check empty evidence
    if not evidence:
        cit_copy["is_verified"] = False
        cit_copy["rejection_reason"] = "no_evidence_available"
        return False, "no_evidence_available", cit_copy

    # 1. Repository identity scoping
    scoped_chunks = []
    other_repo_chunks = []
    for c in evidence:
        c_repo = c.get("repository_id")
        c_path = normalize_file_path(c.get("file_path"))
        if target_repo_id is not None and c_repo is not None and c_repo != target_repo_id:
            if c_path == norm_path:
                other_repo_chunks.append(c)
        else:
            scoped_chunks.append(c)

    # 2. Source file existence
    matching_chunks = [
        c for c in scoped_chunks if normalize_file_path(c.get("file_path")) == norm_path
    ]

    if not matching_chunks:
        cit_copy["is_verified"] = False
        if other_repo_chunks:
            cit_copy["rejection_reason"] = "wrong_repository"
            return False, "wrong_repository", cit_copy
        cit_copy["rejection_reason"] = "file_not_found"
        return False, "file_not_found", cit_copy

    # 3. Line number validation
    raw_start = cit.get("start_line")
    raw_end = cit.get("end_line")
    try:
        start_line = int(raw_start)  # type: ignore
        end_line = int(raw_end)  # type: ignore
    except (ValueError, TypeError):
        cit_copy["is_verified"] = False
        cit_copy["rejection_reason"] = "invalid_line_numbers"
        return False, "invalid_line_numbers", cit_copy

    if start_line <= 0 or end_line <= 0:
        cit_copy["is_verified"] = False
        cit_copy["rejection_reason"] = "invalid_line_numbers"
        return False, "invalid_line_numbers", cit_copy

    if start_line > end_line:
        cit_copy["is_verified"] = False
        cit_copy["rejection_reason"] = "reversed_line_range"
        return False, "reversed_line_range", cit_copy

    cit_copy["start_line"] = start_line
    cit_copy["end_line"] = end_line

    # 4. Line range overlap with actual retrieved chunk(s)
    overlapping_chunks = []
    for chunk in matching_chunks:
        c_start = chunk.get("start_line")
        c_end = chunk.get("end_line")
        if c_start is not None and c_end is not None:
            try:
                cs = int(c_start)
                ce = int(c_end)
                if max(start_line, cs) <= min(end_line, ce):
                    overlapping_chunks.append(chunk)
            except (ValueError, TypeError):
                continue
        else:
            overlapping_chunks.append(chunk)

    if not overlapping_chunks:
        cit_copy["is_verified"] = False
        cit_copy["rejection_reason"] = "lines_outside_retrieved_chunk"
        return False, "lines_outside_retrieved_chunk", cit_copy

    # 5. Snippet verification
    raw_snippet = cit.get("snippet")
    if raw_snippet and str(raw_snippet).strip():
        snip_str = str(raw_snippet).strip()
        matched = False
        for chunk in overlapping_chunks:
            chunk_content = chunk.get("content") or chunk.get("snippet") or ""
            if verify_citation_snippet(snip_str, chunk_content):
                matched = True
                break
        if not matched:
            cit_copy["is_verified"] = False
            cit_copy["rejection_reason"] = "snippet_mismatch"
            return False, "snippet_mismatch", cit_copy

    cit_copy["is_verified"] = True
    cit_copy["rejection_reason"] = None
    return True, None, cit_copy


async def validate_evidence_node(state: IssueSolverState) -> dict[str, Any]:
    """
    Validates that file paths, line ranges, and code snippets cited in the root cause
    actually exist in the retrieved evidence for the target repository.
    Enforces strict claim grounding and flags ungrounded assertions.
    """
    evidence = state.get("evidence", [])
    root_cause = dict(state.get("root_cause") or {})
    citations = root_cause.get("supporting_citations", [])
    repo_id = state.get("repository_id")

    confirmed_citations: list[dict[str, Any]] = []
    ungrounded_citations: list[dict[str, Any]] = []

    for cit in citations:
        if isinstance(cit, dict):
            cit_dict = cit
        elif hasattr(cit, "model_dump"):
            cit_dict = cit.model_dump()
        else:
            cit_dict = dict(cit)

        is_valid, reason, validated_cit = validate_single_citation(
            cit=cit_dict,
            evidence=evidence,
            target_repo_id=repo_id,
        )
        if is_valid:
            confirmed_citations.append(validated_cit)
        else:
            ungrounded_citations.append(validated_cit)

    # A root cause is verified only if at least one citation matches retrieved evidence
    # AND there are no ungrounded hallucinations
    has_hallucinations = bool(ungrounded_citations)
    is_sufficient = bool(confirmed_citations) and not has_hallucinations

    # Update root_cause grounding:
    # A claim without supporting evidence must not be presented as a confirmed repository fact!
    updated_root_cause = dict(root_cause)
    if not confirmed_citations or has_hallucinations:
        updated_root_cause["is_confirmed"] = False
    else:
        updated_root_cause["is_confirmed"] = bool(root_cause.get("is_confirmed", False)) and bool(confirmed_citations)

    # Filter supporting_citations so downstream nodes only see confirmed citations
    updated_root_cause["supporting_citations"] = confirmed_citations

    # Append unverified citations to uncertainties so they flow into unknowns
    uncertainties = list(updated_root_cause.get("uncertainties") or [])
    for ungrounded in ungrounded_citations:
        path = ungrounded.get("file_path", "unknown")
        reason = ungrounded.get("rejection_reason", "unverified")
        note = f"Citation in '{path}' could not be verified in repository evidence ({reason})."
        if note not in uncertainties:
            uncertainties.append(note)
    updated_root_cause["uncertainties"] = uncertainties

    evidence_validation = {
        "is_sufficient": is_sufficient,
        "has_hallucinations": has_hallucinations,
        "confirmed_citations": confirmed_citations,
        "ungrounded_citations": ungrounded_citations,
        "rejection_reasons": [c.get("rejection_reason") for c in ungrounded_citations],
    }

    return {
        "evidence_validation": evidence_validation,
        "root_cause": updated_root_cause,
    }


# ==============================================================================
# Node 7: Solution Generation Node
# ==============================================================================

async def generate_solution_node(state: IssueSolverState, llm_service: LLMService) -> dict[str, Any]:
    """
    Generates an architectural remediation plan and step-by-step guidance.
    """
    root_cause = state.get("root_cause", {})
    evidence = state.get("evidence", [])
    evidence_ctx = _format_evidence_context(evidence)
    node_provenance = dict(state.get("node_provenance") or {})

    prompt = SOLUTION_PLAN_TEMPLATE.format(
        issue_number=state.get("issue_number", 0),
        title=state.get("title", ""),
        failure_mechanism=root_cause.get("failure_mechanism", "Unspecified failure mechanism"),
        evidence_context=evidence_ctx,
    )

    try:
        resp = await llm_service.generate(
            prompt=prompt,
            system_prompt=SOLUTION_PLAN_SYSTEM,
            temperature=0.1,
            response_format="json",
        )
        parsed = resp.parsed_json
        if not parsed or not isinstance(parsed, dict) or not parsed.get("recommended_solution"):
            raise ValueError(f"Solution planning LLM returned invalid or empty JSON: {resp.content[:150]}")
        solution = SolutionPlan(
            recommended_solution=parsed.get("recommended_solution", "Implement targeted defensive checks"),
            rationale=parsed.get("rationale", "Minimally invasive remediation grounded in verified evidence"),
            target_files=parsed.get("target_files", []),
            implementation_steps=parsed.get("implementation_steps", []),
            potential_side_effects=parsed.get("potential_side_effects", []),
            uncertainties=parsed.get("uncertainties", []),
        )
        node_provenance["solution"] = "ai"

        updates: dict[str, Any] = {"solution": solution.model_dump(), "node_provenance": node_provenance}
        precomputed_patch = parsed.get("proposed_patch")
        if precomputed_patch and isinstance(precomputed_patch, dict):
            updates["precomputed_patch"] = precomputed_patch
        return updates
    except Exception as exc:
        logger.warning(f"Solution planning LLM call failed ({exc}); using fallback template.")
        first_file = evidence[0]["file_path"] if evidence else None
        solution = SolutionPlan(
            recommended_solution="Inspect failing code path and apply defensive validation",
            rationale="Grounded in repository evidence",
            target_files=[first_file] if first_file else [],
            implementation_steps=[
                f"1. Review source code in `{first_file}`" if first_file else "1. Identify the failing code path",
                "2. Reproduce the reported defect using the provided reproduction details",
                "3. Apply targeted fix and verify with regression tests",
            ],
            potential_side_effects=[],
            uncertainties=["Formulated via deterministic fallback"],
        )
        node_provenance["solution"] = "fallback"

    return {"solution": solution.model_dump(), "node_provenance": node_provenance}


# ==============================================================================
# Node 8: Patch Generation Node
# ==============================================================================

async def generate_patch_node(state: IssueSolverState, llm_service: LLMService) -> dict[str, Any]:
    """
    Generates a unified diff patch based strictly on verified source chunks.
    If evidence is missing, safely suppresses patch creation without hallucinating.
    Reuses precomputed patch from consolidated solution generation when verified.
    """
    evidence = state.get("evidence", [])
    solution = state.get("solution", {})
    node_provenance = dict(state.get("node_provenance") or {})

    target_files = solution.get("target_files", [])
    if isinstance(target_files, str):
        target_files = [f.strip() for f in target_files.split(",") if f.strip()]
    target_file = target_files[0] if target_files else (evidence[0]["file_path"] if evidence else None)

    # 1. Fast-path: Reuse verified precomputed patch from consolidated solution node
    precomputed = state.get("precomputed_patch")
    if precomputed and isinstance(precomputed, dict) and precomputed.get("can_safely_patch") is not None:
        p_target = precomputed.get("target_file") or target_file
        p_diff = precomputed.get("unified_diff")

        # Identify all files affected by the precomputed patch
        p_sections = split_multi_file_diff(p_diff) if p_diff else []
        if len(p_sections) > 1:
            p_files = [s["file_path"] for s in p_sections]
        elif precomputed.get("target_files"):
            p_files = precomputed.get("target_files")
        elif p_target:
            p_files = [f.strip() for f in p_target.split(",") if f.strip()]
        else:
            p_files = []

        all_files_grounded = bool(p_files) and all(
            any(
                c.get("file_path") and (
                    f.replace("\\", "/").lstrip("/") in c.get("file_path").replace("\\", "/").lstrip("/") or
                    c.get("file_path").replace("\\", "/").lstrip("/") in f.replace("\\", "/").lstrip("/")
                )
                for c in evidence
            )
            for f in p_files
        )

        if precomputed.get("can_safely_patch") and (not p_files or not all_files_grounded):
            logger.warning(f"Precomputed patch targeted files {p_files} not all grounded in evidence; falling back to standalone generation.")
        elif precomputed.get("can_safely_patch") and not p_diff:
            logger.warning("Precomputed patch claimed safe patching but omitted unified_diff; falling back to standalone generation.")
        else:
            patch = PatchProposal(
                target_file=", ".join(p_files) if p_files else p_target,
                target_files=p_files,
                unified_diff=p_diff if precomputed.get("can_safely_patch") else None,
                patch_explanation=precomputed.get("patch_explanation") or "Targeted code fix grounded in retrieved evidence.",
                can_safely_patch=bool(precomputed.get("can_safely_patch", False)),
                safety_reason=precomputed.get("safety_reason"),
            )
            node_provenance["patch"] = "ai"
            return {"patch": patch.model_dump(), "patch_retry_count": 0, "node_provenance": node_provenance}

    # 2. Find matching baseline source for the target files
    active_targets = target_files if target_files else ([target_file] if target_file else [])
    grounded_targets = [
        tf for tf in active_targets
        if any(
            c.get("file_path") and (
                tf.replace("\\", "/").lstrip("/") in c.get("file_path").replace("\\", "/").lstrip("/") or
                c.get("file_path").replace("\\", "/").lstrip("/") in tf.replace("\\", "/").lstrip("/")
            )
            for c in evidence
        )
    ]

    # If no chunk matches or target files are unverified, refuse to generate blind patch
    if not grounded_targets or len(grounded_targets) < len(active_targets):
        unverified = [tf for tf in active_targets if tf not in grounded_targets]
        patch = PatchProposal(
            target_file=None,
            target_files=[],
            unified_diff=None,
            patch_explanation=(
                "No verified patch was generated. A safe change requires confirming the failing code path "
                "against repository source and the issue's environment; the report does not contain verified patch context."
            ),
            can_safely_patch=False,
            safety_reason=f"Target files absent from verified repository evidence: {unverified or 'no target file'}",
        )
        node_provenance["patch"] = "ai"
        return {"patch": patch.model_dump(), "patch_retry_count": 0, "node_provenance": node_provenance}

    if len(grounded_targets) > 1:
        snippets = []
        for tf in grounded_targets:
            c = next(
                (c for c in evidence if c.get("file_path") and (
                    tf.replace("\\", "/").lstrip("/") in c.get("file_path").replace("\\", "/").lstrip("/") or
                    c.get("file_path").replace("\\", "/").lstrip("/") in tf.replace("\\", "/").lstrip("/")
                )),
                None,
            )
            if c:
                snippets.append(f"### Target File: {tf}\n```\n{c.get('content', '')[:1200]}\n```")
        source_snippet = "\n\n".join(snippets)
        prompt_target = ", ".join(grounded_targets)
    else:
        matching_chunk = next(
            (c for c in evidence if c.get("file_path") and (
                grounded_targets[0].replace("\\", "/").lstrip("/") in c.get("file_path").replace("\\", "/").lstrip("/") or
                c.get("file_path").replace("\\", "/").lstrip("/") in grounded_targets[0].replace("\\", "/").lstrip("/")
            )),
            None,
        )
        source_snippet = matching_chunk.get("content", "").strip() if matching_chunk else ""
        prompt_target = grounded_targets[0]

    impl_steps = "\n".join(solution.get("implementation_steps", []))

    prompt = PATCH_GENERATION_TEMPLATE.format(
        target_file=prompt_target,
        source_snippet=source_snippet[:2000],
        implementation_steps=impl_steps or "Implement defensive validation.",
    )

    try:
        resp = await llm_service.generate(
            prompt=prompt,
            system_prompt=PATCH_GENERATION_SYSTEM,
            temperature=0.0,
            response_format="json",
        )
        parsed = resp.parsed_json
        if not parsed or not isinstance(parsed, dict):
            raise ValueError(f"Patch generation LLM returned invalid or empty JSON: {resp.content[:150]}")
        p_diff = parsed.get("unified_diff") if parsed.get("can_safely_patch") else None
        p_sections = split_multi_file_diff(p_diff) if p_diff else []
        final_files = [s["file_path"] for s in p_sections] if len(p_sections) > 1 else grounded_targets
        patch = PatchProposal(
            target_file=", ".join(final_files) if final_files else prompt_target,
            target_files=final_files,
            unified_diff=p_diff,
            patch_explanation=parsed.get("patch_explanation", "Targeted code fix grounded in retrieved evidence."),
            can_safely_patch=bool(parsed.get("can_safely_patch", False)),
            safety_reason=parsed.get("safety_reason"),
        )
        node_provenance["patch"] = "ai"
    except Exception as exc:
        logger.warning(f"Patch generation LLM call failed ({exc}); suppressing patch.")
        patch = PatchProposal(
            target_file=prompt_target,
            target_files=grounded_targets,
            unified_diff=None,
            patch_explanation=(
                "No verified patch was generated. A safe change requires confirming the failing code path "
                "against repository source and the issue's environment."
            ),
            can_safely_patch=False,
            safety_reason=f"LLM patch generation unavailable: {exc}",
        )
        node_provenance["patch"] = "fallback"

    return {"patch": patch.model_dump(), "patch_retry_count": 0, "node_provenance": node_provenance}


# ==============================================================================
# Node 9: Patch Validation Node
# ==============================================================================

async def validate_patch_node(state: IssueSolverState) -> dict[str, Any]:
    """
    Performs non-destructive in-memory validation of patch syntax, file path,
    evidence grounding, and Python AST parsing without modifying local files or pushing changes.
    Supports single-file and multi-file patches.
    """
    patch = state.get("patch", {})
    evidence = state.get("evidence", [])

    diff_str = patch.get("unified_diff")
    target_file = patch.get("target_file")
    target_files = patch.get("target_files", [])

    if not patch.get("can_safely_patch") or not diff_str:
        return {
            "patch_validation": PatchValidationResult(
                is_valid=True,  # Absence of patch when context is missing is safe & valid
                hunk_structure_valid=False,
                file_path_valid=True,
                syntax_valid=True,
                error_message=None,
                in_memory_applied=False,
                language="text",
                target_files=target_files or ([target_file] if target_file else []),
            ).model_dump()
        }

    primary_target = target_files[0] if target_files else target_file
    matching_chunk = next((c for c in evidence if c.get("file_path") == primary_target), None) if primary_target else None
    baseline_source = matching_chunk.get("content") if matching_chunk else None

    validation_result = validate_unified_diff(
        patch_str=diff_str,
        target_file=target_file,
        baseline_source=baseline_source,
        evidence=evidence,
    )

    return {"patch_validation": validation_result.model_dump()}


# ==============================================================================
# Node 10: Patch Self-Correction Node
# ==============================================================================

async def correct_patch_node(state: IssueSolverState, llm_service: LLMService) -> dict[str, Any]:
    """
    Feeds validation errors back to the LLM for bounded self-correction (max 2 retries).
    """
    patch = state.get("patch", {})
    validation = state.get("patch_validation", {})
    evidence = state.get("evidence", [])
    retry_count = state.get("patch_retry_count", 0)

    target_file = patch.get("target_file")
    target_files = patch.get("target_files", [])
    if isinstance(target_files, str):
        target_files = [f.strip() for f in target_files.split(",") if f.strip()]
    if not target_files and target_file:
        target_files = [f.strip() for f in target_file.split(",") if f.strip()]

    if len(target_files) > 1:
        snippets = []
        for tf in target_files:
            c = next(
                (c for c in evidence if c.get("file_path") and (
                    tf.replace("\\", "/").lstrip("/") in c.get("file_path").replace("\\", "/").lstrip("/") or
                    c.get("file_path").replace("\\", "/").lstrip("/") in tf.replace("\\", "/").lstrip("/")
                )),
                None,
            )
            if c:
                snippets.append(f"### Target File: {tf}\n```\n{c.get('content', '')[:1000]}\n```")
        source_snippet = "\n\n".join(snippets)
    else:
        primary_file = target_files[0] if target_files else target_file
        matching_chunk = next(
            (c for c in evidence if c.get("file_path") and (
                primary_file.replace("\\", "/").lstrip("/") in c.get("file_path").replace("\\", "/").lstrip("/") or
                c.get("file_path").replace("\\", "/").lstrip("/") in primary_file.replace("\\", "/").lstrip("/")
            )),
            None,
        ) if primary_file else None
        source_snippet = matching_chunk.get("content", "") if matching_chunk else ""

    prompt = PATCH_CORRECTION_TEMPLATE.format(
        validation_error=validation.get("error_message", "Invalid unified diff format"),
        target_file=target_file,
        source_snippet=source_snippet[:2000],
        malformed_patch=patch.get("unified_diff", ""),
    )

    try:
        resp = await llm_service.generate(
            prompt=prompt,
            system_prompt=PATCH_GENERATION_SYSTEM,
            temperature=0.0,
        )
        parsed = resp.parsed_json or {}
        p_diff = parsed.get("unified_diff")
        p_sections = split_multi_file_diff(p_diff) if p_diff else []
        final_files = [s["file_path"] for s in p_sections] if len(p_sections) > 1 else target_files
        corrected_patch = PatchProposal(
            target_file=", ".join(final_files) if final_files else target_file,
            target_files=final_files,
            unified_diff=p_diff,
            patch_explanation=parsed.get("patch_explanation", "Self-corrected unified diff patch."),
            can_safely_patch=bool(parsed.get("can_safely_patch", True)),
            safety_reason=parsed.get("safety_reason"),
        )
    except Exception as exc:
        logger.warning(f"Patch self-correction LLM call failed ({exc}); keeping previous patch.")
        corrected_patch = PatchProposal(**patch)

    return {
        "patch": corrected_patch.model_dump(),
        "patch_retry_count": retry_count + 1,
    }


# ==============================================================================
# Node 11: Verification Test Generation Node
# ==============================================================================

async def generate_tests_node(state: IssueSolverState, llm_service: LLMService) -> dict[str, Any]:
    """
    Generates targeted automated regression tests reproducing the defect and verifying the fix.
    Explicitly flags was_executed=False unless tests were genuinely executed.
    """
    understanding = state.get("understanding", {})
    root_cause = state.get("root_cause", {})
    patch = state.get("patch", {})
    node_provenance = dict(state.get("node_provenance") or {})

    prompt = VERIFICATION_TEST_TEMPLATE.format(
        problem_description=understanding.get("problem_description", state.get("title", "")),
        failure_mechanism=root_cause.get("failure_mechanism", "Unspecified failure mechanism"),
        target_file=patch.get("target_file") or "Affected component",
        patch_explanation=patch.get("patch_explanation") or "Proposed fix",
    )

    try:
        resp = await llm_service.generate(
            prompt=prompt,
            system_prompt=VERIFICATION_TEST_SYSTEM,
            temperature=0.1,
        )
        parsed = resp.parsed_json or {}
        test_code = (
            parsed.get("suggested_test_code")
            or parsed.get("test_code")
            or parsed.get("pytest_code")
            or parsed.get("code")
        )
        test_plan = VerificationTestPlan(
            test_framework=parsed.get("test_framework", "pytest"),
            test_scenarios=parsed.get("test_scenarios", ["Verify reproducing input executes without error"]),
            regression_cases=parsed.get("regression_cases", ["Verify legacy inputs retain backwards compatibility"]),
            suggested_test_code=test_code,
            was_executed=False,  # Strictly false: suggested test code is not run automatically
        )
        node_provenance["test_plan"] = "ai"
    except Exception as exc:
        logger.warning(f"Verification test generation LLM call failed ({exc}); using fallback.")
        test_plan = VerificationTestPlan(
            test_framework="pytest",
            test_scenarios=["Reproduce reported input on candidate code path"],
            regression_cases=["Verify existing unit tests pass"],
            suggested_test_code=None,
            was_executed=False,
        )
        node_provenance["test_plan"] = "fallback"

    return {"test_plan": test_plan.model_dump(), "node_provenance": node_provenance}


# ==============================================================================
# Node 12: Final Output & Persistence Node
# ==============================================================================

async def finalize_output_node(state: IssueSolverState, db: Session) -> dict[str, Any]:
    """
    Compiles the complete investigation result, updates the database models
    (IssueAnalysis and ActionRecommendation), and guarantees backward-compatible API shapes.
    """
    issue_id = state.get("issue_id")
    root_cause = state.get("root_cause", {})
    understanding = state.get("understanding", {})
    solution = state.get("solution", {})
    patch = state.get("patch", {})
    patch_val = state.get("patch_validation", {})
    test_plan = state.get("test_plan", {})
    evidence = state.get("evidence", [])
    validation = state.get("evidence_validation", {})

    now = datetime.now(timezone.utc)
    repo_id = state.get("repository_id")

    # Affected components: extract file paths ONLY from confirmed citations or verified repository evidence,
    # strictly excluding ungrounded or fabricated file paths
    confirmed_cits = validation.get("confirmed_citations", [])
    ungrounded_paths = {
        normalize_file_path(c.get("file_path"))
        for c in validation.get("ungrounded_citations", [])
        if c.get("file_path")
    }

    if confirmed_cits:
        affected_files = list(
            dict.fromkeys(
                normalize_file_path(c.get("file_path"))
                for c in confirmed_cits
                if c.get("file_path")
            )
        )
    else:
        # If no citations were confirmed, fall back to repository evidence chunks,
        # strictly excluding paths that were rejected as nonexistent or from another repository
        unverified_file_paths = {
            normalize_file_path(c.get("file_path"))
            for c in validation.get("ungrounded_citations", [])
            if c.get("rejection_reason") in ("file_not_found", "wrong_repository", "no_evidence_available")
        }
        affected_files = list(
            dict.fromkeys(
                normalize_file_path(e.get("file_path"))
                for e in evidence
                if e.get("file_path")
                and (e.get("repository_id") is None or e.get("repository_id") == repo_id)
                and normalize_file_path(e.get("file_path")) not in unverified_file_paths
            )
        )

    # Scoped repository evidence: filter out any chunk not belonging to the repository under investigation
    scoped_evidence = [
        e for e in evidence
        if e.get("repository_id") is None or e.get("repository_id") == repo_id
    ]

    # Format patch explanation with structured implementation steps header
    steps = solution.get("implementation_steps", [])
    steps_formatted = "\n".join(f"{i+1}. {s}" if not s.strip().startswith(tuple("0123456789")) else s for i, s in enumerate(steps))
    expl = patch.get("patch_explanation") or solution.get("rationale") or "Targeted fix grounded in repository evidence."
    if steps:
        full_explanation = f"### Implementation Steps:\n{steps_formatted}\n\n### Design & Rationale:\n{expl}"
    else:
        full_explanation = expl

    # Index status tracking
    repo_id = state.get("repository_id")
    from app.models.code_index_status import CodeIndexStatus
    index_status_rec = db.query(CodeIndexStatus).filter(CodeIndexStatus.repository_id == repo_id).first()
    idx_state = index_status_rec.status if index_status_rec else "not_indexed"
    idx_at = index_status_rec.last_indexed_at if index_status_rec else None

    # Generate structured ActionRecommendations
    category = root_cause.get("category", "bug")
    priority = root_cause.get("priority", "P2_MEDIUM")
    triage_svc = TriageService()
    issue_body = state.get("body", "") or ""

    recommendations = []
    if category == "documentation":
        recommendations = triage_svc._recommendations(
            category="documentation",
            error_type=understanding.get("error_type"),
            has_repro=bool(understanding.get("reproduction_steps")),
            evidence=evidence,
            issue_text=f"{state.get('title', '')}\n\n{issue_body}",
            index_status=idx_state,
            priority=priority,
            priority_basis=root_cause.get("priority_rationale", ""),
        )
    else:
        if priority in ("P0_CRITICAL", "P1_HIGH"):
            recommendations.append({
                "action_type": "triage_label",
                "action_title": "Escalate using reported impact",
                "rationale": root_cause.get("priority_rationale", "High priority based on reported impact"),
                "severity": "critical" if priority == "P0_CRITICAL" else "high",
            })

        if patch.get("can_safely_patch") and patch.get("target_file"):
            recommendations.append({
                "action_type": "fix",
                "action_title": f"Review proposed patch in `{patch.get('target_file')}`",
                "rationale": expl,
                "severity": "medium",
            })

        if test_plan.get("suggested_test_code"):
            recommendations.append({
                "action_type": "test",
                "action_title": "Execute verification regression test",
                "rationale": "Verify that suggested test reproduces defect and validates remediation",
                "severity": "medium",
            })

        if not recommendations:
            recommendations = triage_svc._recommendations(
                category=category,
                error_type=understanding.get("error_type"),
                has_repro=bool(understanding.get("reproduction_steps")),
                evidence=evidence,
                issue_text=f"{state.get('title', '')}\n\n{issue_body}",
                index_status=idx_state,
                priority=priority,
                priority_basis=root_cause.get("priority_rationale", ""),
            ) or [{
                "action_type": "investigate",
                "action_title": "Inspect repository source on failing path",
                "rationale": "Verify implementation context against reported behavior",
                "severity": "info",
            }]

    # Provenance tracking (Field-level and overarching)
    node_prov = dict(state.get("node_provenance") or {})
    rc_is_ai = node_prov.get("root_cause") == "ai"
    sol_is_ai = node_prov.get("solution") == "ai"

    field_provenance = {
        "category": "ai_validated" if rc_is_ai else "deterministic_fallback",
        "priority": "ai_validated" if rc_is_ai else "deterministic_fallback",
        "priority_rationale": "ai_validated" if rc_is_ai else "deterministic_fallback",
        "root_cause": "ai_validated" if rc_is_ai else "deterministic_fallback",
        "recommended_solution": "ai_validated" if sol_is_ai else ("deterministic_fallback" if recommendations else "unavailable"),
    }

    # Overarching triage_source:
    # A triage run CANNOT claim to be AI-generated if root_cause (category, priority, hypothesis) was from fallback!
    if rc_is_ai:
        key_nodes = ["understand_issue", "analyze_evidence", "root_cause"]
        ai_count = sum(1 for k in key_nodes if node_prov.get(k) == "ai")
        triage_source = "ai_langgraph" if ai_count == len(key_nodes) else "partial_fallback"
    else:
        triage_source = "deterministic_fallback"

    # Prepare IssueAnalysis dictionary
    analysis_values = {
        "category": category,
        "priority": priority,
        "confidence": float(root_cause.get("confidence", 0.85)),
        "model_version": "repomind-langgraph-v2.1.2",
        "triage_source": triage_source,
        "field_provenance": field_provenance,
        "root_cause_hypothesis": root_cause.get("failure_mechanism", "Failure mechanism under investigation."),
        "error_type": understanding.get("error_type"),
        "stack_trace_detected": bool(understanding.get("has_stack_trace")),
        "reproduction_steps_detected": bool(understanding.get("reproduction_steps")),
        "extracted_stack_trace": understanding.get("stack_trace"),
        "affected_components": affected_files,
        "issue_facts": [
            {"kind": "github_issue", "label": f"Issue #{state.get('issue_number')}", "value": state.get("title")},
            {"kind": "reporter_claim", "label": "Reported Problem", "value": understanding.get("problem_description", state.get("title"))},
        ] + triage_svc._reported_context_facts(issue_body),
        "repository_evidence": scoped_evidence,
        "assumptions": (
            list(root_cause.get("uncertainties") or [])
            + [
                f"Citation in '{u.get('file_path')}' could not be verified in repository evidence ({u.get('rejection_reason', 'unverified')})."
                for u in validation.get("ungrounded_citations", [])
                if f"Citation in '{u.get('file_path')}' could not be verified in repository evidence ({u.get('rejection_reason', 'unverified')})."
                not in (root_cause.get("uncertainties") or [])
            ]
        ) or [
            "RepoMind has not run the issue's reproduction or independently verified its reported behavior."
        ],
        "priority_rationale": root_cause.get("priority_rationale", "Impact rating evaluated from evidence"),
        "repository_index_status": idx_state,
        "repository_indexed_at": idx_at,
        "source_content_digest": TriageService.issue_content_digest(state.get("title", ""), state.get("body", "")),
        "fix_target_file": patch.get("target_file") if patch.get("can_safely_patch") else None,
        "proposed_code_patch": patch.get("unified_diff") if patch.get("can_safely_patch") else None,
        "verification_test_code": test_plan.get("suggested_test_code"),
        "patch_explanation": full_explanation,
        "analyzed_at": now,
    }

    # Persist or update in database
    analysis_rec = db.query(IssueAnalysis).filter(IssueAnalysis.issue_id == issue_id).first()
    if analysis_rec:
        for k, v in analysis_values.items():
            setattr(analysis_rec, k, v)
    else:
        analysis_rec = IssueAnalysis(issue_id=issue_id, **analysis_values)
        db.add(analysis_rec)
    db.flush()

    # Persist action recommendations
    db.query(ActionRecommendation).filter(ActionRecommendation.issue_id == issue_id).delete()
    for rec in recommendations:
        db.add(ActionRecommendation(
            issue_id=issue_id,
            action_type=rec["action_type"],
            action_title=rec["action_title"],
            rationale=rec["rationale"],
            severity=rec["severity"],
            created_at=now,
        ))
    db.commit()
    db.refresh(analysis_rec)

    final_result = GraphInvestigationResult(
        issue_id=issue_id,
        category=analysis_values["category"],
        priority=analysis_values["priority"],
        confidence=analysis_values["confidence"],
        model_version=analysis_values["model_version"],
        triage_source=triage_source,
        field_provenance=field_provenance,
        root_cause_hypothesis=analysis_values["root_cause_hypothesis"],
        error_type=analysis_values["error_type"],
        stack_trace_detected=analysis_values["stack_trace_detected"],
        reproduction_steps_detected=analysis_values["reproduction_steps_detected"],
        extracted_stack_trace=analysis_values["extracted_stack_trace"],
        affected_components=affected_files,
        issue_facts=analysis_values["issue_facts"],
        repository_evidence=evidence,
        assumptions=analysis_values["assumptions"],
        priority_rationale=analysis_values["priority_rationale"],
        repository_index_status=analysis_values["repository_index_status"],
        repository_indexed_at=analysis_values["repository_indexed_at"],
        fix_target_file=analysis_values["fix_target_file"],
        proposed_code_patch=analysis_values["proposed_code_patch"],
        verification_test_code=analysis_values["verification_test_code"],
        patch_explanation=analysis_values["patch_explanation"],
        solution_summary=expl,
        implementation_steps=steps,
        retrieval_hops=state.get("retrieval_hop_count", 1),
        evidence_sufficiency=validation.get("is_sufficient", False),
        patch_validation=PatchValidationResult(**patch_val) if patch_val else None,
        test_plan=VerificationTestPlan(**test_plan) if test_plan else None,
        investigation_status="completed" if validation.get("is_sufficient") else "insufficient_evidence",
        provider_info=state.get("provider_info", {}),
        analyzed_at=now,
    )

    return {
        "final_analysis": final_result.model_dump(),
        "status": "completed",
    }
