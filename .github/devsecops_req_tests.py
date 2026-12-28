#!/usr/bin/env python3
"""Requirements claimed by a test with a `REQ <standard> <id>` tag. The count can only go up
(.github/devsecops_req_floor). A tag does not prove anything by itself."""
import os
import re
import sys
from pathlib import Path

CODE = {".py", ".ts", ".tsx", ".js", ".jsx", ".java", ".kt", ".cs", ".go", ".rb", ".php", ".rs", ".sql"}
SKIP = {"node_modules", ".git", ".devsecops", ".github", "venv", ".venv", "dist", "build"}


def is_test(path: Path) -> bool:
    parts = [p.lower() for p in path.parts]
    return path.suffix in CODE and (any(p in ("tests", "test", "__tests__", "e2e") for p in parts[:-1])
                                    or re.search(r"(^test_|_test$|\.test$|\.spec$)", path.stem.lower()) is not None)


def covered(wanted: list, text: str) -> set:
    """Ids may contain spaces ("Art. 4"), so look for each wanted one; "Art. 4" must not match "Art. 40" or "Art. 4 num. 1"."""
    if "REQ" not in text:  # most files have no tag: do not try hundreds of patterns on them
        return set()
    return {(s, i) for s, i in wanted
            if re.search(rf"\bREQ[ :]+{re.escape(s)} +{re.escape(i)}(?!\w|\.\w| num\.| \()", text)}


def tags(root: Path, wanted: list) -> set:
    found = set()
    for f in (Path(d) / n for d, subs, names in os.walk(root) if not subs.__setitem__(slice(None), [x for x in subs if x not in SKIP]) for n in names):
        rel = f.relative_to(root)
        if f.is_file() and not SKIP & set(rel.parts) and is_test(rel):
            found |= covered(wanted, f.read_text(encoding="utf-8", errors="ignore"))
    return found


def main():
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    wanted = [tuple(x.split(" ", 1)) for x in
              (root / ".github" / "devsecops_requirements.txt").read_text(encoding="utf-8").splitlines() if x]
    found = tags(root, wanted)
    missing = [w for w in wanted if w not in found]
    print(f"{len(wanted) - len(missing)} of {len(wanted)} requirements have a tagged test")
    for standard, rid in missing:
        print(f"  no test: {standard} {rid}")
    floor = int((root / ".github" / "devsecops_req_floor").read_text(encoding="utf-8").strip() or 0)
    if len(wanted) - len(missing) < floor:
        sys.exit(f"requirements with a tagged test fell below the floor ({floor})")


if __name__ == "__main__":
    main()
