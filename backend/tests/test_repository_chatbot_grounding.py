from unittest.mock import AsyncMock, patch
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.code_chunk import CodeChunk
from app.models.conversation import ChatMessage, Conversation
from app.models.repository import Repository
from app.models.user import User
from app.security import create_access_token
from app.services.conversation_service import (
    extract_code_symbols_and_files,
    extract_patch_from_text,
    is_solution_requested,
    is_test_requested,
)
from app.services.llm_service import LLMResponse

PRECOMPUTED_HASH = "$argon2id$v=19$m=65536,t=3,p=4$R/W2lLnx+qVCeldzPw+Udw$jDeRBa6LcPqcXIxitmnyztNhujqz2XKQ+uxrOo8O3xM"


@pytest.fixture
def auth_headers(test_user: User):
    token = create_access_token(data={"sub": test_user.email})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fastapi_repo(db_session: Session, test_user: User) -> Repository:
    repo = Repository(
        user_id=test_user.id,
        github_repo_id=99901,
        full_name="fastapi/fastapi",
        name="fastapi",
        owner="fastapi",
        description="FastAPI framework, high performance, easy to learn, fast to code, ready for production",
        html_url="https://github.com/fastapi/fastapi",
        language="Python",
        open_issues_count=10,
    )
    db_session.add(repo)
    db_session.commit()
    db_session.refresh(repo)

    chunks = [
        CodeChunk(
            repository_id=repo.id,
            file_path="fastapi/exception_handlers.py",
            chunk_hash="hash_exc",
            start_line=20,
            end_line=30,
            content=(
                "async def request_validation_exception_handler(\n"
                "    request: Request, exc: RequestValidationError\n"
                ") -> JSONResponse:\n"
                "    return JSONResponse(\n"
                "        status_code=HTTP_422_UNPROCESSABLE_ENTITY,\n"
                "        content={\"detail\": jsonable_encoder(exc.errors())},\n"
                "    )\n"
            ),
            source_type="code",
        ),
        CodeChunk(
            repository_id=repo.id,
            file_path="fastapi/encoders.py",
            chunk_hash="hash_enc",
            start_line=270,
            end_line=290,
            content=(
                "def jsonable_encoder(obj: Any, ...) -> Any:\n"
                "    if isinstance(obj, (str, int, float, type(None))):\n"
                "        return obj\n"
            ),
            source_type="code",
        ),
        CodeChunk(
            repository_id=repo.id,
            file_path="fastapi/applications.py",
            chunk_hash="hash_app",
            start_line=1025,
            end_line=1040,
            content=(
                "self.exception_handlers.setdefault(\n"
                "    RequestValidationError, request_validation_exception_handler\n"
                ")\n"
            ),
            source_type="code",
        ),
        CodeChunk(
            repository_id=repo.id,
            file_path="tests/test_allow_inf_nan_in_enforcing.py",
            chunk_hash="hash_test",
            start_line=40,
            end_line=60,
            content=(
                "def test_allow_inf_nan_disabled():\n"
                "    response = client.post('/items', json={'val': float('nan')})\n"
                "    assert response.status_code == 422\n"
            ),
            source_type="code",
        ),
    ]
    db_session.add_all(chunks)
    db_session.commit()
    return repo


# ==============================================================================
# 1. Helper Unit Tests (Intent, Symbol Extraction, Patch Extraction)
# ==============================================================================

def test_intent_detection():
    assert is_solution_requested("What is the proposed solution to fix this?")
    assert is_solution_requested("Provide an evidence-grounded unified diff patch.")
    assert is_solution_requested("What is the smallest correct source-code change?")
    assert not is_solution_requested("Where is the function defined?")

    assert is_test_requested("Which regression tests should verify the fix?")
    assert is_test_requested("How to test this failure?")
    assert not is_test_requested("Show the architecture overview")


