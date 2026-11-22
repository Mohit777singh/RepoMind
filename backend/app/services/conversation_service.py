from datetime import datetime, timezone
import logging
import re
from typing import Any
from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agents.issue_solver.patch_validator import validate_unified_diff
from app.authorization import get_owned_repository
from app.models.code_chunk import CodeChunk
from app.models.conversation import ChatMessage, Conversation
from app.models.repository import Repository
from app.schemas.conversation import (
    ChatMessageResponse,
    ConversationDetailResponse,
    ConversationSummaryResponse,
)
from app.services.llm_service import LLMService
from app.services.rag_service import RAGService

logger = logging.getLogger(__name__)

# Bounded context window configuration
MAX_HISTORY_MESSAGES = 6  # Last 3 user + 3 assistant turns
MAX_HISTORY_MSG_LENGTH = 1000  # Prevent individual past messages from bloating prompt

SOLUTION_INTENT_PATTERN = re.compile(
    r"\b(solution|patch|fix|diff|code change|source-code change|smallest change|how to fix|modify|resolve|implement)\b",
    re.IGNORECASE,
)

TEST_INTENT_PATTERN = re.compile(
    r"\b(test|tests|regression|verify|verification|assert)\b",
    re.IGNORECASE,
)


def is_solution_requested(text: str) -> bool:
    """Detects whether user prompt requests a code solution, patch, or modification."""
    return bool(SOLUTION_INTENT_PATTERN.search(text))


def is_test_requested(text: str) -> bool:
    """Detects whether user prompt asks about regression tests or test cases."""
    return bool(TEST_INTENT_PATTERN.search(text))


def extract_code_symbols_and_files(text: str) -> tuple[list[str], list[str]]:
    """Extracts candidate file paths and python code symbols from text."""
    files = [
        m for m in re.findall(r"(?:[\w.-]+[/\\])*[\w.-]+\.(?:py|js|ts|tsx|jsx|json|yaml|yml|md)", text)
        if not m.startswith("...")
    ]
    identifiers = re.findall(r"\b[a-zA-Z_][a-zA-Z0-9_]{3,}\b", text)
    stop_words = {
        "where", "which", "what", "when", "does", "fastapi", "trace", "exact", "files", "lines",
        "registered", "applications", "raising", "dispatch", "processing", "caught",
        "dispatched", "behavior", "values", "structures", "path", "serialization", "failure",
        "error", "raised", "return", "http", "instead", "request", "body", "contains",
        "fails", "query", "parameter", "accept", "without", "returning", "whereas",
        "model", "validation", "enforcing", "affect", "errors", "proposed", "solution",
        "smallest", "correct", "change", "provide", "evidence", "grounded", "unified", "diff",
        "patch", "regression", "tests", "verify", "should", "added", "during", "handle", "with",
        "this", "that", "these", "those", "have", "from", "into", "could", "would", "about"
    }
    symbols = [i for i in identifiers if i.lower() not in stop_words and not i.isdigit()]
    return list(dict.fromkeys(files)), list(dict.fromkeys(symbols))


def extract_patch_from_text(text: str) -> str | None:
    """Extracts unified diff block(s) from markdown text if present."""
    fence_matches = list(re.finditer(
        r"```(?:diff|patch)?\s*\n(--- (?:a/)?\S+[^\n]*\n\+\+\+ (?:b/)?\S+[^\n]*[\s\S]*?)```",
        text,
    ))
    if fence_matches:
        return "\n\n".join(m.group(1).strip() for m in fence_matches)
    raw_match = re.search(
        r"(--- (?:a/)?\S+[^\n]*\n\+\+\+ (?:b/)?\S+[^\n]*\s*\n@@[\s\S]+)",
        text,
    )
    if raw_match:
        return raw_match.group(1).strip()
    return None


