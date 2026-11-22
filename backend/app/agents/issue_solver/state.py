from typing import Any, TypedDict


class IssueSolverState(TypedDict, total=False):
    """
    Typed state object shared across all nodes of the LangGraph issue-solver.
    Preserves immutability boundaries while allowing clean state progression.
    """
    # Issue identity and metadata
    issue_id: int
    repository_id: int
    issue_number: int
    title: str
    body: str
    labels: list[str]
    author: str
    html_url: str
    repository_full_name: str
    index_status: str

    # Node 1: Understanding
    understanding: dict[str, Any]

    # Node 2 & 4: Retrieval and multi-hop
    evidence: list[dict[str, Any]]
    retrieval_history: list[str]
    retrieval_hop_count: int

    # Node 3: Evidence Analysis
    evidence_analysis: dict[str, Any]

    # Node 5: Root-Cause Investigation
    root_cause: dict[str, Any]

    # Node 6: Evidence Validation
    evidence_validation: dict[str, Any]

    # Node 7: Solution Planning
    solution: dict[str, Any]
    precomputed_patch: dict[str, Any]

    # Node 8: Patch Generation
    patch: dict[str, Any]

    # Node 9 & 10: Patch Validation and Self-Correction
    patch_validation: dict[str, Any]
    patch_retry_count: int

    # Node 11: Verification Test Plan
    test_plan: dict[str, Any]

    # Node 12: Final Output and Telemetry
    final_analysis: dict[str, Any]
    status: str
    errors: list[str]
    provider_info: dict[str, Any]
    node_provenance: dict[str, str]
