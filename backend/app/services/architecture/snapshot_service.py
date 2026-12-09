import hashlib
from datetime import datetime, timezone
import inspect as py_inspect
import logging
from typing import Any
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.architecture import (
    ArchitectureDiagram,
    ArchitectureEdge,
    ArchitectureNode,
    ArchitectureSnapshot,
)
from app.models.code_chunk import CodeChunk
from app.models.repository import Repository
from app.services.architecture.diff_engine import store_snapshot_diff
from app.services.architecture.extractor import FileExtractionResult, extract_file_architecture
from app.services.architecture.graph_builder import ArchitectureGraphData, build_architecture_graph
from app.services.architecture.mermaid_generator import GeneratedDiagram, generate_diagram_collection
from app.services.code_indexing_service import CodeIndexingService
from app.services.github_client import GitHubClient


logger = logging.getLogger("repomind.architecture")

_DEFAULT_MAX_FILE_SIZE_BYTES = 250000
STALE_ANALYZING_SECONDS = 300
_IN_PROGRESS_REPOS: set[int] = set()


class ArchitectureAnalysisConflictError(Exception):
    """Raised when an architecture analysis is already in progress for the repository."""

_indexer_singleton: CodeIndexingService | None = None


def _get_code_indexer() -> CodeIndexingService:
    global _indexer_singleton
    if _indexer_singleton is None:
        _indexer_singleton = CodeIndexingService()
    return _indexer_singleton

_ARCHITECTURAL_CONFIG_FILES = {
    "package.json",
    "requirements.txt",
    "pyproject.toml",
    "docker-compose.yml",
    "docker-compose.yaml",
    "dockerfile",
    "schema.prisma",
}


_NON_CODE_DOC_EXTENSIONS = {".md", ".mdx", ".txt", ".rst"}
_NON_CODE_PREFIXES = ("issues/", "pull_requests/", "prs/")
_TEST_OR_FIXTURE_SEGMENTS = ("/tests/", "/test/", "/spec/", "/specs/", "/fixtures/", "/examples/", "/example/", "/tutorial/", "/tutorials/", "/benchmarks/")


def _is_test_or_example_path(path: str) -> bool:
    norm = "/" + path.replace("\\", "/").strip().lstrip("/").lower()
    if any(seg in norm for seg in _TEST_OR_FIXTURE_SEGMENTS):
        return True
    base = norm.rsplit("/", 1)[-1]
    return (
        base.startswith("test_")
        or ".test." in base
        or ".spec." in base
        or base.endswith("_test.py")
        or base.endswith("_test.go")
    )


async def _close_github_client(client: Any) -> None:
    """Safely close optional HTTP resources on GitHubClient or mocked clients."""
    aclose = getattr(client, "aclose", None)
    if callable(aclose):
        await aclose()
        return
    close = getattr(client, "close", None)
    if callable(close):
        res = close()
        if py_inspect.isawaitable(res):
            await res


def _is_eligible_code_chunk(path: str | None, source_type: str | None) -> bool:
    """Return True only for genuine source/config code chunks, excluding issue/PR markdown documents."""
    if not path:
        return False
    norm = path.replace("\\", "/").strip().lstrip("/")
    lower = norm.lower()
    if any(lower.startswith(prefix) for prefix in _NON_CODE_PREFIXES):
        return False
    if source_type is not None and source_type != "code":
        return False
    ext = ("." + lower.rsplit(".", 1)[-1]) if "." in lower.rsplit("/", 1)[-1] else ""
    if ext in _NON_CODE_DOC_EXTENSIONS:
        return False
    return _is_architecture_relevant_path(norm)


def _is_architecture_relevant_path(path: str) -> bool:
    norm = path.replace("\\", "/").strip().lstrip("/")
    lower = norm.lower()
    if any(lower.startswith(prefix) for prefix in _NON_CODE_PREFIXES):
        return False
    indexer = _get_code_indexer()
    if indexer.is_excluded_path(norm):
        return False
    basename = lower.rsplit("/", 1)[-1]
    ext = ("." + basename.rsplit(".", 1)[-1]) if "." in basename else ""
    if ext in _NON_CODE_DOC_EXTENSIONS:
        return False
    if basename in _ARCHITECTURAL_CONFIG_FILES or lower.endswith((".sql", ".prisma")):
        return True
    return indexer.is_supported_language(norm)