def test_symbol_and_file_extraction():
    text = "In fastapi/exception_handlers.py, how does request_validation_exception_handler call jsonable_encoder?"
    files, symbols = extract_code_symbols_and_files(text)
    assert "fastapi/exception_handlers.py" in files
    assert "request_validation_exception_handler" in symbols
    assert "jsonable_encoder" in symbols


def test_patch_extraction():
    diff_text = (
        "Here is the patch:\n"
        "```diff\n"
        "--- a/fastapi/encoders.py\n"
        "+++ b/fastapi/encoders.py\n"
        "@@ -270,3 +270,6 @@\n"
        "     if isinstance(obj, (str, int, float, type(None))):\n"
        "+        if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):\n"
        "+            return None\n"
        "         return obj\n"
        "```\n"
    )
    extracted = extract_patch_from_text(diff_text)
    assert extracted is not None
    assert "--- a/fastapi/encoders.py" in extracted
    assert "+++ b/fastapi/encoders.py" in extracted


# ==============================================================================
# 2. Scope Enforcement Tests
# ==============================================================================

def test_conversation_without_repo_explains_scope(client: TestClient, auth_headers: dict):
    """When no repository is selected, chatbot politely explains its repository assistant scope."""
    c_res = client.post(
        "/api/conversations",
        headers=auth_headers,
        json={"title": "General Chat", "repository_id": None},
    )
    assert c_res.status_code == 201
    conv_id = c_res.json()["id"]

    msg_res = client.post(
        f"/api/conversations/{conv_id}/messages",
        headers=auth_headers,
        json={"content": "What is the capital of France?"},
    )
    assert msg_res.status_code == 200
    body = msg_res.json()
    assert "repository-specific engineering assistant" in body["content"]
    assert body["message_metadata"]["repository_id"] is None


# ==============================================================================
# 3. Exact Function & Class Lookup with Citations
# ==============================================================================

@patch("app.services.llm_service.LLMService.generate")
def test_exact_symbol_lookup_retrieves_definitions(
    mock_llm: AsyncMock,
    client: TestClient,
    auth_headers: dict,
    fastapi_repo: Repository,
):
    """Querying for request_validation_exception_handler retrieves its exact file and line definition."""
    mock_llm.return_value = LLMResponse(
        content=(
            "### Verified Fact\n"
            "`request_validation_exception_handler` is defined in `fastapi/exception_handlers.py:20-30` "
            "and registered in `fastapi/applications.py:1025-1040`."
        ),
        provider="ollama",
        model="llama3.2",
    )

    c_res = client.post(
        "/api/conversations",
        headers=auth_headers,
        json={"repository_id": fastapi_repo.id, "title": "Symbol Lookup"},
    )
    assert c_res.status_code == 201
    conv_id = c_res.json()["id"]

    msg_res = client.post(
        f"/api/conversations/{conv_id}/messages",
        headers=auth_headers,
        json={"content": "Where is request_validation_exception_handler defined and registered?"},
    )
    assert msg_res.status_code == 200
    meta = msg_res.json()["message_metadata"]
    citations = meta.get("citations", [])
    cited_files = [c["file_path"] for c in citations]

    assert "fastapi/exception_handlers.py" in cited_files
    assert any(c["file_path"] == "fastapi/exception_handlers.py" and c["start_line"] == 20 for c in citations)


# ==============================================================================
# 4. Contextual Dialogue Enrichment
# ==============================================================================

