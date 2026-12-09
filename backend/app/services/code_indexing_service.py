from datetime import datetime, timezone
import hashlib
import logging
import os
from pathlib import Path
import re
from typing import Any
import uuid
from sqlalchemy.orm import Session
from app.config import settings
from app.models.code_chunk import CodeChunk
from app.models.code_index_status import CodeIndexStatus
from app.models.repository import Repository
from app.services.code_chunker import EXTENSION_TO_LANGUAGE, CodeChunker
from app.services.embedding_service import EmbeddingService
from app.services.github_client import GitHubClient
from app.services.vector_store.outbox_service import (
    enqueue_file_deletes,
    enqueue_file_upsert,
    schedule_outbox_drain,
)

logger = logging.getLogger(__name__)

# Excluded directory and file patterns
EXCLUDED_PATTERNS = [
    r"(^|/)\.git(/|$)",
    r"(^|/)node_modules(/|$)",
    r"(^|/)\.?venv(/|$)",
    r"(^|/)__pycache__(/|$)",
    r"(^|/)\.pytest_cache(/|$)",
    r"(^|/)dist(/|$)",
    r"(^|/)build(/|$)",
    r"(^|/)\.next(/|$)",
    r"(^|/)\.nuxt(/|$)",
    r"(^|/)target(/|$)",
    r"(^|/)vendor(/|$)",
    r"\.min\.(js|css)$",
    r"\.map$",
    r"\.lock$",
    r"package-lock\.json$",
    r"yarn\.lock$",
    r"pnpm-lock\.yaml$",
    r"\.(png|jpg|jpeg|gif|svg|ico|webp|mp4|webm|mp3|wav|pdf|zip|tar|gz|7z|exe|dll|so|dylib|bin|pyc|class)$",
]

CORE_CODE_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs",
    ".java", ".cpp", ".c", ".h", ".hpp", ".cs", ".rb",
    ".php", ".swift", ".kt", ".sql",
}