def _architecture_file_priority(path: str, repo_name: str) -> tuple[int, str]:
    indexer = _get_code_indexer()
    base_tier = indexer.file_priority(path, repo_name)
    lower = path.lower().replace("\\", "/")
    basename = lower.rsplit("/", 1)[-1]
    score = (6 - base_tier) * 10
    if any(k in lower for k in ("router", "route", "model", "schema", "database", "service", "main.", "app.")):
        score += 15
    if basename in _ARCHITECTURAL_CONFIG_FILES or lower.endswith((".sql", ".prisma")):
        score += 12
    if "frontend/" in lower or "src/components/" in lower:
        score += 5
    return (score, lower)


def _looks_like_source_code(file_path: str, content: str) -> bool:
    """Validate that legacy source_type IS NULL chunk content matches source/config code rather than prose."""
    stripped = (content or "").strip()
    if not stripped:
        return False
    lower_fp = file_path.lower()
    if any(lower_fp.endswith(ext) for ext in (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".sql", ".prisma")):
        code_markers = (
            "def ", "class ", "import ", "from ", "export ", "function ",
            "const ", "let ", "var ", "interface ", "type ", "package ",
            "func ", "struct ", "fn ", "pub ", "CREATE TABLE", "ALTER TABLE",
            "model ", "return ", "@", "{", "}", ";", "=>",
        )
        return any(m in stripped for m in code_markers)
    # Config/JSON/YAML/Dockerfiles
    return any(tok in stripped for tok in (":", "{", "=", "FROM "))


def _load_cached_code_chunks(db: Session, repository_id: int) -> dict[str, str]:
    """Assemble full cached source files from genuine code CodeChunk records via narrow column projection."""
    rows = (
        db.query(
            CodeChunk.file_path,
            CodeChunk.start_line,
            CodeChunk.end_line,
            CodeChunk.content,
            CodeChunk.source_type,
        )
        .filter(
            CodeChunk.repository_id == repository_id,
            or_(CodeChunk.source_type == "code", CodeChunk.source_type.is_(None)),
        )
        .order_by(CodeChunk.file_path.asc(), CodeChunk.start_line.asc(), CodeChunk.id.asc())
        .all()
    )
    by_file: dict[str, list[tuple[int | None, int | None, str | None, str | None]]] = {}
    for file_path, start_line, end_line, content, source_type in rows:
        if not _is_eligible_code_chunk(file_path, source_type):
            continue
        norm_fp = str(file_path).replace("\\", "/").lstrip("/")
        by_file.setdefault(norm_fp, []).append((start_line, end_line, content, source_type))

    reconstructed: dict[str, str] = {}
    for fp, file_chunks in by_file.items():
        # Combine non-overlapping/ordered chunks cleanly by line boundaries
        lines_buf: list[str] = []
        last_end = 0
        saw_legacy_null = any(st is None for _, _, _, st in file_chunks)
        for ch_start, ch_end, ch_content, _ in file_chunks:
            chunk_lines = (ch_content or "").splitlines()
            start_line = ch_start or (last_end + 1)
            if start_line <= last_end and last_end > 0:
                overlap = last_end - start_line + 1
                chunk_lines = chunk_lines[overlap:]
            elif start_line > last_end + 1 and lines_buf:
                lines_buf.extend([""] * min(start_line - last_end - 1, 5))
            lines_buf.extend(chunk_lines)
            last_end = max(last_end, ch_end or (last_end + len(chunk_lines)))
        text = "\n".join(lines_buf).strip()
        if not text:
            continue
        if saw_legacy_null and not _looks_like_source_code(fp, text):
            continue
        reconstructed[fp] = text
    return reconstructed


def _prefer_non_test_paths(paths: list[str]) -> list[str]:
    """Exclude unit tests/examples from architecture extraction when production source files exist."""
    prod_paths = [p for p in paths if not _is_test_or_example_path(p)]
    return prod_paths if prod_paths else paths


