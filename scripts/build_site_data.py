#!/usr/bin/env python3
"""Build the data files the PVAtlas site is served from.

What this script may emit, and why only this:

  * Bibliographic rows   title, issuing organization, region, year, link, and
                         our own one-bit pv / clinical label. A list of
                         citations to publicly visible documents. Counting and
                         citing a document is not redistributing it.
  * Aggregate counts     how many guidelines per organization, per region, per
                         year; how many nodes and edges of each type the graph
                         holds. Facts about the corpus, not content from it.

What it must never emit, and why:

  * Section outlines     a complete heading list is a reconstructed table of
                         contents of the original document. This is the real
                         exposure, and it is the thing that is not ours.
  * Descriptions         our own LLM-written summaries are derivative works of
                         text we have no right to adapt.
  * Graph samples        the sampled subgraph carries guideline titles,
                         descriptions and parent section titles inside its node
                         attributes. The schema and its counts are published
                         instead.
  * Publisher logos      several issuers expressly reserve their marks, and a
                         logo beside a document reads as an endorsement we do
                         not have.
  * NCCN, by any route   both the organization label and the source host, since
                         three records carry another label and an nccn.org URL.

The processing code is public; the processed guidelines are not. That line is
what makes this safe without a per-organization licence argument, so the checks
below are assertions: the script writes nothing if any of them fails.
"""
from __future__ import annotations

import argparse
import collections
import json
import pathlib
import re
import sys

# Fields that may reach the site, in the order they are written.
KEEP = ("id", "title", "organization", "region", "year", "url", "pv")

# Fields of the source record that must never be copied, whatever their value.
BANNED_FIELDS = ("description", "keywords", "topic", "specific_disease",
                 "sections", "tree", "text", "body", "summary", "abstract")

CUI = re.compile(r"\bC\d{7}\b")


def load(src: pathlib.Path) -> dict:
    with open(src) as fh:
        return json.load(fh)


def is_nccn(rec: dict) -> bool:
    """NCCN by label or by source host. Three records carry another label and
    an nccn.org URL, so one test alone leaks them."""
    org = str(rec.get("organization") or "")
    url = str(rec.get("pdf_url") or "")
    blob = (org + " " + str(rec.get("title") or "")).upper()
    return "NCCN" in blob or "nccn.org" in url.lower()


def catalog_row(gid: str, rec: dict) -> dict:
    year = str(rec.get("year") or rec.get("publish_date") or "").strip()[:4]
    return {
        "id": gid,
        "title": (rec.get("title") or "").strip(),
        "organization": (rec.get("organization") or "").strip(),
        "region": (rec.get("region_origin") or "").strip(),
        "year": year if year.isdigit() else "",
        "url": (rec.get("pdf_url") or "").strip(),
        "pv": bool(rec.get("is_pv")),
    }


def check(rows: list, measured: dict) -> None:
    """Every check is a read over the rows that are about to be written."""
    bad = [r for r in rows if set(r) != set(KEEP)]
    assert not bad, f"{len(bad)} rows carry a field outside the whitelist"

    blob = json.dumps(rows, ensure_ascii=False)
    for token in ("NCCN", "nccn.org"):
        assert token.lower() not in blob.lower(), f"{token} reached the catalog"
    assert not CUI.search(blob), "a UMLS CUI-shaped value reached the catalog"
    assert "meddra:" not in blob.lower(), "a MedDRA identifier reached the catalog"

    # No row may carry prose. A title is a title; a paragraph is a summary.
    long_titles = [r["id"] for r in rows if len(r["title"]) > 400]
    assert not long_titles, f"{len(long_titles)} titles are long enough to be prose"

    assert measured["guidelines"] >= len(rows), "catalog larger than the corpus"


# The agent's own description of an action is written in labelled blocks --
# WHEN TO USE, COVERS, DO NOT USE FOR, COMPLEMENTARY ROLE, DATE RULE, OUTPUT.
# Splitting on those labels lets the page show them as fields instead of one
# wall of text, without rewriting a word of what the agent is given.
_LABELS = ("WHEN TO USE", "COVERS", "DO NOT USE FOR", "COMPLEMENTARY ROLE",
           "DATE RULE", "OUTPUT")


def split_description(text: str) -> dict:
    """{lead, blocks: [[label, body], ...]} -- nothing added, nothing dropped."""
    lines = (text or "").strip().splitlines()
    lead, blocks, cur = [], [], None
    for ln in lines:
        hit = next((L for L in _LABELS if ln.strip().upper().startswith(L + ":")), None)
        if hit:
            cur = [hit, ln.strip()[len(hit) + 1:].strip()]
            blocks.append(cur)
        elif cur is not None:
            cur[1] = (cur[1] + " " + ln.strip()).strip()
        else:
            lead.append(ln.strip())
    return {"lead": " ".join(x for x in lead if x).strip(),
            "blocks": [[a, b] for a, b in blocks if b]}


