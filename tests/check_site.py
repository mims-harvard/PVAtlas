#!/usr/bin/env python3
"""The site must not publish the processed corpus. This re-reads what is in
docs/ and fails if any of it got in.

The rule is one line -- the processing code is public, the processed
guidelines are not -- and every check below is that line applied to the bytes
that would be served. It runs over docs/, not over the builder, so a hand edit
or a stale rebuild is caught the same way a bad filter would be.
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

DOCS = pathlib.Path(__file__).resolve().parents[1] / "docs"
KEEP = {"id", "title", "organization", "region", "year", "url", "pv"}


def main() -> int:
    cat = json.loads((DOCS / "data" / "catalog.json").read_text())
    stats = json.loads((DOCS / "data" / "stats.json").read_text())
    blob = (DOCS / "data" / "catalog.json").read_text() + (DOCS / "data" / "stats.json").read_text()
    js = "".join(f.read_text() for f in sorted((DOCS / "assets").glob("*.js")))
    html = (DOCS / "index.html").read_text()

    checks = [
        ("rows carry the whitelist fields only",
         all(set(r) == KEEP for r in cat)),
        ("the withheld publisher is absent, by label and by host",
         "nccn" not in blob.lower()),
        ("no UMLS CUI", not re.search(r"\bC\d{7}\b", blob)),
        ("no MedDRA identifier", "meddra:" not in blob.lower()),
        ("no summary of any document", '"description"' not in blob),
        ("no section outline", '"tree"' not in blob and '"sections"' not in blob),
        ("no node of the graph sample", '"attrs"' not in blob),
        ("no title long enough to be prose",
         max((len(r["title"]) for r in cat), default=0) <= 400),
        ("the page fetches its own data files and nothing else",
         all(u.startswith("data/") for u in re.findall(r"fetch\(\s*['\"]([^'\"]+)", js))),
        ("no endpoint an agent could query",
         not re.search(r"localhost|127\.0\.0\.1|tool_proxy|MCP_BASE", js + html)),
        ("no publisher logo",
         not list((DOCS / "assets").glob("logos*")) and "logos/" not in js + html),
        ("the corpus and the catalogue are both stated, and differ",
         stats["corpus_as_measured"]["guidelines"] > stats["catalog"]["guidelines"] == len(cat)),
    ]

    width = max(len(name) for name, _ in checks) + 2
    bad = 0
    for name, ok in checks:
        print(f"  {name:<{width}} {'ok' if ok else 'FAIL'}")
        bad += not ok
    size = sum(p.stat().st_size for p in DOCS.rglob("*") if p.is_file()) / 1048576
    print(f"\n{len(cat):,} citations, {size:.1f} MB served")
    if bad:
        print(f"{bad} check(s) failed: the site would publish processed corpus content")
        return 1
    print("the site publishes citations and counts, and nothing of any document")
    return 0


if __name__ == "__main__":
    sys.exit(main())