async def _collect_repository_files(
    db: Session,
    repository: Repository,
    max_files: int,
    github_token: str | None = None,
    file_contents_override: dict[str, str] | None = None,
) -> tuple[dict[str, str], str | None, str | None, dict[str, str]]:
    """
    Collect repository source/config files up to max_files.
    Returns (file_contents, commit_sha, commit_message, file_hashes).
    """
    if file_contents_override is not None:
        relevant = _prefer_non_test_paths(
            [p for p in file_contents_override.keys() if _is_architecture_relevant_path(p)]
        )
        selected_paths = sorted(
            relevant,
            key=lambda p: _architecture_file_priority(p, repository.name),
            reverse=True,
        )[:max_files]
        contents = {p: file_contents_override[p] for p in selected_paths}
        hashes = {p: hashlib.sha256(c.encode("utf-8", errors="replace")).hexdigest() for p, c in contents.items()}
        return contents, None, None, hashes

    cached_files = _load_cached_code_chunks(db, repository.id)
    commit_sha: str | None = None
    commit_message: str | None = None
    contents: dict[str, str] = {}

    if repository.owner and repository.name:
        client = GitHubClient(token=github_token)
        try:
            repo_meta = await client.get_repository(repository.owner, repository.name)
            default_branch = (repo_meta or {}).get("default_branch") or "main"
            tree_meta = await client.get_repository_tree_with_metadata(
                repository.owner, repository.name, default_branch=default_branch
            )
            commit_sha = tree_meta.get("sha")
            tree_entries = tree_meta.get("tree") or []

            all_candidates = [
                item
                for item in tree_entries
                if item.get("type") == "blob"
                and item.get("path")
                and (item.get("size") or 0) <= getattr(settings, "MAX_FILE_SIZE_BYTES", _DEFAULT_MAX_FILE_SIZE_BYTES)
                and _is_architecture_relevant_path(item["path"])
            ]
            prod_candidates = [item for item in all_candidates if not _is_test_or_example_path(item["path"])]
            candidates = prod_candidates if prod_candidates else all_candidates
            candidates.sort(
                key=lambda item: _architecture_file_priority(item["path"], repository.name),
                reverse=True,
            )
            for item in candidates[:max_files]:
                path = item["path"]
                if path in cached_files:
                    contents[path] = cached_files[path]
                    continue
                text = await client.get_file_content(
                    repository.owner, repository.name, path, ref=default_branch
                )
                if text:
                    contents[path] = text
        except Exception as exc:
            logger.warning(
                f"GitHub fetch failed during architecture snapshot for {repository.full_name}, falling back to cached chunks: {exc}"
            )
        finally:
            await _close_github_client(client)

    if not contents and cached_files:
        eligible_cached_keys = _prefer_non_test_paths(list(cached_files.keys()))
        ranked_cached = sorted(
            eligible_cached_keys,
            key=lambda p: _architecture_file_priority(p, repository.name),
            reverse=True,
        )[:max_files]
        contents = {p: cached_files[p] for p in ranked_cached}

    hashes = {p: hashlib.sha256(c.encode("utf-8", errors="replace")).hexdigest() for p, c in contents.items()}
    return contents, commit_sha, commit_message, hashes


def get_latest_completed_snapshot(db: Session, repository_id: int) -> ArchitectureSnapshot | None:
    return (
        db.query(ArchitectureSnapshot)
        .filter(
            ArchitectureSnapshot.repository_id == repository_id,
            ArchitectureSnapshot.status == "completed",
        )
        .order_by(ArchitectureSnapshot.version.desc(), ArchitectureSnapshot.id.desc())
        .first()
    )


def graph_from_snapshot(db: Session, snapshot: ArchitectureSnapshot) -> ArchitectureGraphData:
    """Reconstruct in-memory ArchitectureGraphData from persisted ArchitectureNode & ArchitectureEdge rows."""
    from app.services.architecture.graph_builder import GraphEdge, GraphNode

    db_nodes = db.query(ArchitectureNode).filter(ArchitectureNode.snapshot_id == snapshot.id).all()
    db_edges = db.query(ArchitectureEdge).filter(ArchitectureEdge.snapshot_id == snapshot.id).all()

    nodes = [
        GraphNode(
            stable_id=n.stable_id,
            mermaid_id=n.mermaid_id,
            node_type=n.node_type,
            name=n.name,
            module=n.module,
            file_path=n.file_path,
            start_line=n.start_line,
            end_line=n.end_line,
            language=n.language,
            description=n.description,
            responsibility=n.responsibility,
            signature=n.signature,
            extraction_method=n.extraction_method,
            verification_status=n.verification_status,
            confidence=n.confidence,
            attributes=dict(n.attributes or {}),
        )
        for n in db_nodes
    ]
    edges = [
        GraphEdge(
            stable_id=e.stable_id,
            source_node_id=e.source_node_id,
            target_node_id=e.target_node_id,
            edge_type=e.edge_type,
            label=e.label,
            file_path=e.file_path,
            start_line=e.start_line,
            end_line=e.end_line,
            extraction_method=e.extraction_method,
            verification_status=e.verification_status,
            confidence=e.confidence,
            edge_metadata=dict(e.edge_metadata or {}),
        )
        for e in db_edges
    ]
    return ArchitectureGraphData(
        nodes=nodes,
        edges=edges,
        files_analyzed=snapshot.files_analyzed,
        files_unparsed=snapshot.files_unparsed,
        unparsed_files=list(snapshot.unparsed_files or []),
        languages_detected=list(snapshot.languages_detected or []),
        coverage_summary=dict(snapshot.coverage_summary or {}),
    )


