#!/usr/bin/env python
"""Derive the region and organization values a query may use, from the index.

Writing the enum by hand does not survive contact with the corpus. One
hand-written list of 34 region tokens had 27 with no document behind them and
was missing all five WHO tokens, which between them cover 106 guidelines. That
matters because asking for a region that does not exist fails silently: the
region filter matches nothing, falls back to the global guidelines alone, and
the agent is handed ICH and WHO text while believing it has the rules of the
country in question.

So the values come from the index itself, and the canonicalization is the same
classmethod the retriever filters with -- imported, not copied -- so the enum a
action exposes and the filter the server applies cannot drift apart.

Writes a JSON inventory: counts per region token, per organization and per
scope, the tokens the canonicalizer knows that have no document behind them,
and the region keys in the index that canonicalize to nothing. The last two are
the ones worth reading; both are silent failures otherwise.

    python -m pvatlas.actions.region_inventory --index-dir "$PVATLAS_INDEX_DIR"
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import pickle
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index-dir", default=os.environ.get("PVATLAS_INDEX_DIR", ""),
                    help="directory holding metadata_index.pkl and the guideline "
                         "type index")
    ap.add_argument("--out", default="region_inventory.json")
    ap.add_argument("--type-index", default="",
                    help="guideline type index to use; the curated one is "
                         "preferred when present")
    args = ap.parse_args()
    if not args.index_dir:
        raise SystemExit("set --index-dir or PVATLAS_INDEX_DIR")
    d = Path(args.index_dir)

    from ..retrieval.search import PVAtlasRetriever as R
    canon = R._canonicalize_region           # the retriever's own, not a copy

    meta = pickle.loads((d / "metadata_index.pkl").read_bytes())

    # Prefer the curated split of PV against clinical guidelines. In the
    # uncurated index 41% of the PV set are clinical guidelines misfiled, and
    # an organization enum computed from it puts NICE first with 186 PV
    # guidelines where the true count is 1.
    type_index = Path(args.type_index) if args.type_index else None
    if type_index is None:
        curated = d / "guideline_type_index_curated.pkl"
        type_index = curated if curated.exists() else d / "guideline_type_index.pkl"
    print(f"[type index] {type_index.name}")
    gt = pickle.loads(type_index.read_bytes())
    pv = set(gt["pv_guideline_ids"])
    clinical = set(gt["clinical_guideline_ids"])

    tokens: dict = collections.defaultdict(lambda: [set(), set()])
    unmapped = []
    for key, gids in meta["by_region"].items():
        ids = set(gids)
        canon_tokens = canon(key)
        if not canon_tokens:
            unmapped.append([str(key), len(gids)])
        for t in canon_tokens:
            tokens[t][0].update(ids & pv)
            tokens[t][1].update(ids & clinical)

    org = {k: [len(set(v) & pv), len(set(v) & clinical)]
           for k, v in meta["by_organization"].items()}
    all_canon = sorted({t for t, _ in R._REGION_CANON_PHRASES}
                       | {t for t, _ in R._REGION_CANON_WORDS})

    out = {
        "region_pv": {t: len(a) for t, (a, _b) in tokens.items()},
        "region_clinical": {t: len(b) for t, (_a, b) in tokens.items()},
        "org_pv": {k: v[0] for k, v in org.items()},
        "org_clinical": {k: v[1] for k, v in org.items()},
        "scopes": {k: len(v) for k, v in meta["by_scope"].items()},
        "n_pv": len(pv),
        "n_clinical": len(clinical),
        "n_diseases": len(meta["by_disease"]),
        "years": {k: len(v) for k, v in sorted(meta["by_year"].items())},
        # Tokens the canonicalizer accepts that no document carries. On the
        # record here, and kept OUT of any action enum.
        "zero_doc_tokens": [t for t in all_canon if t not in tokens],
        "all_canon_tokens": all_canon,
        "unmapped_region_keys": unmapped,
        "_source": f"{d}/metadata_index.pkl + {type_index.name}, canonicalized "
                   f"by the retriever's _canonicalize_region",
    }
    Path(args.out).write_text(json.dumps(out, indent=1, ensure_ascii=False))

    print(f"wrote {args.out}")
    print(f"  {len(pv)} PV guidelines / {len(clinical)} clinical")
    print(f"  {len(tokens)} regions with documents; "
          f"{len(out['zero_doc_tokens'])} known tokens with none")
    print(f"  {len(org)} organizations; region keys that canonicalize to "
          f"nothing: {unmapped}")
    for t, (a, b) in sorted(tokens.items(), key=lambda kv: -len(kv[1][0])):
        print(f"    {t:12s} pv={len(a):4d} clinical={len(b):5d}")


if __name__ == "__main__":
    main()
