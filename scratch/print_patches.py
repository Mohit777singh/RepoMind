import json
with open("scratch/phase_2_5_11_patch_results.json", encoding="utf-8") as f:
    patches = json.load(f)

for p in patches:
    print(f"=== {p['scenario']} ===")
    print(p["final_answer"])
    print("=" * 50)
