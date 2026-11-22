"""
Scratch script to measure baseline latency of each node in the RepoMind Issue Investigation Pipeline.
Runs against local Ollama llama3.2 to get real-world baseline timings.
"""

import asyncio
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import sys
import time

backend_dir = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(backend_dir))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base
from app.models.code_chunk import CodeChunk
from app.models.code_index_status import CodeIndexStatus
from app.models.issue import Issue
from app.models.repository import Repository
from app.models.user import User
from app.services.llm_service import LLMService
from app.services.rag_service import RAGService
from app.agents.issue_solver.state import IssueSolverState
from app.agents.issue_solver.nodes import (
    understand_issue_node,
    initial_code_retrieval_node,
    analyze_evidence_node,
    multi_hop_retrieval_node,
    root_cause_investigation_node,
    validate_evidence_node,
    generate_solution_node,
    generate_patch_node,
    validate_patch_node,
    correct_patch_node,
    generate_tests_node,
    finalize_output_node,
)
from app.agents.issue_solver.graph import (
    build_issue_solver_graph,
    solve_issue_graph,
    route_after_evidence_analysis,
    route_after_patch_validation,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("BenchmarkBaseline")


async def run_baseline_benchmark():
    print("=" * 70)
    print("  RepoMind Phase 2.5.8D-3 Latency & Bottleneck Benchmark")
    print("=" * 70)

    # 1. Setup in-memory DB with realistic repo & issue
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        echo=False,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()

    user = User(email="bench@repomind.io", username="bench", password_hash="pw", is_active=True)
    db.add(user)
    db.flush()

    repo = Repository(
        user_id=user.id,
        github_repo_id=12345,
        full_name="acme/auth-service",
        name="auth-service",
        owner="acme",
        html_url="https://github.com/acme/auth-service",
    )
    db.add(repo)
    db.flush()

    status = CodeIndexStatus(
        repository_id=repo.id,
        status="indexed",
        total_files=2,
        indexed_chunks=2,
        last_indexed_at=datetime.now(timezone.utc),
    )
    db.add(status)

    chunk_auth = CodeChunk(
        repository_id=repo.id,
        file_path="src/auth/session.py",
        language="python",
        start_line=20,
        end_line=45,
        content="""def get_session_user(request):
    auth_header = request.headers.get("Authorization")
    if not auth_header:
        raise ValueError("Missing Authorization header")
    token = auth_header.split(" ")[1]
    payload = decode_jwt(token)
    return payload["user_id"]""",
        chunk_hash="a" * 64,
        source_type="code",
    )
    chunk_jwt = CodeChunk(
        repository_id=repo.id,
        file_path="src/auth/jwt_utils.py",
        language="python",
        start_line=10,
        end_line=30,
        content="""def decode_jwt(raw_token: str):
    # Decodes token payload; claims store user id under 'sub'
    return {"sub": "usr_999", "exp": 1700000000}""",
        chunk_hash="b" * 64,
        source_type="code",
    )
    db.add_all([chunk_auth, chunk_jwt])
    db.commit()

    issue = Issue(
        repository_id=repo.id,
        github_issue_id=1234501,
        issue_number=101,
        title="KeyError: 'user_id' in get_session_user when decoding valid JWT tokens",
        body="""Traceback (most recent call last):
  File "src/auth/session.py", line 26, in get_session_user
    return payload["user_id"]
KeyError: 'user_id'

Reproduction Steps:
1. Issue a valid JWT token via login endpoint.
2. Call GET /me with Bearer token.
3. KeyError occurs because claims contain 'sub' instead of 'user_id'.

Environment: Python 3.12, auth-service v2.1.0""",
        state="open",
        labels=[{"name": "bug"}],
        html_url="https://github.com/acme/auth-service/issues/101",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)

    # 2. Setup services with live Ollama llama3.2
    llm_svc = LLMService(primary_provider="ollama", ollama_model=settings.OLLAMA_MODEL)
    rag_svc = RAGService(llm_service=llm_svc)

    print(f"\n[Configuration]")
    print(f"  • Primary LLM Provider: {llm_svc.primary_provider}")
    print(f"  • Ollama Model        : {settings.OLLAMA_MODEL}")
    print(f"  • Issue Number        : #{issue.issue_number}")
    print(f"  • Issue Title         : {issue.title}")

    # 3. Step-by-Step Node Latency Profiling
    timings = {}
    llm_call_count = 0

    state: IssueSolverState = {
        "issue_id": issue.id,
        "repository_id": issue.repository_id,
        "issue_number": issue.issue_number,
        "title": issue.title,
        "body": issue.body or "",
        "labels": ["bug"],
        "author": "reporter",
        "html_url": issue.html_url or "",
        "repository_full_name": repo.full_name,
        "index_status": "indexed",
        "retrieval_history": [],
        "retrieval_hop_count": 0,
        "patch_retry_count": 0,
        "errors": [],
        "node_provenance": {},
        "provider_info": {"primary": "ollama", "fallback": None},
    }

    print("\n[Step-by-Step Latency Profiling]")

    # Node 1: Understand Issue
    t0 = time.perf_counter()
    res1 = await understand_issue_node(state, llm_svc)
    dt1 = time.perf_counter() - t0
    state.update(res1)
    timings["Node 1: understand_issue (LLM)"] = dt1
    llm_call_count += 1
    print(f"  1. understand_issue_node     : {dt1:6.2f}s  (LLM Call #1)")

    # Node 2: Initial Retrieval
    t0 = time.perf_counter()
    res2 = await initial_code_retrieval_node(state, db, rag_svc)
    dt2 = time.perf_counter() - t0
    state.update(res2)
    timings["Node 2: initial_retrieval (DB)"] = dt2
    print(f"  2. initial_retrieval_node    : {dt2:6.4f}s  (DB RAG - chunks: {len(state.get('evidence', []))})")

    # Node 3: Analyze Evidence
    t0 = time.perf_counter()
    res3 = await analyze_evidence_node(state, llm_svc)
    dt3 = time.perf_counter() - t0
    state.update(res3)
    timings["Node 3: analyze_evidence (LLM)"] = dt3
    llm_call_count += 1
    ev_analysis = state.get("evidence_analysis", {})
    print(f"  3. analyze_evidence_node     : {dt3:6.2f}s  (LLM Call #2 - is_sufficient: {ev_analysis.get('is_sufficient')})")

    # Check routing
    next_step = route_after_evidence_analysis(state)
    print(f"     -> route_after_evidence_analysis: '{next_step}'")

    # If multi-hop triggered
    if next_step == "multi_hop_retrieval":
        t0 = time.perf_counter()
        res4 = await multi_hop_retrieval_node(state, db, rag_svc)
        dt4 = time.perf_counter() - t0
        state.update(res4)
        timings["Node 4: multi_hop_retrieval (DB)"] = dt4
        print(f"  4. multi_hop_retrieval_node  : {dt4:6.4f}s  (DB RAG - chunks: {len(state.get('evidence', []))})")
    else:
        timings["Node 4: multi_hop_retrieval"] = 0.0

    # Node 5: Root Cause Investigation
    t0 = time.perf_counter()
    res5 = await root_cause_investigation_node(state, llm_svc)
    dt5 = time.perf_counter() - t0
    state.update(res5)
    timings["Node 5: root_cause (LLM)"] = dt5
    llm_call_count += 1
    rc = state.get("root_cause", {})
    print(f"  5. root_cause_node           : {dt5:6.2f}s  (LLM Call #3 - confirmed: {rc.get('is_confirmed')})")

    # Node 6: Validate Evidence
    t0 = time.perf_counter()
    res6 = await validate_evidence_node(state)
    dt6 = time.perf_counter() - t0
    state.update(res6)
    timings["Node 6: validate_evidence (CPU)"] = dt6
    ev_val = state.get("evidence_validation", {})
    print(f"  6. validate_evidence_node    : {dt6:6.4f}s  (CPU - confirmed citations: {len(ev_val.get('confirmed_citations', []))})")

    # Node 7: Solution Plan
    t0 = time.perf_counter()
    res7 = await generate_solution_node(state, llm_svc)
    dt7 = time.perf_counter() - t0
    state.update(res7)
    timings["Node 7: generate_solution (LLM)"] = dt7
    llm_call_count += 1
    sol = state.get("solution", {})
    print(f"  7. generate_solution_node    : {dt7:6.2f}s  (LLM Call #4 - target: {sol.get('target_files')})")

    # Node 8: Generate Patch
    t0 = time.perf_counter()
    res8 = await generate_patch_node(state, llm_svc)
    dt8 = time.perf_counter() - t0
    state.update(res8)
    timings["Node 8: generate_patch (LLM)"] = dt8
    patch = state.get("patch", {})
    if patch.get("can_safely_patch"):
        llm_call_count += 1
    print(f"  8. generate_patch_node       : {dt8:6.2f}s  (LLM Call #5 - safe: {patch.get('can_safely_patch')})")

    # Node 9: Validate Patch
    t0 = time.perf_counter()
    res9 = await validate_patch_node(state)
    dt9 = time.perf_counter() - t0
    state.update(res9)
    timings["Node 9: validate_patch (CPU)"] = dt9
    p_val = state.get("patch_validation", {})
    print(f"  9. validate_patch_node       : {dt9:6.4f}s  (CPU AST - valid: {p_val.get('is_valid')})")

    # Node 11: Generate Tests
    t0 = time.perf_counter()
    res11 = await generate_tests_node(state, llm_svc)
    dt11 = time.perf_counter() - t0
    state.update(res11)
    timings["Node 11: generate_tests (LLM)"] = dt11
    llm_call_count += 1
    print(f" 11. generate_tests_node       : {dt11:6.2f}s  (LLM Call #6)")

    # Node 12: Finalize Output
    t0 = time.perf_counter()
    res12 = await finalize_output_node(state, db)
    dt12 = time.perf_counter() - t0
    state.update(res12)
    timings["Node 12: finalize_output (DB)"] = dt12
    print(f" 12. finalize_output_node      : {dt12:6.4f}s  (DB commit)")

    total_time = sum(timings.values())
    llm_time = sum(v for k, v in timings.items() if "(LLM)" in k)
    cpu_db_time = total_time - llm_time

    print("\n" + "=" * 70)
    print("  BASELINE LATENCY SUMMARY")
    print("=" * 70)
    print(f"  • Total Pipeline Execution Time : {total_time:6.2f}s ({total_time/60:4.2f} min)")
    print(f"  • Total Sequential LLM Calls   : {llm_call_count}")
    print(f"  • Total Time in LLM Inference  : {llm_time:6.2f}s ({llm_time/total_time*100:4.1f}% of total)")
    print(f"  • Total Time in CPU / DB / AST : {cpu_db_time:6.4f}s ({cpu_db_time/total_time*100:4.2f}% of total)")
    print("=" * 70)

    # Save results as JSON
    out_path = Path(__file__).resolve().parent / "baseline_latency_profile.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "model": settings.OLLAMA_MODEL,
            "provider": llm_svc.primary_provider,
            "total_time_s": total_time,
            "llm_time_s": llm_time,
            "cpu_db_time_s": cpu_db_time,
            "llm_call_count": llm_call_count,
            "timings": timings,
        }, f, indent=2)
    print(f"Saved baseline latency profile to: {out_path}")


if __name__ == "__main__":
    asyncio.run(run_baseline_benchmark())
