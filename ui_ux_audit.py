"""Interface audit driven by ui-ux-audit.json. Run: python ui_ux_audit.py

Counts the patterns in the code that break interface behaviour and compares them
with ui-ux-baseline.json. A number that went up is a failure; one that went down
is a reason to lower the baseline so it cannot rise again.

    python ui_ux_audit.py            check
    python ui_ux_audit.py --write    write the current numbers as the baseline

Nothing to install: the standard library is enough. The patterns are ordinary
regular expressions with lookahead; a check with "multiline": true runs over the
whole text, the rest run line by line.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "ui-ux-audit.json"
BASELINE = ROOT / "ui-ux-baseline.json"


def targets(config: dict, check: dict) -> list[Path]:
    skip = set(check.get("skip", [])) | set(config.get("exclude", []))
    return [ROOT / name for name in config["include"] if name not in skip]


def count(path: Path, pattern: str, multiline: bool) -> int:
    if not path.is_file():
        return 0
    text = path.read_text(encoding="utf-8")
    if multiline:
        return len(re.findall(pattern, text))
    expression = re.compile(pattern)
    return sum(1 for line in text.splitlines() if expression.search(line))


def run() -> dict:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    found = {}
    for key, check in config["checks"].items():
        hits = {}
        for path in targets(config, check):
            n = count(path, check["pattern"], check.get("multiline", False))
            if n:
                hits[path.relative_to(ROOT).as_posix()] = n
        found[key] = hits
    return config, found


def main() -> int:
    config, found = run()
    base = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.is_file() else {}

    if "--write" in sys.argv:
        BASELINE.write_text(json.dumps(found, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
        print(f"Baseline written: {BASELINE.name}")
        return 0

    risen, fallen = [], []
    for key, hits in found.items():
        check = config["checks"][key]
        was = base.get(key, {})
        total, before = sum(hits.values()), sum(was.values())
        mark = "  " if total == before else ("↑ " if total > before else "↓ ")
        print(f"{mark}{key}: {total}" + (f" (was {before})" if total != before else ""))
        if total or before:
            print(f"    behave: {check['behave']}")
        for file, n in sorted(hits.items()):
            print(f"    {file}: {n}" + (f"  (was {was.get(file, 0)})"
                                        if was.get(file, 0) != n else ""))
        for file, n in sorted(hits.items()):
            if n > was.get(file, 0):
                risen.append(f"{key} in {file}: {was.get(file, 0)} → {n}")
        for file, n in sorted(was.items()):
            if n > hits.get(file, 0):
                fallen.append(f"{key} in {file}: {n} → {hits.get(file, 0)}")
        if total > before:
            print(f"    how to fix: {check['fix']}")

    print()
    if risen:
        print("Went up — that is a failure:")
        for line in risen:
            print(f"  {line}")
    if fallen:
        print("Went down — lower the baseline (python ui_ux_audit.py --write):")
        for line in fallen:
            print(f"  {line}")
    if not risen and not fallen:
        print("No change against the baseline.")
    print("\nThe audit finds patterns, not missing states: an empty result"
          "\ndoes not mean the interface is fine.")
    return 1 if risen else 0


if __name__ == "__main__":
    sys.exit(main())
