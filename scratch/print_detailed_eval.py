import json

with open("scratch/phase_2_5_11_qa_results.json", encoding="utf-8") as f:
    qa = json.load(f)

for q in qa:
    if q["category_number"] in (9, 10, 11, 12):
        print(f"==================================================")
        print(f"Q{q['category_number']}: {q['category_name']}")
        print(f"Question: {q['question']}")
        print(f"Answer:\n{q['final_answer']}")
        print(f"Citations: {q['citations_count']}")
        for c in q['citations'][:5]:
            print(f"  - {c['file_path']}:{c['start_line']}-{c['end_line']}")

with open("scratch/phase_2_5_11_patch_results.json", encoding="utf-8") as f:
    patches = json.load(f)

for p in patches:
    print(f"==================================================")
    print(f"Scenario: {p['scenario']}")
    print(f"Prompt: {p['prompt']}")
    print(f"Answer:\n{p['final_answer']}")
    print(f"Validation: {p.get('patch_validation')}")