class CodeIndexingService:
    def __init__(
        self,
        github_client: GitHubClient | None = None,
        embedding_service: EmbeddingService | None = None,
        chunker: CodeChunker | None = None,
    ):
        self.github_client = github_client or GitHubClient()
        self.embedding_service = embedding_service or EmbeddingService()
        self.chunker = chunker or CodeChunker(
            chunk_size_lines=settings.CODE_CHUNK_SIZE_LINES,
            overlap_lines=settings.CODE_CHUNK_OVERLAP_LINES,
            chunk_size=settings.CHUNK_SIZE,
            chunk_overlap=settings.CHUNK_OVERLAP,
        )

    def is_excluded_path(self, file_path: str) -> bool:
        normalized = file_path.replace("\\", "/")
        for pattern in EXCLUDED_PATTERNS:
            if re.search(pattern, normalized, re.IGNORECASE):
                return True
        return False

    def is_supported_language(self, file_path: str) -> bool:
        ext = Path(file_path).suffix.lower()
        return ext in EXTENSION_TO_LANGUAGE

    def file_priority(self, path: str, repo_name: str = "") -> int:
        """
        Prioritizes core application source code over documentation and test fixtures
        to guarantee framework logic is indexed within the repository file limit.
        """
        normalized = path.replace("\\", "/").lower()
        ext = Path(normalized).suffix

        is_doc = any(part in normalized for part in (
            "/docs/", "docs/", "/docs_src/", "docs_src/",
            "/documentation/", "/locale/", "/translations/",
            "/examples/", "examples/", "/tutorial/", "tutorial/",
            "/tutorials/", "tutorials/", "/benchmarks/", "benchmarks/",
        )) or ext in (".md", ".html", ".css")
        is_test = any(part in normalized for part in ("/tests/", "tests/", "/test/", "test/", "/spec/", "/specs/", "/fixtures/"))
        is_config = ext in (".yml", ".yaml", ".json", ".toml", ".sh", ".bash")
        is_script = any(part in normalized for part in ("/scripts/", "scripts/", "/tools/", "tools/"))

        is_core_dir = False
        if repo_name:
            clean_repo = repo_name.lower().replace("-", "_")
            is_core_dir = normalized.startswith(f"{clean_repo}/") or normalized.startswith(f"{repo_name.lower()}/")
        is_core_dir = is_core_dir or any(normalized.startswith(prefix) for prefix in ("src/", "app/", "lib/"))

        if ext in CORE_CODE_EXTENSIONS and not is_doc and not is_test:
            if is_core_dir:
                return 0  # Highest priority: core framework/application code
            if not is_script:
                return 1  # Root/top-level source code
            return 2      # Utility scripts and tools
        if ext in CORE_CODE_EXTENSIONS and is_test:
            return 3      # Tests
        if is_config and not is_doc:
            return 4      # Build and workflow configs
        if is_doc:
            return 5      # Documentation and tutorial examples
        return 6

    @staticmethod
    def compute_content_hash(content: str) -> str:
        """Computes a reliable SHA-256 hash for raw file text."""
        normalized = content.replace("\r\n", "\n").replace("\r", "\n").strip()
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def get_or_create_status(self, db: Session, repo_id: int) -> CodeIndexStatus:
        status_rec = (
            db.query(CodeIndexStatus)
            .filter(CodeIndexStatus.repository_id == repo_id)
            .first()
        )
        if not status_rec:
            status_rec = CodeIndexStatus(
                repository_id=repo_id,
                status="not_indexed",
                total_files=0,
                indexed_chunks=0,
            )
            db.add(status_rec)
            db.commit()
            db.refresh(status_rec)
        return status_rec

    async def index_repository_code(
        self,
        db: Session,
        repository: Repository,
        max_files: int | None = None,
    ) -> CodeIndexStatus:
        """
        Content-aware incremental indexing engine:
        - Reuses chunks and embeddings for unchanged files.
        - Reprocesses and atomically replaces modified files.
        - Safely prunes deleted files and their obsolete chunks.
        - Recovers gracefully from failure without corrupting valid data.
        """
        max_files = max_files or settings.MAX_INDEXED_FILES_PER_REPO
        status_rec = self.get_or_create_status(db, repository.id)

        # Mark as indexing
        status_rec.status = "indexing"
        status_rec.error_message = None
        db.commit()

        stats = {
            "files_total": 0,
            "files_indexed_new": 0,
            "files_modified": 0,
            "files_unchanged": 0,
            "files_deleted": 0,
            "chunks_reused": 0,
            "chunks_created": 0,
            "embeddings_reused": 0,
            "embeddings_created": 0,
        }

        try:
            owner = repository.owner
            repo_name = repository.name
            if not getattr(repository, "vector_generation", None):
                repository.vector_generation = str(uuid.uuid4())
                db.flush()
            repo_generation = repository.vector_generation
            active_provider = self.embedding_service.provider
            active_model = self.embedding_service.model
            active_dim = self.embedding_service.dimension

            # 1. Fetch complete repository tree from GitHub (with truncation metadata)
            tree_entries: list[dict[str, Any]] = []
            tree_truncated = False
            try:
                tree_meta = await self.github_client.get_repository_tree_with_metadata(owner, repo_name)
                if isinstance(tree_meta, dict) and isinstance(tree_meta.get("tree"), list):
                    tree_entries = tree_meta["tree"]
                    tree_truncated = bool(tree_meta.get("truncated", False))
                    if tree_truncated:
                        logger.warning(
                            f"GitHub repository tree for {repository.full_name} is truncated; "
                            "baseline completeness across unindexed files cannot be guaranteed."
                        )
                else:
                    # Compatibility fallback for test mocks overriding only get_repository_tree()
                    fallback_tree = await self.github_client.get_repository_tree(owner, repo_name)
                    if isinstance(fallback_tree, list):
                        tree_entries = fallback_tree
            except Exception as e:
                logger.warning(f"Failed to fetch GitHub tree for {repository.full_name}: {e}")

            # Filter and prioritize valid source code files
            valid_files: list[dict[str, Any]] = []
            for entry in tree_entries:
                path = entry.get("path", "")
                mode = entry.get("type", "")
                size = entry.get("size", 0)

                if mode != "blob":
                    continue
                if self.is_excluded_path(path):
                    continue
                if not self.is_supported_language(path):
                    continue
                if size > settings.MAX_FILE_SIZE_BYTES:
                    continue

                valid_files.append(entry)

            # Sort by priority (core source code first, then configs, then docs)
            valid_files.sort(key=lambda f: (self.file_priority(f["path"], repo_name), f["path"]))
            valid_files = valid_files[:max_files]
            stats["files_total"] = len(valid_files)

            # 2. Query existing indexed file records for this repository
            existing_chunks = (
                db.query(
                    CodeChunk.file_path,
                    CodeChunk.commit_sha,
                    CodeChunk.file_hash,
                    CodeChunk.embedding_dim,
                    CodeChunk.embedding_provider,
                    CodeChunk.embedding_model,
                    CodeChunk.embedding_version,
                    CodeChunk.embedding.isnot(None).label("has_embedding"),
                )
                .filter(
                    CodeChunk.repository_id == repository.id,
                    CodeChunk.source_type == "code",
                )
                .all()
            )

            existing_files_map: dict[str, dict[str, Any]] = {}
            for chunk in existing_chunks:
                fp = chunk.file_path
                chunk_ok = bool(chunk.has_embedding) and self.embedding_service.is_compatible_metadata(
                    stored_provider=chunk.embedding_provider,
                    stored_model=chunk.embedding_model,
                    stored_dim=chunk.embedding_dim,
                    stored_version=chunk.embedding_version,
                )
                if fp not in existing_files_map:
                    existing_files_map[fp] = {
                        "commit_sha": chunk.commit_sha,
                        "file_hash": chunk.file_hash,
                        "embedding_dim": chunk.embedding_dim,
                        "embedding_provider": chunk.embedding_provider,
                        "embedding_model": chunk.embedding_model,
                        "embedding_version": chunk.embedding_version,
                        "all_compatible": chunk_ok,
                        "chunk_count": 0,
                    }
                else:
                    existing_files_map[fp]["all_compatible"] = (
                        existing_files_map[fp]["all_compatible"] and chunk_ok
                    )
                existing_files_map[fp]["chunk_count"] += 1

            # 3. Detect and prune deleted files
            current_paths = set(entry["path"] for entry in valid_files)
            deleted_paths = set(existing_files_map.keys()) - current_paths
            if deleted_paths:
                logger.info(f"Purging {len(deleted_paths)} obsolete files from code index for {repository.full_name}")
                db.query(CodeChunk).filter(
                    CodeChunk.repository_id == repository.id,
                    CodeChunk.source_type == "code",
                    CodeChunk.file_path.in_(deleted_paths),
                ).delete(synchronize_session=False)
                enqueue_file_deletes(
                    db,
                    repository_id=repository.id,
                    repo_generation=repo_generation,
                    file_paths=sorted(deleted_paths),
                )
                db.commit()
                stats["files_deleted"] = len(deleted_paths)

            successfully_indexed_files = 0

            # 4. Process each file incrementally
            for file_entry in valid_files:
                path = file_entry["path"]
                blob_sha = file_entry.get("sha")
                prev_record = existing_files_map.get(path)

                # Check if file is completely UNCHANGED by blob SHA and embedding compatibility
                if (
                    prev_record is not None
                    and blob_sha
                    and prev_record.get("commit_sha") == blob_sha
                    and prev_record.get("all_compatible") is True
                ):
                    stats["files_unchanged"] += 1
                    stats["chunks_reused"] += prev_record["chunk_count"]
                    stats["embeddings_reused"] += prev_record["chunk_count"]
                    successfully_indexed_files += 1
                    continue

                try:
                    content = await self.github_client.get_file_content(owner, repo_name, path)
                    if not isinstance(content, str) or len(content.strip()) < 10:
                        continue

                    content_hash = self.compute_content_hash(content)

                    # Check if file is UNCHANGED by content hash and embedding compatibility
                    if (
                        prev_record is not None
                        and prev_record.get("file_hash") == content_hash
                        and prev_record.get("all_compatible") is True
                    ):
                        stats["files_unchanged"] += 1
                        stats["chunks_reused"] += prev_record["chunk_count"]
                        stats["embeddings_reused"] += prev_record["chunk_count"]
                        if blob_sha and prev_record.get("commit_sha") != blob_sha:
                            db.query(CodeChunk).filter(
                                CodeChunk.repository_id == repository.id,
                                CodeChunk.source_type == "code",
                                CodeChunk.file_path == path,
                            ).update({"commit_sha": blob_sha}, synchronize_session=False)
                            db.commit()
                        successfully_indexed_files += 1
                        continue

                    # File is NEW or MODIFIED: Chunk content
                    chunks = self.chunker.chunk_file_content(path, content)
                    new_chunks: list[CodeChunk] = []

                    for chunk in chunks:
                        # Check for existing compatible chunk embedding to reuse (strictly validated)
                        candidate_query = db.query(CodeChunk).filter(
                            CodeChunk.repository_id == repository.id,
                            CodeChunk.chunk_hash == chunk.chunk_hash,
                            CodeChunk.embedding.isnot(None),
                            CodeChunk.embedding_provider == active_provider,
                        )
                        if active_dim is not None:
                            candidate_query = candidate_query.filter(CodeChunk.embedding_dim == active_dim)
                        candidate_matches = candidate_query.limit(10).all()

                        existing_matching_chunk = next(
                            (cand for cand in candidate_matches if self.embedding_service.is_compatible_chunk(cand)),
                            None,
                        )

                        if existing_matching_chunk and existing_matching_chunk.embedding:
                            emb = existing_matching_chunk.embedding
                            emb_meta = self.embedding_service.expected_metadata()
                            emb_meta["dim"] = len(emb)
                            stats["embeddings_reused"] += 1
                        else:
                            emb = await self.embedding_service.get_embedding(chunk.content)
                            emb_meta = self.embedding_service.resolve_embedding_metadata(emb)
                            stats["embeddings_created"] += 1

                        new_chunk = CodeChunk(
                            repository_id=repository.id,
                            file_path=chunk.file_path,
                            language=chunk.language,
                            start_line=chunk.start_line,
                            end_line=chunk.end_line,
                            chunk_hash=chunk.chunk_hash,
                            content=chunk.content,
                            commit_sha=blob_sha,
                            embedding=emb,
                            source_type="code",
                            document_id=path,
                            source_url=f"{repository.html_url}/blob/main/{path}" if repository.html_url else None,
                            chunk_metadata={
                                "file_path": path,
                                "size": len(chunk.content),
                                "file_hash": content_hash,
                                "dimension": len(emb),
                                "embedding_representation": emb_meta["representation"],
                                "embedding_version": emb_meta["version"],
                            },
                            file_hash=content_hash,
                            embedding_provider=emb_meta["provider"],
                            embedding_model=emb_meta["model"],
                            embedding_dim=len(emb),
                            embedding_version=emb_meta["version"],
                            indexed_at=datetime.now(timezone.utc),
                        )
                        new_chunks.append(new_chunk)

                    # Atomic staging and replacement inside nested savepoint
                    with db.begin_nested():
                        if prev_record is not None:
                            # Safely delete obsolete chunks for modified file
                            db.query(CodeChunk).filter(
                                CodeChunk.repository_id == repository.id,
                                CodeChunk.source_type == "code",
                                CodeChunk.file_path == path,
                            ).delete(synchronize_session="fetch")
                            db.expire_all()
                            stats["files_modified"] += 1
                        else:
                            stats["files_indexed_new"] += 1

                        db.add_all(new_chunks)
                        enqueue_file_upsert(
                            db,
                            repository_id=repository.id,
                            repo_generation=repo_generation,
                            file_path=path,
                        )

                    db.commit()
                    stats["chunks_created"] += len(new_chunks)
                    successfully_indexed_files += 1

                except Exception as file_err:
                    logger.warning(f"Failed to process file {path} during indexing: {file_err}")
                    db.rollback()

            # 5. Query actual state from database for total file and chunk counts
            actual_chunks = (
                db.query(CodeChunk)
                .filter(
                    CodeChunk.repository_id == repository.id,
                    CodeChunk.source_type == "code",
                )
                .count()
            )
            actual_files = (
                db.query(CodeChunk.file_path)
                .filter(
                    CodeChunk.repository_id == repository.id,
                    CodeChunk.source_type == "code",
                )
                .distinct()
                .count()
            )

            status_rec.total_files = actual_files
            status_rec.indexed_chunks = actual_chunks
            status_rec.last_indexed_at = datetime.now(timezone.utc)

            if successfully_indexed_files > 0 or len(valid_files) == 0:
                status_rec.status = "indexed"
            else:
                status_rec.status = "partially_indexed"

            db.commit()
            db.refresh(status_rec)

            if stats["files_deleted"] or stats["files_modified"] or stats["files_indexed_new"]:
                schedule_outbox_drain()

            logger.info(
                f"Completed incremental indexing for {repository.full_name}: "
                f"{stats['files_unchanged']} unchanged, {stats['files_indexed_new']} new, "
                f"{stats['files_modified']} modified, {stats['files_deleted']} deleted, "
                f"{stats['chunks_reused']} chunks reused, {stats['chunks_created']} chunks created."
            )
            return status_rec

        except Exception as err:
            logger.error(f"Repository indexing failed for {repository.full_name}: {err}")
            status_rec.status = "failed"
            status_rec.error_message = str(err)
            db.commit()
            db.refresh(status_rec)
            return status_rec
