import hashlib
from pathlib import Path
import re
from typing import Any, NamedTuple
import unicodedata

from langchain_text_splitters import Language, RecursiveCharacterTextSplitter
from app.config import settings

EXTENSION_TO_LANGUAGE = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".c": "c",
    ".cpp": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".kt": "kotlin",
    ".sql": "sql",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "markdown",
    ".html": "html",
    ".css": "css",
    ".sh": "bash",
    ".bash": "bash",
}

LANGUAGE_TO_LANGCHAIN = {
    "python": Language.PYTHON,
    "javascript": Language.JS,
    "typescript": Language.TS,
    "go": Language.GO,
    "rust": Language.RUST,
    "java": Language.JAVA,
    "cpp": Language.CPP,
    "c": Language.CPP,
    "csharp": Language.CSHARP,
    "ruby": Language.RUBY,
    "php": Language.PHP,
    "markdown": Language.MARKDOWN,
    "html": Language.HTML,
}


def normalize_content(content: str | None) -> str:
    """Cleans and normalizes content before splitting."""
    if not content:
        return ""
    # Strip null characters
    text = content.replace("\x00", "")
    # Normalize CRLF and CR to LF
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Unicode NFC normalization
    text = unicodedata.normalize("NFC", text)
    # Strip surrounding trailing whitespace
    return text.strip()


class ChunkResult(NamedTuple):
    file_path: str
    language: str
    start_line: int
    end_line: int
    content: str
    chunk_hash: str


class DocumentChunkResult(NamedTuple):
    document_id: str
    source_type: str
    source_url: str | None
    repository_id: int | None
    repository_name: str | None
    file_path: str
    language: str
    start_line: int
    end_line: int
    content: str
    chunk_hash: str
    metadata: dict[str, Any]


