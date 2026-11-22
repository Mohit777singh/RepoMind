import json
import sys
sys.path.insert(0, "backend")

from app.services.conversation_service import extract_patch_from_text
from app.agents.issue_solver.patch_validator import validate_unified_diff

with open("scratch/phase_2_5_11_patch_results.json", encoding="utf-8") as f:
    patches = json.load(f)

for p in patches:
    print(f"\n==========================================")
    print(f"Scenario: {p['scenario']}")
    extracted = extract_patch_from_text(p["final_answer"])
    print(f"Extracted patch length: {len(extracted) if extracted else 0}")
    
    # Simulate evidence passed during conversation
    if "Single-file" in p["scenario"] or "Multi-file" in p["scenario"]:
        evidence = [
            {"file_path": "fastapi/exception_handlers.py", "content": "async def request_validation_exception_handler(): pass"},
            {"file_path": "tests/test_allow_inf_nan_in_enforcing.py", "content": "def test_foo(): pass"}
        ]
    else: # Scenario C (Redis sentinel - file not in repo evidence)
        evidence = [
            {"file_path": "fastapi/applications.py", "content": "class FastAPI: pass"}
        ]
        
    val = validate_unified_diff(extracted, evidence=evidence)
    print(f"Validation Result:")
    print(f"  is_valid: {val.is_valid}")
    print(f"  hunk_structure_valid: {val.hunk_structure_valid}")
    print(f"  file_path_valid: {val.file_path_valid}")
    print(f"  syntax_valid: {val.syntax_valid}")
    print(f"  target_files: {val.target_files}")
    print(f"  error_message: {val.error_message}")
