import json

with open("scratch/phase_2_5_11_qa_results.json", encoding="utf-8") as f:
    qa = json.load(f)

print("=== Q&A Results Summary ===")
for q in qa:
    print(f"Q{q['category_number']} [{q['category_name']}]: Correct={q['is_correct']}, Time={q['elapsed_seconds']}s")
    print(f"   Files: {q['cited_files'][:4]}")
    print(f"   Answer preview: {q['final_answer'][:200].strip()}...\n")

with open("scratch/phase_2_5_11_patch_results.json", encoding="utf-8") as f:
    patches = json.load(f)

print("=== Patch Results Summary ===")
for p in patches:
    print(f"\nScenario: {p['scenario']}")
    print(f"Has Patch: {p['has_patch']}, Elapsed: {p['elapsed_seconds']}s")
    val = p.get('patch_validation')
    if val:
        print(f"Validation: valid={val.get('is_valid')}, syntax={val.get('syntax_valid')}, hunks={val.get('hunk_structure_valid')}, files={val.get('target_files')}, error={val.get('error_message')}")
    print(f"Answer excerpt:\n{p['final_answer'][:300]}...")
