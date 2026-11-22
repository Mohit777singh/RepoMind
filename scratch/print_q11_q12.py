import json
with open("scratch/phase_2_5_11_qa_results.json", encoding="utf-8") as f:
    qa = json.load(f)

for q in qa:
    if q["category_number"] in (11, 12):
        print(f"=== Q{q['category_number']}: {q['category_name']} ===")
        print(q["final_answer"])
        print("-" * 50)
