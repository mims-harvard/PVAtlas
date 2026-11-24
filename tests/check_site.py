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
import subprocess
import sys

DOCS = pathlib.Path(__file__).resolve().parents[1] / "docs"
KEEP = {"id", "title", "organization", "region", "year", "url", "pv"}


def tracked(js: str) -> bool:
    """Every data/ URL the page fetches must be a file git will publish."""
    urls = sorted(set(re.findall(r"fetch\(\s*['\"](data/[^'\"]+)", js)))
    for u in urls:
        r = subprocess.run(["git", "ls-files", "--error-unmatch", f"docs/{u}"],
                           cwd=DOCS.parent, capture_output=True)
        if r.returncode != 0:
            print(f"    docs/{u} is fetched by the page but not tracked by git")
            return False
    return bool(urls)


def main() -> int:
    cat = json.loads((DOCS / "data" / "catalog.json").read_text())
    stats = json.loads((DOCS / "data" / "stats.json").read_text())
    acts_raw = (DOCS / "data" / "actions.json").read_text()
    acts = json.loads(acts_raw)
    yml = (DOCS.parent / "configs" / "actions.yaml").read_text()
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
        # A file can sit in docs/data/, pass every check here, and still 404 on
        # the published site, because .gitignore ignores *.json and only names
        # a few exceptions. That is silent: the page just loses a feature.
        ("every data file the page fetches is tracked by git", tracked(js)),
        ("no endpoint an agent could query",
         not re.search(r"localhost|127\.0\.0\.1|tool_proxy|MCP_BASE", js + html)),
        ("no publisher logo",
         not list((DOCS / "assets").glob("logos*")) and "logos/" not in js + html),
        ("the action space is the nine actions and nothing else",
         len(acts) == 9 and all(set(a) == {"name", "description", "params"} for a in acts)),
        ("no action name the schema file does not declare",
         all(f'name: "{a["name"]}"' in yml for a in acts)),
        ("no runner detail travelled with the schema",
         not re.search(r"localhost|server_url|class_name|timeout|127\.0\.0\.1", acts_raw)),
        ("no record of any kind in the action space",
         not re.search(r"guideline_\d|\bC\d{7}\b|meddra:", acts_raw, re.I)),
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