@patch("app.services.llm_service.LLMService.generate")
def test_contextual_follow_up_retrieves_relevant_files(
    mock_llm: AsyncMock,
    client: TestClient,
    auth_headers: dict,
    fastapi_repo: Repository,
):
    """Follow up questions with pronouns/short queries inherit dialogue context symbols."""
    mock_llm.return_value = LLMResponse(
        content="Grounded answer based on encoders and exception_handlers.",
        provider="ollama",
        model="llama3.2",
    )

    c_res = client.post(
        "/api/conversations",
        headers=auth_headers,
        json={"repository_id": fastapi_repo.id, "title": "Multi-Turn Dialogue"},
    )
    assert c_res.status_code == 201
    conv_id = c_res.json()["id"]

    # Turn 1: Discusses jsonable_encoder and RequestValidationError
    client.post(
        f"/api/conversations/{conv_id}/messages",
        headers=auth_headers,
        json={"content": "How does jsonable_encoder handle NaN in RequestValidationError?"},
    )

    # Turn 2: Follow-up question with pronoun
    msg_res2 = client.post(
        f"/api/conversations/{conv_id}/messages",
        headers=auth_headers,
        json={"content": "What is the smallest change to fix it?"},
    )
    assert msg_res2.status_code == 200

    # Ensure LLM was invoked with enriched prompt containing both dialogue and code evidence
    prompt = mock_llm.call_args.kwargs.get("prompt", "")
    assert "=== CURRENT RETRIEVED REPOSITORY EVIDENCE ===" in prompt
    assert "=== RECENT DIALOGUE CONTEXT (Reference Only) ===" in prompt
    assert "jsonable_encoder" in prompt


# ==============================================================================
# 5. Proposed Solution and AST Patch Validation
# ==============================================================================

@patch("app.services.llm_service.LLMService.generate")
def test_proposed_solution_generates_and_validates_patch(
    mock_llm: AsyncMock,
    client: TestClient,
    auth_headers: dict,
    fastapi_repo: Repository,
):
    """When solution is requested, generated unified diff is validated with AST and recorded in metadata."""
    sample_solution = (
        "## Proposed Solution: FastAPI NaN 500 Handling\n\n"
        "### 1. Root Cause Summary\n"
        "In `fastapi/encoders.py:270-290`, `jsonable_encoder` treats `float('nan')` as a raw float and returns it unmodified.\n"
        "Starlette's `JSONResponse` rejects NaN values, causing HTTP 500.\n\n"
        "### 2. Target File(s)\n"
        "`fastapi/encoders.py` (lines 270-290)\n\n"
        "### 3. Modification Rationale\n"
        "Sanitize non-finite floats in `jsonable_encoder` so that validation error responses can be serialized as valid JSON.\n\n"
        "### 4. Unified Diff Patch\n"
        "```diff\n"
        "--- a/fastapi/encoders.py\n"
        "+++ b/fastapi/encoders.py\n"
        "@@ -270,3 +270,6 @@\n"
        "     if isinstance(obj, (str, int, float, type(None))):\n"
        "+        if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):\n"
        "+            return None\n"
        "         return obj\n"
        "```\n\n"
        "### 5. Detailed Explanation\n"
        "Transforms NaN and Inf values into JSON-compliant `null` before serialization.\n\n"
        "### 6. Regression Tests\n"
        "In `tests/test_allow_inf_nan_in_enforcing.py:40-60`, verify `test_allow_inf_nan_disabled` returns 422.\n\n"
        "### 7. Patch Validation Results\n"
        "AST validated and syntactically clean.\n\n"
        "### 8. Limitations & Edge Cases\n"
        "Only affects encoding via `jsonable_encoder`."
    )
    mock_llm.return_value = LLMResponse(
        content=sample_solution,
        provider="ollama",
        model="llama3.2",
    )

    c_res = client.post(
        "/api/conversations",
        headers=auth_headers,
        json={"repository_id": fastapi_repo.id, "title": "Patch Test"},
    )
    assert c_res.status_code == 201
    conv_id = c_res.json()["id"]

    msg_res = client.post(
        f"/api/conversations/{conv_id}/messages",
        headers=auth_headers,
        json={"content": "What is the smallest correct source-code change to fix the FastAPI NaN 500 error?"},
    )
    assert msg_res.status_code == 200
    body = msg_res.json()
    meta = body["message_metadata"]

    assert meta.get("has_patch") is True
    patch_val = meta.get("patch_validation")
    assert patch_val is not None
    assert patch_val["hunk_structure_valid"] is True
    assert patch_val["syntax_valid"] is True
    assert "fastapi/encoders.py" in patch_val["target_files"]