def action_space(cfg: pathlib.Path) -> list:
    """The nine actions, as the schema the agent receives."""
    import yaml
    doc = yaml.safe_load(cfg.read_text())
    out = []
    for entry in doc.get("tools", []):
        fn = ((entry.get("tool_schema") or {}).get("function") or {})
        if not fn.get("name"):
            continue
        params = fn.get("parameters") or {}
        required = set(params.get("required") or [])
        out.append({
            "name": fn["name"],
            "description": split_description(fn.get("description", "")),
            "params": [
                {"name": k,
                 "type": v.get("type", ""),
                 "enum": v.get("enum") or [],
                 "required": k in required,
                 "description": v.get("description", "")}
                for k, v in (params.get("properties") or {}).items()
            ],
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--records", required=True, type=pathlib.Path,
                    help="the private guideline record file")
    ap.add_argument("--graph_counts", required=True, type=pathlib.Path,
                    help="node- and relation-type counts of the graph")
    ap.add_argument("--actions", type=pathlib.Path,
                    default=pathlib.Path(__file__).resolve().parents[1] / "configs" / "actions.yaml",
                    help="the action schemas the agent is given")
    ap.add_argument("--out", required=True, type=pathlib.Path,
                    help="directory to write (docs/data of the site)")
    a = ap.parse_args()

    src = load(a.records)
    counts = load(a.graph_counts)

    measured = {
        "guidelines": len(src),
        "organizations": len({(r.get("organization") or "?") for r in src.values()}),
    }

    rows, dropped = [], 0
    for gid, rec in sorted(src.items()):
        if is_nccn(rec):
            dropped += 1
            continue
        row = catalog_row(gid, rec)
        if not row["title"]:
            continue
        rows.append(row)

    check(rows, measured)

    by = lambda f: collections.Counter(r[f] for r in rows if r[f])
    stats = {
        "corpus_as_measured": {
            "guidelines": measured["guidelines"],
            "organizations": measured["organizations"],
            "note": "What the corpus contains, as reported in the paper. "
                    "Counting a document is not redistributing it.",
        },
        "catalog": {
            "guidelines": len(rows),
            "organizations": len(by("organization")),
            "note": "What this site lists: a citation per document. No section "
                    "text, no section outline and no summary of any document "
                    "is published here.",
        },
        "withheld": {
            "records": dropped,
            "reason": "One publisher's text is licensed; its records are "
                      "counted in the corpus and not listed here.",
        },
        # Counted over the corpus, not over the catalogue, because this is the
        # split the paper reports: 556 PV and 3,522 clinical of the 4,078. The
        # catalogue omits one publisher, so counting `rows` here gave 550 and
        # 3,434 and quietly disagreed with the paper by exactly that publisher.
        "pv_guidelines": sum(1 for r in src.values() if r.get("is_pv")),
        "clinical_guidelines": sum(1 for r in src.values() if not r.get("is_pv")),
        "by_organization": dict(by("organization").most_common()),
        # The same organizations split by whether the guideline is a
        # pharmacovigilance one, so the site can draw one stacked bar instead
        # of a bar and a donut that each carry half the story.
        "by_organization_pv": {
            o: [sum(1 for r in rows if r["organization"] == o and r["pv"]),
                sum(1 for r in rows if r["organization"] == o and not r["pv"])]
            for o, _ in by("organization").most_common()},
        "by_region": dict(by("region").most_common()),
        "by_year": dict(sorted(by("year").items())),
        "graph": {
            "nodes": counts.get("kg_nodes"),
            "edges": counts.get("kg_edges"),
            "node_types": counts.get("node_types", {}),
            "relation_types": counts.get("relation_types", {}),
            "note": counts.get("note", ""),
        },
    }

    a.out.mkdir(parents=True, exist_ok=True)
    acts = action_space(a.actions)
    (a.out / "actions.json").write_text(
        json.dumps(acts, ensure_ascii=False, indent=1))
    (a.out / "catalog.json").write_text(
        json.dumps(rows, ensure_ascii=False, separators=(",", ":")))
    (a.out / "stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=1))

    size = sum(p.stat().st_size for p in a.out.glob("*.json"))
    print(f"catalog   {len(rows):,} citations, {len(by('organization'))} organizations")
    print(f"withheld  {dropped} records (licensed publisher)")
    print(f"corpus    {measured['guidelines']:,} guidelines, "
          f"{measured['organizations']} organizations (counted, not listed)")
    print(f"graph     {stats['graph']['nodes']:,} nodes, {stats['graph']['edges']:,} edges, "
          f"{len(stats['graph']['node_types'])} node types")
    print(f"actions   {len(acts)} query actions, from {a.actions}")
    print(f"written   {a.out} ({size/1024:.0f} KB)")
    print("no section outline, no description, no graph sample, no logo")
    return 0


if __name__ == "__main__":
    sys.exit(main())