class CodeChunker:
    """
    Splits source files and repository documents using LangChain's RecursiveCharacterTextSplitter.
    Preserves line offset awareness, language syntax boundaries, and backwards compatibility.
    """

    def __init__(
        self,
        chunk_size_lines: int | None = None,
        overlap_lines: int | None = None,
        chunk_size: int | None = None,
        chunk_overlap: int | None = None,
    ):
        self.chunk_size_lines = chunk_size_lines
        self.overlap_lines = overlap_lines

        # Character-based settings from config or arguments
        self.chunk_size = chunk_size or settings.CHUNK_SIZE
        self.chunk_overlap = chunk_overlap or settings.CHUNK_OVERLAP

        # Langchain text splitter for general documents
        self.default_splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
            separators=["\n\n", "\n", " ", ""],
            keep_separator=True,
        )

    def detect_language(self, file_path: str) -> str:
        ext = Path(file_path).suffix.lower()
        return EXTENSION_TO_LANGUAGE.get(ext, "text")

    def get_splitter_for_language(self, language: str) -> RecursiveCharacterTextSplitter:
        lc_lang = LANGUAGE_TO_LANGCHAIN.get(language)
        if lc_lang:
            try:
                return RecursiveCharacterTextSplitter.from_language(
                    language=lc_lang,
                    chunk_size=self.chunk_size,
                    chunk_overlap=self.chunk_overlap,
                )
            except Exception:
                pass
        return self.default_splitter

    def chunk_file_content(self, file_path: str, content: str) -> list[ChunkResult]:
        """
        Splits source file content into logical chunks with start_line and end_line.
        If chunk_size_lines is explicitly set (e.g. in legacy tests), respects line counting,
        otherwise uses RecursiveCharacterTextSplitter with line-offset mapping.
        """
        cleaned = normalize_content(content)
        if not cleaned:
            return []

        lines = content.splitlines()
        total_lines = len(lines)
        if total_lines == 0:
            return []

        language = self.detect_language(file_path)

        # Legacy line-based mode if chunk_size_lines was explicitly specified
        if self.chunk_size_lines is not None:
            chunk_size_l = max(10, self.chunk_size_lines)
            overlap_l = min(self.overlap_lines or 10, chunk_size_l // 2)

            if total_lines <= chunk_size_l:
                chunk_text = "\n".join(lines).strip()
                if chunk_text:
                    chunk_hash = hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()
                    return [
                        ChunkResult(
                            file_path=file_path,
                            language=language,
                            start_line=1,
                            end_line=total_lines,
                            content=chunk_text,
                            chunk_hash=chunk_hash,
                        )
                    ]

            step = max(1, chunk_size_l - overlap_l)
            chunks: list[ChunkResult] = []
            idx = 0
            while idx < total_lines:
                end_idx = min(idx + chunk_size_l, total_lines)
                chunk_lines = lines[idx:end_idx]
                chunk_text = "\n".join(chunk_lines).strip()
                if len(chunk_text) >= 15 and any(c.isalnum() for c in chunk_text):
                    chunk_hash = hashlib.sha256(
                        f"{file_path}:{idx + 1}:{end_idx}:{chunk_text}".encode("utf-8")
                    ).hexdigest()
                    chunks.append(
                        ChunkResult(
                            file_path=file_path,
                            language=language,
                            start_line=idx + 1,
                            end_line=end_idx,
                            content=chunk_text,
                            chunk_hash=chunk_hash,
                        )
                    )
                if end_idx >= total_lines:
                    break
                idx += step
            return chunks

        # RecursiveCharacterTextSplitter mode
        splitter = self.get_splitter_for_language(language)
        split_texts = splitter.split_text(cleaned)

        chunks = []
        search_start = 0
        for text_chunk in split_texts:
            chunk_str = text_chunk.strip()
            if not chunk_str or len(chunk_str) < 10:
                continue

            # Calculate line numbers in original content
            pos = content.find(chunk_str[:min(50, len(chunk_str))], search_start)
            if pos == -1:
                pos = search_start
            start_line = content[:pos].count("\n") + 1
            end_line = start_line + chunk_str.count("\n")
            search_start = max(search_start, pos + len(chunk_str) // 2)

            chunk_hash = hashlib.sha256(
                f"{file_path}:{start_line}:{end_line}:{chunk_str}".encode("utf-8")
            ).hexdigest()

            chunks.append(
                ChunkResult(
                    file_path=file_path,
                    language=language,
                    start_line=start_line,
                    end_line=max(start_line, end_line),
                    content=chunk_str,
                    chunk_hash=chunk_hash,
                )
            )

        return chunks

    def chunk_document(
        self,
        document_id: str,
        content: str,
        source_type: str = "documentation",
        source_url: str | None = None,
        repository_id: int | None = None,
        repository_name: str | None = None,
        file_path: str | None = None,
        language: str | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> list[DocumentChunkResult]:
        """
        Splits arbitrary repository text documents (issues, PRs, comments, markdown, READMEs)
        using LangChain's RecursiveCharacterTextSplitter with rich metadata attachment.
        """
        cleaned = normalize_content(content)
        if not cleaned:
            return []

        resolved_file_path = file_path or f"{source_type}_{document_id}"
        resolved_language = language or ("markdown" if resolved_file_path.endswith((".md", ".rst")) else "text")

        splitter = self.get_splitter_for_language(resolved_language)
        split_texts = splitter.split_text(cleaned)

        base_meta = {
            "document_id": str(document_id),
            "source_type": source_type,
            "source_url": source_url,
            "repository_id": repository_id,
            "repository_name": repository_name,
            "file_path": resolved_file_path,
            **(extra_metadata or {}),
        }

        results: list[DocumentChunkResult] = []
        search_start = 0
        seen_hashes = set()

        for chunk_idx, text_chunk in enumerate(split_texts):
            chunk_str = text_chunk.strip()
            if not chunk_str:
                continue

            pos = cleaned.find(chunk_str[:min(50, len(chunk_str))], search_start)
            if pos == -1:
                pos = search_start
            start_line = cleaned[:pos].count("\n") + 1
            end_line = start_line + chunk_str.count("\n")
            search_start = max(search_start, pos + len(chunk_str) // 2)

            chunk_hash = hashlib.sha256(
                f"{repository_id}:{source_type}:{document_id}:{chunk_idx}:{chunk_str}".encode("utf-8")
            ).hexdigest()

            if chunk_hash in seen_hashes:
                continue
            seen_hashes.add(chunk_hash)

            meta = dict(base_meta)
            meta["chunk_index"] = chunk_idx
            meta["start_line"] = start_line
            meta["end_line"] = max(start_line, end_line)

            results.append(
                DocumentChunkResult(
                    document_id=str(document_id),
                    source_type=source_type,
                    source_url=source_url,
                    repository_id=repository_id,
                    repository_name=repository_name,
                    file_path=resolved_file_path,
                    language=resolved_language,
                    start_line=start_line,
                    end_line=max(start_line, end_line),
                    content=chunk_str,
                    chunk_hash=chunk_hash,
                    metadata=meta,
                )
            )

        return results
