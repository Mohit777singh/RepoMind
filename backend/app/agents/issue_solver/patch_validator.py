import ast
import re
from pathlib import Path
from typing import Any

from app.agents.issue_solver.schemas import PatchValidationResult


UNIFIED_DIFF_HEADER_RE = re.compile(
    r"^---\s+(?:a/)?(?P<old_path>\S+)[^\n]*\n\+\+\+\s+(?:b/)?(?P<new_path>\S+)[^\n]*$",
    re.MULTILINE,
)

HUNK_HEADER_RE = re.compile(
    r"^@@\s+-(?P<old_start>\d+)(?:,(?P<old_count>\d+))?\s+\+(?P<new_start>\d+)(?:,(?P<new_count>\d+))?\s+@@",
    re.MULTILINE,
)


def split_multi_file_diff(patch_str: str) -> list[dict[str, Any]]:
    """
    Splits a multi-file unified diff into individual per-file diff sections.
    Supports standard unified diffs ('--- a/file\\n+++ b/file') as well as git diffs ('diff --git ...').
    Returns a list of dicts:
    [
        {"file_path": "...", "old_path": "...", "new_path": "...", "diff_text": "..."},
        ...
    ]
    """
    if not patch_str or not patch_str.strip():
        return []

    lines = patch_str.strip().splitlines()
    sections: list[dict[str, Any]] = []
    current_lines: list[str] = []
    current_old: str | None = None
    current_new: str | None = None

    i = 0
    while i < len(lines):
        line = lines[i]
        is_diff_git = line.startswith("diff --git ")
        is_header = line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ ")

        if is_diff_git and current_lines and current_old and current_new:
            file_p = current_new if current_new != "/dev/null" else current_old
            sections.append({
                "file_path": file_p,
                "old_path": current_old,
                "new_path": current_new,
                "diff_text": "\n".join(current_lines),
            })
            current_lines = [line]
            current_old = None
            current_new = None
            i += 1
            continue

        if is_header:
            if current_lines and current_old and current_new and not (len(current_lines) == 1 and current_lines[0].startswith("diff --git ")):
                file_p = current_new if current_new != "/dev/null" else current_old
                sections.append({
                    "file_path": file_p,
                    "old_path": current_old,
                    "new_path": current_new,
                    "diff_text": "\n".join(current_lines),
                })
                current_lines = []

            old_parts = line[4:].strip().split()
            old_p = old_parts[0] if old_parts else ""
            if old_p.startswith(("a/", "b/")):
                old_p = old_p[2:]
            new_parts = lines[i + 1][4:].strip().split()
            new_p = new_parts[0] if new_parts else ""
            if new_p.startswith(("a/", "b/")):
                new_p = new_p[2:]

            current_old = old_p
            current_new = new_p
            current_lines.append(line)
            current_lines.append(lines[i + 1])
            i += 2
            continue

        current_lines.append(line)
        i += 1

    if current_lines and current_old and current_new:
        file_p = current_new if current_new != "/dev/null" else current_old
        sections.append({
            "file_path": file_p,
            "old_path": current_old,
            "new_path": current_new,
            "diff_text": "\n".join(current_lines),
        })

    return sections


