"""
Audit script for environment variables and configuration settings in RepoMind.
"""

import os
from pathlib import Path
import re
import sys

backend_dir = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(backend_dir))

from app.config import settings

def audit_env_variables():
    print("=" * 70)
    print("  RepoMind Environment Variable & Secret Configuration Audit")
    print("=" * 70)

    # 1. Inspect direct os.environ / os.getenv accesses in backend/app
    app_dir = backend_dir / "app"
    pattern = re.compile(r'os\.(?:getenv|environ\.get|environ\[)\s*\(?\s*[\'\"]([A-Za-z0-9_]+)[\'\"]')
    direct_lookups = {}
    
    for root, dirs, files in os.walk(app_dir):
        for f in files:
            if f.endswith(".py"):
                p = Path(root) / f
                content = p.read_text(encoding="utf-8")
                matches = pattern.findall(content)
                for m in matches:
                    direct_lookups.setdefault(m, []).append(str(p.relative_to(app_dir)))

    print("\n[1] Direct os.getenv / os.environ accesses in backend/app:")
    if direct_lookups:
        for var, locations in sorted(direct_lookups.items()):
            print(f"  • {var}: in {', '.join(locations)}")
    else:
        print("  • None! All configuration is centralized through app.config.settings.")

    # 2. Inspect Settings class fields in app.config
    print("\n[2] Centralized Settings Fields in app.config.settings:")
    for field_name, field_info in sorted(settings.model_fields.items()):
        val = getattr(settings, field_name)
        # Redact secrets
        if any(sec in field_name for sec in ["SECRET", "TOKEN", "KEY", "PASSWORD"]):
            display_val = f"<SET (len={len(str(val))})>" if val else "<NOT SET / EMPTY>"
        elif isinstance(val, list):
            display_val = f"list (count={len(val)})"
        else:
            display_val = repr(val)
        print(f"  • {field_name:30} : {display_val}")

    # 3. Check .env and .env.example parity
    root_dir = Path(__file__).resolve().parent.parent
    dotenv_path = root_dir / ".env"
    example_path = root_dir / ".env.example"

    def parse_env_keys(path: Path):
        keys = []
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    keys.append(line.split("=", 1)[0].strip())
        return keys

    env_keys = parse_env_keys(dotenv_path)
    example_keys = parse_env_keys(example_path)

    print("\n[3] .env vs .env.example Key Parity:")
    print(f"  • .env total entries       : {len(env_keys)}")
    print(f"  • .env.example total keys : {len(example_keys)}")

    # Check duplicates in .env
    from collections import Counter
    env_counts = Counter(env_keys)
    duplicates = [k for k, count in env_counts.items() if count > 1]
    print(f"  • Duplicate keys in .env   : {duplicates if duplicates else 'None'}")

    missing_in_example = set(env_keys) - set(example_keys)
    print(f"  • Keys in .env missing from .env.example: {missing_in_example if missing_in_example else 'None'}")

    # 4. Check git ignore status
    gitignore_path = root_dir / ".gitignore"
    if gitignore_path.exists():
        gi_lines = [l.strip() for l in gitignore_path.read_text(encoding="utf-8").splitlines()]
        has_dot_env = any(l == ".env" or l == "*.env" for l in gi_lines)
        print(f"\n[4] .gitignore Protection:")
        print(f"  • .env explicitly ignored in .gitignore: {has_dot_env}")

    # 5. Check Ollama & Gemini Provider configuration
    print(f"\n[5] LLM Configuration:")
    print(f"  • LLM_PRIMARY_PROVIDER           : {settings.LLM_PRIMARY_PROVIDER}")
    print(f"  • LLM_FALLBACK_PROVIDER          : {settings.LLM_FALLBACK_PROVIDER}")
    print(f"  • LLM_EXTERNAL_FALLBACK_ENABLED  : {settings.LLM_EXTERNAL_FALLBACK_ENABLED}")
    print(f"  • OLLAMA_BASE_URL                : {settings.OLLAMA_BASE_URL}")
    print(f"  • OLLAMA_MODEL                   : {settings.OLLAMA_MODEL}")
    print(f"  • GEMINI_API_KEY Configured      : {bool(settings.GEMINI_API_KEY)}")
    print(f"  • GEMINI_MODEL                   : {settings.GEMINI_MODEL}")

if __name__ == "__main__":
    audit_env_variables()