def _recover_stale_analyzing_snapshots(db: Session, repository_id: int) -> bool:
    """
    Recover stale `analyzing` snapshots older than STALE_ANALYZING_SECONDS without altering valid completed ones.
    Returns True if an active (non-stale) analysis is still in progress.
    """
    active_rows = (
        db.query(ArchitectureSnapshot)
        .filter(
            ArchitectureSnapshot.repository_id == repository_id,
            ArchitectureSnapshot.status == "analyzing",
        )
        .all()
    )
    now = datetime.now(timezone.utc)
    has_live_active = False
    recovered_any = False
    for row in active_rows:
        created = row.created_at
        if created and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        age_seconds = (now - created).total_seconds() if created else STALE_ANALYZING_SECONDS + 1
        if age_seconds >= STALE_ANALYZING_SECONDS:
            row.status = "failed"
            row.error_message = "Recovered stale in-progress architecture snapshot after timeout."
            recovered_any = True
        else:
            has_live_active = True
    if recovered_any:
        db.commit()
    return has_live_active


async def analyze_repository_architecture(
    db: Session,
    repository: Repository,
    force_refresh: bool = False,
    generate_diagrams: bool = True,
    max_files: int | None = None,
    github_token: str | None = None,
    file_contents_override: dict[str, str] | None = None,
    git_renames: dict[str, str] | None = None,
) -> ArchitectureSnapshot:
    """
    Analyze a repository, persist a versioned ArchitectureSnapshot + nodes/edges + diagram collection,
    and diff against the previous completed snapshot.
    Enforces per-repository concurrency safety, recovers stale in-progress rows, and never overwrites
    or deletes the last valid completed snapshot if analysis fails.
    """
    if repository.id in _IN_PROGRESS_REPOS:
        raise ArchitectureAnalysisConflictError(
            f"Architecture analysis is already in progress for repository '{repository.full_name}'."
        )

    if _recover_stale_analyzing_snapshots(db, repository.id):
        raise ArchitectureAnalysisConflictError(
            f"Architecture analysis is already in progress for repository '{repository.full_name}'."
        )

    _IN_PROGRESS_REPOS.add(repository.id)
    snap: ArchitectureSnapshot | None = None
    previous_completed = get_latest_completed_snapshot(db, repository.id)
    file_limit = max_files or settings.ARCHITECTURE_MAX_FILES

    try:
        latest_any = (
            db.query(ArchitectureSnapshot)
            .filter(ArchitectureSnapshot.repository_id == repository.id)
            .order_by(ArchitectureSnapshot.version.desc())
            .first()
        )
        next_version = (latest_any.version + 1) if latest_any else 1

        snap = ArchitectureSnapshot(
            repository_id=repository.id,
            version=next_version,
            status="analyzing",
            created_at=datetime.now(timezone.utc),
        )
        db.add(snap)
        try:
            db.commit()
            db.refresh(snap)
        except IntegrityError:
            db.rollback()
            snap = None
            raise ArchitectureAnalysisConflictError(
                f"Concurrent architecture snapshot conflict for repository '{repository.full_name}'."
            )

        contents, commit_sha, commit_message, file_hashes = await _collect_repository_files(
            db=db,
            repository=repository,
            max_files=file_limit,
            github_token=github_token,
            file_contents_override=file_contents_override,
        )

        # Reuse previous completed snapshot cleanly if source hashes are unchanged
        if (
            not force_refresh
            and previous_completed is not None
            and previous_completed.file_hashes == file_hashes
            and file_hashes
        ):
            db.delete(snap)
            db.commit()
            snap = None
            return previous_completed

        if not contents:
            snap.status = "failed"
            snap.commit_sha = commit_sha
            snap.commit_message = commit_message
            snap.error_message = "No analyzable repository source files could be loaded from GitHub or indexed chunks."
            db.commit()
            db.refresh(snap)
            if previous_completed is not None:
                return previous_completed
            return snap

        snap.commit_sha = commit_sha
        snap.commit_message = commit_message
        snap.file_hashes = file_hashes

        extractions: list[FileExtractionResult] = [
            extract_file_architecture(path, text) for path, text in contents.items()
        ]
        graph = build_architecture_graph(extractions)

        diagram_collection: list[GeneratedDiagram] = []
        if generate_diagrams:
            diagram_collection = generate_diagram_collection(
                graph=graph,
                repo_full_name=repository.full_name,
            )

        for n in graph.nodes:
            db.add(
                ArchitectureNode(
                    snapshot_id=snap.id,
                    repository_id=repository.id,
                    stable_id=n.stable_id,
                    mermaid_id=n.mermaid_id,
                    node_type=n.node_type,
                    name=n.name[:255],
                    module=n.module,
                    file_path=n.file_path,
                    start_line=n.start_line,
                    end_line=n.end_line,
                    language=n.language,
                    description=n.description,
                    responsibility=n.responsibility,
                    signature=n.signature,
                    extraction_method=n.extraction_method,
                    verification_status=n.verification_status,
                    confidence=n.confidence,
                    attributes=n.attributes,
                )
            )

        for e in graph.edges:
            db.add(
                ArchitectureEdge(
                    snapshot_id=snap.id,
                    repository_id=repository.id,
                    stable_id=e.stable_id,
                    source_node_id=e.source_node_id,
                    target_node_id=e.target_node_id,
                    edge_type=e.edge_type,
                    label=e.label,
                    file_path=e.file_path,
                    start_line=e.start_line,
                    end_line=e.end_line,
                    extraction_method=e.extraction_method,
                    verification_status=e.verification_status,
                    confidence=e.confidence,
                    edge_metadata=e.edge_metadata,
                )
            )

        for d in diagram_collection:
            db.add(
                ArchitectureDiagram(
                    repository_id=repository.id,
                    snapshot_id=snap.id,
                    diagram_type=d.diagram_type,
                    title=d.title[:255],
                    description=d.description,
                    scope=d.scope,
                    mermaid_code=d.mermaid_code,
                    is_custom=d.is_custom,
                    is_valid=d.is_valid,
                    validation_status=d.validation_status,
                    validation_errors=d.validation_errors,
                    repair_attempts=d.repair_attempts,
                    node_mapping=d.node_mapping,
                    citations=d.citations,
                    provider_info=d.provider_info,
                )
            )

        snap.files_analyzed = graph.files_analyzed
        snap.files_unparsed = graph.files_unparsed
        snap.unparsed_files = graph.unparsed_files
        snap.languages_detected = graph.languages_detected
        snap.coverage_summary = graph.coverage_summary
        snap.summary = (
            f"Analyzed {graph.files_analyzed} files across {', '.join(graph.languages_detected) or 'detected modules'}: "
            f"{len(graph.nodes)} nodes, {len(graph.edges)} edges, {len(diagram_collection)} diagrams."
        )
        snap.status = "completed"
        snap.completed_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(snap)

        if previous_completed is not None and previous_completed.id != snap.id:
            store_snapshot_diff(
                db=db,
                repository_id=repository.id,
                from_snapshot_id=previous_completed.id,
                to_snapshot_id=snap.id,
                git_renames=git_renames,
            )

        return snap
    except ArchitectureAnalysisConflictError:
        raise
    except Exception as exc:
        db.rollback()
        if snap is not None:
            try:
                failed = db.query(ArchitectureSnapshot).filter(ArchitectureSnapshot.id == snap.id).first()
                if failed:
                    failed.status = "failed"
                    failed.error_message = str(exc)[:1000]
                    db.commit()
            except Exception:
                db.rollback()
        logger.exception(f"Architecture analysis failed for {repository.full_name}: {exc}")
        if previous_completed is not None:
            return previous_completed
        raise
    finally:
        _IN_PROGRESS_REPOS.discard(repository.id)


async def refresh_after_sync_if_enabled(
    db: Session,
    repository: Repository,
    github_token: str | None = None,
) -> ArchitectureSnapshot | None:
    """Optional non-blocking hook called after repository sync."""
    if not settings.ARCHITECTURE_INTELLIGENCE_ENABLED:
        return None
    try:
        return await analyze_repository_architecture(
            db=db,
            repository=repository,
            force_refresh=False,
            generate_diagrams=True,
            github_token=github_token,
        )
    except Exception as exc:
        logger.warning(f"Post-sync architecture refresh skipped for {repository.full_name}: {exc}")
        return None