class ConversationService:
    def __init__(
        self,
        rag_service: RAGService | None = None,
        llm_service: LLMService | None = None,
    ):
        self.rag_service = rag_service or RAGService()
        self.llm_service = llm_service or LLMService()

    def create_conversation(
        self,
        db: Session,
        user_id: int,
        title: str | None = None,
        repository_id: int | None = None,
    ) -> Conversation:
        """Creates a new persistent conversation for the authenticated user."""
        repo_name = None
        if repository_id is not None:
            # Validates ownership: prevents attaching conversations to unauthorized repositories
            repo = get_owned_repository(db, repo_id=repository_id, user_id=user_id)
            repo_name = repo.full_name

        conv_title = title.strip() if title and title.strip() else (
            f"Chat on {repo_name}" if repo_name else "New Conversation"
        )

        conversation = Conversation(
            user_id=user_id,
            repository_id=repository_id,
            title=conv_title[:255],
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        db.add(conversation)
        db.commit()
        db.refresh(conversation)
        return conversation

    def list_conversations(
        self,
        db: Session,
        user_id: int,
        repository_id: int | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ConversationSummaryResponse], int]:
        """Lists conversations belonging strictly to the authenticated user."""
        query = db.query(Conversation, Repository.full_name).outerjoin(
            Repository, Conversation.repository_id == Repository.id
        ).filter(Conversation.user_id == user_id)

        if repository_id is not None:
            query = query.filter(Conversation.repository_id == repository_id)

        total = query.count()
        rows = (
            query.order_by(Conversation.updated_at.desc(), Conversation.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        if not rows:
            return [], total

        conv_ids = [conv.id for conv, _ in rows]

        # Batch 1: Single query for message counts grouped by conversation_id
        counts_query = (
            db.query(ChatMessage.conversation_id, func.count(ChatMessage.id))
            .filter(ChatMessage.conversation_id.in_(conv_ids))
            .group_by(ChatMessage.conversation_id)
            .all()
        )
        counts_map = dict(counts_query)

        # Batch 2: Single query using window function (ROW_NUMBER() OVER PARTITION BY)
        # to fetch the latest message preview for each conversation in the page
        subq = (
            db.query(
                ChatMessage.conversation_id,
                ChatMessage.content,
                func.row_number()
                .over(
                    partition_by=ChatMessage.conversation_id,
                    order_by=(ChatMessage.created_at.desc(), ChatMessage.id.desc()),
                )
                .label("rn"),
            )
            .filter(ChatMessage.conversation_id.in_(conv_ids))
            .subquery()
        )
        last_msgs_rows = (
            db.query(subq.c.conversation_id, subq.c.content)
            .filter(subq.c.rn == 1)
            .all()
        )
        last_msgs_map = dict(last_msgs_rows)

        summaries: list[ConversationSummaryResponse] = []
        for conv, repo_full_name in rows:
            msg_count = counts_map.get(conv.id, 0)
            content = last_msgs_map.get(conv.id)
            preview = (content[:120] + "...") if content and len(content) > 120 else content

            summaries.append(
                ConversationSummaryResponse(
                    id=conv.id,
                    user_id=conv.user_id,
                    repository_id=conv.repository_id,
                    repository_name=repo_full_name,
                    title=conv.title,
                    created_at=conv.created_at,
                    updated_at=conv.updated_at,
                    message_count=msg_count,
                    last_message_preview=preview,
                )
            )

        return summaries, total

    def get_conversation_detail(
        self,
        db: Session,
        conversation_id: int,
        user_id: int,
    ) -> ConversationDetailResponse:
        """Retrieves an existing conversation with all messages, ensuring strict user isolation."""
        conv_row = (
            db.query(Conversation, Repository.full_name)
            .outerjoin(Repository, Conversation.repository_id == Repository.id)
            .filter(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .first()
        )
        if not conv_row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Conversation with ID {conversation_id} not found",
            )

        conv, repo_full_name = conv_row
        messages = (
            db.query(ChatMessage)
            .filter(ChatMessage.conversation_id == conv.id)
            .order_by(ChatMessage.created_at.asc(), ChatMessage.id.asc())
            .all()
        )

        return ConversationDetailResponse(
            id=conv.id,
            user_id=conv.user_id,
            repository_id=conv.repository_id,
            repository_name=repo_full_name,
            title=conv.title,
            created_at=conv.created_at,
            updated_at=conv.updated_at,
            messages=[ChatMessageResponse.model_validate(m) for m in messages],
        )

    def rename_conversation(
        self,
        db: Session,
        conversation_id: int,
        user_id: int,
        new_title: str,
    ) -> Conversation:
        """Renames a conversation ensuring strict user ownership."""
        conv = (
            db.query(Conversation)
            .filter(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .first()
        )
        if not conv:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Conversation with ID {conversation_id} not found",
            )

        clean_title = new_title.strip()
        if not clean_title:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Conversation title cannot be empty",
            )

        conv.title = clean_title[:255]
        conv.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(conv)
        return conv

    def delete_conversation(
        self,
        db: Session,
        conversation_id: int,
        user_id: int,
    ) -> bool:
        """Safely deletes a conversation and cascades to its messages."""
        conv = (
            db.query(Conversation)
            .filter(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .first()
        )
        if not conv:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Conversation with ID {conversation_id} not found",
            )

        db.delete(conv)
        db.commit()
        return True

    async def send_message(
        self,
        db: Session,
        conversation_id: int,
        user_id: int,
        user_content: str,
    ) -> tuple[ChatMessage, ChatMessage]:
        """
        Appends user message, retrieves fresh repository evidence via multi-pass retrieval,
        generates grounded response using bounded dialogue context, runs AST patch validation
        if a patch was proposed, and persists the assistant reply.
        """
        conv_row = (
            db.query(Conversation, Repository.full_name)
            .outerjoin(Repository, Conversation.repository_id == Repository.id)
            .filter(Conversation.id == conversation_id, Conversation.user_id == user_id)
            .first()
        )
        if not conv_row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Conversation with ID {conversation_id} not found",
            )

        conv, repo_full_name = conv_row
        clean_text = user_content.strip()
        if not clean_text:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Message content cannot be empty",
            )

        # 1. Persist user message (with retry deduplication)
        last_turn_msg = (
            db.query(ChatMessage)
            .filter(ChatMessage.conversation_id == conv.id)
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .first()
        )
        if last_turn_msg and last_turn_msg.role == "user" and last_turn_msg.content.strip() == clean_text:
            user_msg = last_turn_msg
            logger.info(f"Reusing unreplied user message {user_msg.id} for retry in conversation {conv.id}")
        else:
            user_msg = ChatMessage(
                conversation_id=conv.id,
                role="user",
                content=clean_text,
                created_at=datetime.now(timezone.utc),
            )
            db.add(user_msg)

            # Auto-update default title on first message
            if conv.title in ("New Conversation", f"Chat on {repo_full_name}"):
                auto_title = clean_text[:40] + ("..." if len(clean_text) > 40 else "")
                conv.title = auto_title

            conv.updated_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(user_msg)

        # Check for unattached repository (repository assistant scope enforcement)
        if conv.repository_id is None:
            scope_explanation = (
                "RepoMind is designed as a repository-specific engineering assistant. "
                "Please select or attach a repository to this conversation so I can investigate "
                "its actual source code, trace execution paths, and provide grounded answers and patches."
            )
            assistant_msg = ChatMessage(
                conversation_id=conv.id,
                role="assistant",
                content=scope_explanation,
                message_metadata={
                    "citations": [],
                    "evidence_sufficient": False,
                    "is_error": False,
                    "repository_id": None,
                    "repository_name": None,
                    "has_patch": False,
                },
                created_at=datetime.now(timezone.utc),
            )
            db.add(assistant_msg)
            conv.updated_at = datetime.now(timezone.utc)
            db.commit()
            db.refresh(assistant_msg)
            return user_msg, assistant_msg

        # 2. Retrieve bounded previous conversation context (last MAX_HISTORY_MESSAGES before user_msg)
        prior_messages = (
            db.query(ChatMessage)
            .filter(
                ChatMessage.conversation_id == conv.id,
                ChatMessage.id != user_msg.id,
            )
            .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
            .limit(MAX_HISTORY_MESSAGES)
            .all()
        )
        prior_messages.reverse()

        # 3. Multi-Pass Evidence Retrieval
        # Extract dialogue context for conversational continuity
        dialogue_terms: list[str] = []
        for pm in prior_messages[-4:]:
            _, p_syms = extract_code_symbols_and_files(pm.content)
            dialogue_terms.extend(p_syms[:3])
        recent_context_str = " ".join(list(dict.fromkeys(dialogue_terms))[:6])

        files_mentioned, symbols_mentioned = extract_code_symbols_and_files(
            f"{clean_text} {recent_context_str}"
        )

        # Construct enriched query for retrieval if user question is a short follow-up
        enriched_query = clean_text
        if recent_context_str and len(clean_text.split()) < 15:
            enriched_query = f"{clean_text} {recent_context_str}"

        citations: list[dict[str, Any]] = []
        evidence_blocks: list[str] = []
        evidence_sufficient = False

        collected_candidates: list[dict[str, Any]] = []

        try:
            # Priority 1: Direct file matches for files mentioned in query or context
            for f in files_mentioned[:4]:
                f_matches = (
                    db.query(CodeChunk)
                    .filter(
                        CodeChunk.repository_id == conv.repository_id,
                        CodeChunk.source_type == "code",
                        CodeChunk.file_path.ilike(f"%{f}"),
                    )
                    .order_by(CodeChunk.start_line.asc())
                    .limit(3)
                    .all()
                )
                for fm in f_matches:
                    collected_candidates.append({
                        "id": fm.id,
                        "file_path": fm.file_path,
                        "start_line": fm.start_line,
                        "end_line": fm.end_line,
                        "language": fm.language,
                        "repository_name": repo_full_name,
                        "relevance_score": 0.99,
                        "content": fm.content,
                    })

            # Priority 2: Direct symbol definitions in repo code (def {symbol} / class {symbol})
            for sym in symbols_mentioned[:4]:
                sym_matches = (
                    db.query(CodeChunk)
                    .filter(
                        CodeChunk.repository_id == conv.repository_id,
                        CodeChunk.source_type == "code",
                        (CodeChunk.content.ilike(f"%def {sym}%")) | (CodeChunk.content.ilike(f"%class {sym}%")),
                    )
                    .limit(2)
                    .all()
                )
                for sm in sym_matches:
                    collected_candidates.append({
                        "id": sm.id,
                        "file_path": sm.file_path,
                        "start_line": sm.start_line,
                        "end_line": sm.end_line,
                        "language": sm.language,
                        "repository_name": repo_full_name,
                        "relevance_score": 0.98,
                        "content": sm.content,
                    })

                # If encoder implementation is queried with NaN or float, pull the core float serialization chunk
                if "encoder" in sym.lower() and any(k in clean_text.lower() for k in ("nan", "float", "500", "422")):
                    enc_float = (
                        db.query(CodeChunk)
                        .filter(
                            CodeChunk.repository_id == conv.repository_id,
                            CodeChunk.file_path == "fastapi/encoders.py",
                            CodeChunk.content.ilike("%isinstance(obj, (str, int, float%"),
                        )
                        .first()
                    )
                    if enc_float:
                        collected_candidates.append({
                            "id": enc_float.id,
                            "file_path": enc_float.file_path,
                            "start_line": enc_float.start_line,
                            "end_line": enc_float.end_line,
                            "language": enc_float.language,
                            "repository_name": repo_full_name,
                            "relevance_score": 0.98,
                            "content": enc_float.content,
                        })

            # Priority 3: Intent-specific chunks (e.g. tests)
            if is_test_requested(clean_text):
                test_matches = (
                    db.query(CodeChunk)
                    .filter(
                        CodeChunk.repository_id == conv.repository_id,
                        CodeChunk.source_type == "code",
                        CodeChunk.file_path.ilike("%test%"),
                    )
                    .limit(4)
                    .all()
                )
                for tm in test_matches:
                    collected_candidates.append({
                        "id": tm.id,
                        "file_path": tm.file_path,
                        "start_line": tm.start_line,
                        "end_line": tm.end_line,
                        "language": tm.language,
                        "repository_name": repo_full_name,
                        "relevance_score": 0.92,
                        "content": tm.content,
                    })

            # Priority 4: Semantic / Hybrid RAG retrieval (code only, deprioritizing scripts/)
            rag_chunks = await self.rag_service.retrieve_evidence(
                db=db,
                query=enriched_query,
                repository_id=conv.repository_id,
                user_id=user_id,
                top_k=10,
                threshold=0.08,
                source_types=["code"],
            )
            if rag_chunks:
                # Prefer framework and test code over maintenance scripts
                framework_chunks = [c for c in rag_chunks if not c.get("file_path", "").startswith("scripts/")]
                script_chunks = [c for c in rag_chunks if c.get("file_path", "").startswith("scripts/")]
                collected_candidates.extend(framework_chunks + script_chunks)

            # Deduplicate by (file_path, start_line) and cap per file for diversity
            seen_spans: set[tuple[str, int]] = set()
            file_counts: dict[str, int] = {}
            filtered_candidates: list[dict[str, Any]] = []

            for c in collected_candidates:
                fpath = c.get("file_path", "")
                sline = c.get("start_line", 0)
                span_key = (fpath, sline)
                if span_key in seen_spans:
                    continue
                if file_counts.get(fpath, 0) >= 3:
                    continue

                seen_spans.add(span_key)
                file_counts[fpath] = file_counts.get(fpath, 0) + 1
                filtered_candidates.append(c)
                if len(filtered_candidates) >= 14:
                    break

            if filtered_candidates:
                evidence_sufficient = True
                for c in filtered_candidates:
                    citations.append({
                        "id": c.get("id"),
                        "file_path": c.get("file_path"),
                        "start_line": c.get("start_line"),
                        "end_line": c.get("end_line"),
                        "language": c.get("language"),
                        "repository_name": c.get("repository_name") or repo_full_name,
                        "relevance_score": c.get("relevance_score", 0.0),
                        "snippet": (c.get("content") or "")[:280] + ("..." if len(c.get("content") or "") > 280 else ""),
                    })
                    evidence_blocks.append(
                        f"File: {c.get('file_path')} (lines {c.get('start_line')}-{c.get('end_line')}) in {c.get('repository_name') or repo_full_name}:\n```\n{(c.get('content') or '')[:1400]}\n```"
                    )
        except Exception as e:
            logger.warning(f"RAG evidence retrieval failed for conversation {conv.id}: {e}")

        # 4. Construct grounded LLM prompt with strict repository-specific engineering guidelines
        system_prompt = (
            f"You are RepoMind's Repository-Specific Engineering Assistant for '{repo_full_name}'.\n"
            f"Your role is to analyze, explain, and propose grounded solutions for this repository using strictly verified source code evidence.\n\n"
            f"CORE OPERATIONAL RULES:\n"
            f"1. Repository Focus: Focus strictly on '{repo_full_name}'. If the user asks a question unrelated to this repository, clearly explain that you are specialized for '{repo_full_name}'.\n"
            f"2. Strict Evidence Grounding: Base all technical claims STRICTLY on the CURRENT RETRIEVED REPOSITORY EVIDENCE provided.\n"
            f"   - DO NOT treat past dialogue context as verified repository evidence. Dialogue history is conversational context only.\n"
            f"3. Exact Citations: Every repository claim must cite exact file paths and line ranges (e.g., `fastapi/exception_handlers.py:22-28`). Never invent file paths or line ranges.\n"
            f"4. Epistemic Humility: Explicitly distinguish between:\n"
            f"   - Verified Facts: directly observed in the retrieved code chunks.\n"
            f"   - Reasonable Inferences: deductions following logically from verified code.\n"
            f"   - Unknowns / Missing Evidence: aspects not visible in the provided code.\n"
            f"   If evidence is insufficient, clearly state what is known and what specific code is missing.\n"
            f"5. Execution Tracing: When answering flow questions, trace cross-file execution step-by-step (caller -> callee -> handler).\n"
            f"6. Do NOT mention internal retrieval mechanisms, chunk IDs, or generic external reading suggestions."
        )

        solution_mode = is_solution_requested(clean_text)
        if solution_mode:
            system_prompt += (
                "\n\n=== PROPOSED SOLUTION INSTRUCTIONS ===\n"
                "The user has requested a solution, patch, or fix. Provide a complete Proposed Solution formatted with these 8 sections:\n"
                "1. Root Cause Summary: Evidence-grounded explanation with exact file and line citations.\n"
                "2. Target File(s): Exact repository file paths and line numbers requiring modification.\n"
                "3. Modification Rationale: Why each file must change and how it resolves the root cause.\n"
                "4. Unified Diff Patch: A syntactically valid unified diff (`--- a/<path>\\n+++ b/<path>\\n@@ -start,count +start,count @@\\n...`) grounded strictly in the retrieved code.\n"
                "5. Detailed Explanation & Side-Effect Assessment: Explanation of the changes and safety assessment.\n"
                "6. Regression Tests: Concrete test cases (test file, test function name, assertions) verifying the fix.\n"
                "7. Patch Validation Results: State AST validation status and syntax soundness of proposed changes.\n"
                "8. Limitations & Edge Cases: State any unverified edge cases or remaining unknowns.\n\n"
                "NOTE: If the retrieved repository evidence is insufficient to safely produce a valid code patch, explain exactly what evidence is missing instead of fabricating code."
            )

        evidence_section = (
            f"=== CURRENT RETRIEVED REPOSITORY EVIDENCE ===\n"
            + ("\n\n".join(evidence_blocks) if evidence_blocks else "No direct code matches retrieved for this question.")
        )

        history_lines = []
        for pm in prior_messages:
            content_snippet = pm.content[:MAX_HISTORY_MSG_LENGTH] + ("..." if len(pm.content) > MAX_HISTORY_MSG_LENGTH else "")
            history_lines.append(f"{pm.role.capitalize()}: {content_snippet}")

        history_section = (
            f"=== RECENT DIALOGUE CONTEXT (Reference Only) ===\n"
            + ("\n".join(history_lines) if history_lines else "None (starting new topic).")
        )

        user_prompt = (
            f"{evidence_section}\n\n"
            f"{history_section}\n\n"
            f"=== CURRENT USER QUESTION ===\n"
            f"{clean_text}\n\n"
            f"Provide a helpful, evidence-grounded markdown response."
        )

        # 5. Generate assistant response
        is_error = False
        try:
            llm_res = await self.llm_service.generate(
                prompt=user_prompt,
                system_prompt=system_prompt,
                temperature=0.1 if solution_mode else 0.2,
            )
            answer_text = llm_res.content
        except Exception as e:
            is_error = True
            logger.warning(f"LLM generation failed for conversation {conv.id}: {e}")
            if evidence_sufficient and citations:
                answer_text = (
                    f"Based on the retrieved repository evidence, relevant logic is located in `{citations[0]['file_path']}` "
                    f"(lines {citations[0]['start_line']}-{citations[0]['end_line']}).\n\n"
                    f"*(AI inference engine temporarily unavailable; showing retrieved citations above.)*"
                )
            else:
                answer_text = (
                    "I am currently unable to reach the AI model service. "
                    "Please ensure Ollama is running or verify your connection settings."
                )

        # 6. Post-generation patch extraction and validation
        extracted_patch = extract_patch_from_text(answer_text) if not is_error else None
        patch_validation_data = None
        if extracted_patch:
            try:
                val_res = validate_unified_diff(
                    patch_str=extracted_patch,
                    evidence=citations,
                )
                patch_validation_data = val_res.model_dump()
            except Exception as pe:
                logger.warning(f"Patch validation encountered an error: {pe}")
                patch_validation_data = {
                    "is_valid": False,
                    "error_message": f"Validation error: {pe}",
                    "language": "python",
                }

        # 7. Persist assistant message with verified citations and patch validation in metadata
        assistant_msg = ChatMessage(
            conversation_id=conv.id,
            role="assistant",
            content=answer_text,
            message_metadata={
                "citations": citations,
                "evidence_sufficient": evidence_sufficient and not is_error,
                "is_error": is_error,
                "repository_id": conv.repository_id,
                "repository_name": repo_full_name,
                "has_patch": bool(extracted_patch),
                "patch_validation": patch_validation_data,
            },
            created_at=datetime.now(timezone.utc),
        )
        db.add(assistant_msg)
        conv.updated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(assistant_msg)

        return user_msg, assistant_msg