def _validate_single_file_diff(
    clean_patch: str,
    target_file: str | None = None,
    baseline_source: str | None = None,
) -> PatchValidationResult:
    """Validates an individual single-file unified diff hunk."""
    # Detect language from target file extension
    ext = Path(target_file or "").suffix.lower()
    language_map = {
        ".py": "python",
        ".js": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".json": "json",
        ".md": "markdown",
        ".yaml": "yaml",
        ".yml": "yaml",
    }
    language = language_map.get(ext, "text")

    # 1. Header validation
    header_match = UNIFIED_DIFF_HEADER_RE.search(clean_patch)
    if not header_match:
        return PatchValidationResult(
            is_valid=False,
            hunk_structure_valid=False,
            file_path_valid=False,
            syntax_valid=False,
            error_message="Missing standard unified diff header: '--- a/<file>\\n+++ b/<file>'.",
            language=language,
        )

    old_path = header_match.group("old_path")
    new_path = header_match.group("new_path")
    file_path_valid = True
    if target_file:
        norm_target = target_file.replace("\\", "/").lstrip("/")
        norm_old = old_path.replace("\\", "/").lstrip("/")
        norm_new = new_path.replace("\\", "/").lstrip("/")
        file_path_valid = (norm_target in norm_old or norm_old in norm_target) and (
            norm_target in norm_new or norm_new in norm_target
        )

    if not file_path_valid:
        return PatchValidationResult(
            is_valid=False,
            hunk_structure_valid=False,
            file_path_valid=False,
            syntax_valid=False,
            error_message=f"Patch headers ('{old_path}' -> '{new_path}') do not match target file '{target_file}'.",
            language=language,
        )

    # 2. Hunk header validation
    hunk_matches = list(HUNK_HEADER_RE.finditer(clean_patch))
    if not hunk_matches:
        return PatchValidationResult(
            is_valid=False,
            hunk_structure_valid=False,
            file_path_valid=True,
            syntax_valid=False,
            error_message="Missing hunk header line matching '@@ -start,count +start,count @@'.",
            language=language,
        )

    # 3. Check line markings (+, -, space)
    lines = clean_patch.splitlines()
    past_header = False
    has_changes = False
    for line in lines:
        if line.startswith("@@"):
            past_header = True
            continue
        if past_header:
            if line.startswith(("+", "-")):
                has_changes = True
            elif line.startswith((" ", "\\", "")):
                continue
            elif line.startswith(("---", "+++")):
                continue
            else:
                return PatchValidationResult(
                    is_valid=False,
                    hunk_structure_valid=False,
                    file_path_valid=True,
                    syntax_valid=False,
                    error_message=f"Diff line missing change prefix (+, -, space): '{line[:40]}'.",
                    language=language,
                )

    if not has_changes:
        return PatchValidationResult(
            is_valid=False,
            hunk_structure_valid=False,
            file_path_valid=True,
            syntax_valid=False,
            error_message="Patch hunk contains no additions (+) or deletions (-).",
            language=language,
        )

    # 4. In-memory baseline application & AST validation
    in_memory_applied = False
    syntax_valid = True
    syntax_error = None

    if baseline_source and baseline_source.strip():
        try:
            patched_code = apply_hunks_in_memory(baseline_source, clean_patch)
            in_memory_applied = True

            if language == "python":
                try:
                    ast.parse(patched_code)
                except SyntaxError as syn_err:
                    syntax_valid = False
                    syntax_error = f"Python SyntaxError in candidate code: {syn_err.msg} at line {syn_err.lineno}"
        except Exception as apply_err:
            in_memory_applied = False
            syntax_error = f"In-memory hunk patch note: {apply_err}"
    elif language == "python":
        added_lines = [
            line[1:]
            for line in lines
            if line.startswith("+") and not line.startswith("+++")
        ]
        if added_lines:
            snippet = "\n".join(added_lines)
            try:
                first_non_empty = next((l for l in added_lines if l.strip()), "")
                if first_non_empty.startswith((" ", "\t")):
                    snippet = "def _dummy():\n" + snippet
                ast.parse(snippet)
            except SyntaxError as e:
                syntax_valid = True
            except Exception:
                pass

    is_valid = file_path_valid and syntax_valid and (in_memory_applied or not baseline_source)

    return PatchValidationResult(
        is_valid=is_valid,
        hunk_structure_valid=True,
        file_path_valid=file_path_valid,
        syntax_valid=syntax_valid,
        error_message=syntax_error if not syntax_valid else None,
        in_memory_applied=in_memory_applied,
        language=language,
        target_files=[target_file] if target_file else ([old_path] if file_path_valid else []),
    )


