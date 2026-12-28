#!/usr/bin/env python3
"""Fail a change only for what it adds: compare the scanner candidates before and after. No AI, no dependencies.

  gate_new.py <base candidates.json> <head candidates.json> [--require semgrep,bandit]
A scanner that failed (or a required one that is missing) blocks too: an unchecked change is not a clean change.
Blocks a new secret (medium or worse) and any other new high/critical scanner hit. Existing findings do not block.
"""
import collections
import json
import os
import sys

RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
SECRET_TOOLS = {"builtin-secrets", "gitleaks"}


def key(c):  # no line number: moving code must not look new
    return (c.get("tool"), c.get("rule"), c.get("file"))


def new_blockers(base: list, head: list) -> list:
    # whole-history hits are not comparable between two checkouts; the new commits are checked separately with gitleaks
    base, head = ([c for c in side if not str(c.get("rule")).endswith("(git history)")] for side in (base, head))
    left = collections.Counter(key(c) for c in base)
    out = []
    for c in head:
        if left[key(c)] > 0:
            left[key(c)] -= 1
        elif RANK.get(c.get("severity"), 4) >= (2 if c.get("tool") in SECRET_TOOLS else 3):
            out.append(c)
    return out


def scanner_problems(summary: dict, required: set) -> list:
    """Reads scan-summary.json, written by the kit next to candidates.json."""
    return ([f"{t} failed" for t in summary.get("tools_failed") or {}]
            + (["candidate list truncated"] if summary.get("truncated") else [])
            + [f"{t} is not installed" for t in summary.get("tools_missing") or {} if t in required])


def inside(path: str) -> str:
    """Only files of this checkout or of the runner's temp folder may be read."""
    full = os.path.realpath(path)
    for root in (os.getcwd(), os.environ.get("RUNNER_TEMP") or os.getcwd()):
        if full.startswith(os.path.realpath(root) + os.sep):
            return full
    sys.exit(f"gate_new: path outside the allowed folders: {path}")


def main():
    required = set(sys.argv[4].split(",")) if sys.argv[3:4] == ["--require"] else set()
    paths = [inside(p) for p in sys.argv[1:3]]
    base, head = (json.load(open(p, encoding="utf-8")) for p in paths)
    problems = []
    for side, path in zip(("base", "head"), paths):
        with open(inside(os.path.join(os.path.dirname(path), "scan-summary.json")), encoding="utf-8") as f:
            problems += [f"{side}: {x}" for x in scanner_problems(json.load(f), required)]
    bad = new_blockers(base, head)
    for c in bad:
        print(f"NEW {c.get('severity')} {c.get('tool')} {c.get('rule')} {c.get('file')}:{c.get('line')}")
    print(f"{len(bad)} new blocking findings")
    for x in problems:
        print(f"SCANNER {x}")
    sys.exit(1 if bad or problems else 0)


if __name__ == "__main__":
    main()