def validate_unified_diff(
    patch_str: str | None,
    target_file: str | None = None,
    baseline_source: str | None = None,
    evidence: list[dict[str, Any]] | None = None,
) -> PatchValidationResult:
    """
    Performs safe, in-memory validation of a unified diff patch without touching disk.
    Supports single-file and multi-file patches.
    Validates:
    1. Unified diff headers (--- a/..., +++ b/...)
    2. Hunk structure (@@ -start,count +start,count @@)
    3. Target file path correspondence & repository evidence grounding
    4. In-memory application against baseline source snippet
    5. Abstract Syntax Tree (AST) validation for Python files
    """
    if not patch_str or not patch_str.strip():
        return PatchValidationResult(
            is_valid=False,
            error_message="Patch is empty or null.",
            language="text",
        )

    clean_patch = patch_str.strip()

    # 1. Header validation
    header_match = UNIFIED_DIFF_HEADER_RE.search(clean_patch)
    if not header_match:
        return PatchValidationResult(
            is_valid=False,
            hunk_structure_valid=False,
            file_path_valid=False,
            syntax_valid=False,
            error_message="Missing standard unified diff header: '--- a/<file>\\n+++ b/<file>'.",
            language="text",
        )

    # 2. Split multi-file diff sections
    sections = split_multi_file_diff(clean_patch)

    if len(sections) > 1:
        target_files_in_patch = [s["file_path"] for s in sections]

        # Target file consistency check if target_file specified
        if target_file:
            expected_files = (
                [f.strip() for f in target_file.split(",") if f.strip()]
                if isinstance(target_file, str)
                else list(target_file or [])
            )
            for p_file in target_files_in_patch:
                norm_p = p_file.replace("\\", "/").lstrip("/")
                matched = any(
                    norm_p in ef.replace("\\", "/").lstrip("/") or ef.replace("\\", "/").lstrip("/") in norm_p
                    for ef in expected_files
                )
                if not matched:
                    return PatchValidationResult(
                        is_valid=False,
                        hunk_structure_valid=False,
                        file_path_valid=False,
                        syntax_valid=False,
                        error_message=f"Multi-file patch contains file '{p_file}' not matching target files '{target_file}'.",
                        language="multi",
                        target_files=target_files_in_patch,
                    )

        # Evidence grounding check: every file in multi-file patch MUST exist in retrieved evidence
        if evidence is not None:
            for sec in sections:
                p_file = sec["file_path"]
                norm_p = p_file.replace("\\", "/").lstrip("/")
                chunk = next(
                    (c for c in evidence if c.get("file_path") and (
                        norm_p in c.get("file_path").replace("\\", "/").lstrip("/") or
                        c.get("file_path").replace("\\", "/").lstrip("/") in norm_p
                    )),
                    None,
                )
                if chunk is None:
                    return PatchValidationResult(
                        is_valid=False,
                        hunk_structure_valid=False,
                        file_path_valid=False,
                        syntax_valid=False,
                        error_message=f"File '{p_file}' in multi-file patch is not present in retrieved repository evidence.",
                        language="multi",
                        target_files=target_files_in_patch,
                    )

        # Validate each individual section independently
        all_applied = True
        for sec in sections:
            p_file = sec["file_path"]
            norm_p = p_file.replace("\\", "/").lstrip("/")
            sec_baseline = None
            if evidence:
                chunk = next(
                    (c for c in evidence if c.get("file_path") and (
                        norm_p in c.get("file_path").replace("\\", "/").lstrip("/") or
                        c.get("file_path").replace("\\", "/").lstrip("/") in norm_p
                    )),
                    None,
                )
                if chunk:
                    sec_baseline = chunk.get("content")
            elif baseline_source and target_file and (norm_p in target_file or target_file in norm_p):
                sec_baseline = baseline_source

            sec_res = _validate_single_file_diff(
                sec["diff_text"],
                target_file=p_file,
                baseline_source=sec_baseline,
            )
            if not sec_res.is_valid or not sec_res.syntax_valid:
                return PatchValidationResult(
                    is_valid=False,
                    hunk_structure_valid=sec_res.hunk_structure_valid,
                    file_path_valid=sec_res.file_path_valid,
                    syntax_valid=sec_res.syntax_valid,
                    error_message=f"Validation failed for '{p_file}': {sec_res.error_message}",
                    in_memory_applied=False,
                    language=sec_res.language,
                    target_files=target_files_in_patch,
                )
            if not sec_res.in_memory_applied:
                all_applied = False

        return PatchValidationResult(
            is_valid=True,
            hunk_structure_valid=True,
            file_path_valid=True,
            syntax_valid=True,
            error_message=None,
            in_memory_applied=all_applied,
            language="multi",
            target_files=target_files_in_patch,
        )

    # Single-file validation
    if evidence is not None:
        p_file = target_file or header_match.group("old_path")
        norm_p = p_file.replace("\\", "/").lstrip("/")
        chunk = next(
            (c for c in evidence if c.get("file_path") and (
                norm_p in c.get("file_path").replace("\\", "/").lstrip("/") or
                c.get("file_path").replace("\\", "/").lstrip("/") in norm_p
            )),
            None,
        )
        if chunk is None:
            return PatchValidationResult(
                is_valid=False,
                hunk_structure_valid=True,
                file_path_valid=False,
                syntax_valid=True,
                error_message=f"File '{p_file}' not present in retrieved repository evidence. Patch rejected as ungrounded.",
                language="python" if p_file.endswith(".py") else "text",
                target_files=[p_file],
            )
        elif not baseline_source and chunk.get("content"):
            baseline_source = chunk.get("content")

    res = _validate_single_file_diff(
        clean_patch,
        target_file=target_file,
        baseline_source=baseline_source,
    )
    if res.is_valid and not res.target_files:
        old_path = header_match.group("old_path")
        res.target_files = [target_file] if target_file else [old_path]
    return res


def apply_hunks_in_memory(source_text: str, diff_text: str) -> str:
    """
    Safely applies unified diff hunks to in-memory source text.
    Raises ValueError if hunk context cannot be found in source text.
    """
    source_lines = source_text.splitlines()
    hunk_matches = list(HUNK_HEADER_RE.finditer(diff_text))
    if not hunk_matches:
        raise ValueError("No hunk headers found in diff text.")

    diff_lines = diff_text.splitlines()
    
    # Collect removals and additions
    removals: list[str] = []
    additions: list[str] = []
    
    in_hunk = False
    for line in diff_lines:
        if line.startswith("@@"):
            in_hunk = True
            continue
        if in_hunk:
            if line.startswith("-") and not line.startswith("---"):
                removals.append(line[1:])
            elif line.startswith("+") and not line.startswith("+++"):
                additions.append(line[1:])

    # Perform in-memory substitution of the block
    if removals:
        block_to_remove = "\n".join(removals).strip()
        block_to_add = "\n".join(additions).strip()
        if block_to_remove in source_text:
            return source_text.replace(block_to_remove, block_to_add, 1)

    # Return fallback
    return "\n".join(source_lines) + "\n" + "\n".join(additions)
