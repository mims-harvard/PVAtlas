#!/usr/bin/env python3
""" KGgpickle/ metadata_flat.json region/scope guideline_index.pkl metadata_index.pkl

region/scope metadata_flat.json（ filepath ，metadata.region origin scope）。
Tag every guideline in the index with the region where it applies.

The region is read from the guideline nodes of the graph. Where the graph does
not carry one, --metadata_file supplies it, matched on the source file.

This writes the region and the scope into the guideline index and rebuilds the
by_region and by_scope maps of the metadata index. Those are what the region
rule of an episode filters on, so a guideline missing from them can never be
returned for its own jurisdiction.

Usage:
  python -m pvatlas.graph.region_scope [--index_dir DIR] [--kg_path PATH]
                                       [--metadata_file JSON]

  --index_dir      the index directory, holding guideline_index.pkl
  --kg_path        the graph; defaults to index_dir/kg_with_guidelines.gpickle
  --metadata_file  flat metadata JSON, used where the graph has no region
"""

from __future__ import annotations

import argparse
import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path

try:
    import networkx as nx
except ImportError:
    nx = None


def _to_str_list(v) -> list[str]:
    """Coerce a region or scope field to a list of clean strings.

    The field arrives as a string, a list, or a list with dicts and None
    mixed in, depending on which crawler wrote it.
    """
    if v is None:
        return []
    if isinstance(v, list):
        out = []
        for x in v:
            if x is None:
                continue
            if isinstance(x, dict):
                continue
            s = str(x).strip()
            if s and s not in out:
                out.append(s)
        return out
    if isinstance(v, dict):
        return []
    s = str(v).strip()
    return [s] if s else []


def _origin_scope_from_region(region_raw) -> tuple[list[str], list[str]]:
    """Split a region field into its origins and its scopes.

    The field may be a dict, a list of dicts or a plain string. One guideline
    can carry several origins, as in [{"origin": "US"}, {"origin": "EU"}],
    which becomes ["US", "EU"].
    """
    origins: list[str] = []
    scopes: list[str] = []

    def add_o(o: str) -> None:
        if o and o not in origins:
            origins.append(o)

    def add_s(s: str) -> None:
        if s:
            s = s.strip().lower()
            if s and s not in scopes:
                scopes.append(s)

    if isinstance(region_raw, dict):
        for x in _to_str_list(region_raw.get("origin")):
            add_o(x)
        for x in _to_str_list(region_raw.get("scope")):
            add_s(x)
        return (origins, scopes)

    if isinstance(region_raw, list):
        for item in region_raw:
            if isinstance(item, dict):
                o2, s2 = _origin_scope_from_region(item)
                for x in o2:
                    add_o(x)
                for x in s2:
                    add_s(x)
            else:
                add_o(str(item).strip())
        return (origins, scopes)

    add_o(str(region_raw or "").strip())
    return (origins, scopes)


def load_metadata_flat(metadata_path: Path) -> dict[str, tuple[list[str], list[str]]]:
    """Read the flat metadata file and return its origins and scopes."""
    out: dict[str, tuple[list[str], list[str]]] = {}
    with open(metadata_path, "r", encoding="utf-8") as f:
        metadata_list = json.load(f)
    for entry in metadata_list:
        filepath = (entry.get("filepath") or "").strip()
        if not filepath:
            continue
        metadata = entry.get("metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        region = metadata.get("region")
        origins, scopes = _origin_scope_from_region(region)
        out[filepath] = (origins, scopes)
    return out


def main(
    index_dir: str | Path,
    kg_path: str | Path | None,
    metadata_file: str | Path | None,
) -> None:
    index_dir = Path(index_dir)
    kg_path = Path(kg_path) if kg_path else (index_dir / "kg_with_guidelines.gpickle")

    if not kg_path.exists():
        print(f"no graph at {kg_path}")
        sys.exit(1)
    if nx is None:
        print("networkx is required: pip install networkx")
        sys.exit(1)

    # Optional: match on the source file recorded in the flat metadata.
    filepath_to_origin_scope: dict[str, tuple[list[str], list[str]]] | None = None
    if metadata_file:
        metadata_path = Path(metadata_file)
        if metadata_path.exists():
            filepath_to_origin_scope = load_metadata_flat(metadata_path)
            print(f"flat metadata {metadata_path}: "
                  f"{len(filepath_to_origin_scope)} files carry a region or scope")
        else:
            print(f"no such --metadata_file: {metadata_path}; "
                  f"using the regions in the graph alone")

    print(f"reading the graph: {kg_path}")
    with open(kg_path, "rb") as f:
        G = pickle.load(f)

    # Region and scope for a guideline, matched through the source file.
    gid_to_origin_scope: dict[str, tuple[list[str], list[str]]] = {}
    for node_id, data in G.nodes(data=True):
        if data.get("node_type") != "guideline":
            continue
        source_file = (data.get("source_file") or "").strip()
        if filepath_to_origin_scope is not None and source_file and source_file in filepath_to_origin_scope:
            origins, scopes = filepath_to_origin_scope[source_file]
        else:
            region_raw = data.get("region")
            origins, scopes = _origin_scope_from_region(region_raw)
        gid_to_origin_scope[node_id] = (origins, scopes)

    print(f"{len(gid_to_origin_scope)} guidelines carry a region or scope")

    # 1) the guideline index
    gi_path = index_dir / "guideline_index.pkl"
    if gi_path.exists():
        with open(gi_path, "rb") as f:
            guideline_index = pickle.load(f)
        updated = 0
        for gid, gl in guideline_index.items():
            if gid in gid_to_origin_scope:
                origins, scopes = gid_to_origin_scope[gid]
                gl["region"] = ", ".join(origins) if origins else ""
                gl["scope"] = ", ".join(scopes) if scopes else ""
                updated += 1
        with open(gi_path, "wb") as f:
            pickle.dump(guideline_index, f)
        print(f"wrote guideline_index.pkl ({updated} guidelines updated)")
    else:
        print(f"no guideline index at {gi_path}; skipping it")

    # 2) by_region and by_scope, guideline by guideline
    by_region: dict[str, list[str]] = defaultdict(list)
    by_scope: dict[str, list[str]] = defaultdict(list)
    for gid, (origins, scopes) in gid_to_origin_scope.items():
        for o in origins:
            if o:
                by_region[o].append(gid)
        for s in scopes:
            if s:
                by_scope[s].append(gid)

    mi_path = index_dir / "metadata_index.pkl"
    if mi_path.exists():
        with open(mi_path, "rb") as f:
            metadata_index = pickle.load(f)
        if not isinstance(metadata_index, dict):
            metadata_index = {}
    else:
        metadata_index = {}

    metadata_index["by_region"] = dict(by_region)
    metadata_index["by_scope"] = dict(by_scope)

    with open(mi_path, "wb") as f:
        pickle.dump(metadata_index, f)
    print(f"wrote metadata_index.pkl: {len(by_region)} region keys, "
          f"{len(by_scope)} scope keys")
    if by_region:
        print(f"  by_region: {sorted(by_region.keys())}")
    if by_scope:
        print(f"  by_scope: {sorted(by_scope.keys())}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description="Write the region and scope of each guideline into the index")
    ap.add_argument("--index_dir", type=str, default=".",
                    help="the index directory, holding guideline_index.pkl")
    ap.add_argument("--kg_path", type=str, default=None,
                    help="the graph; defaults to index_dir/kg_with_guidelines.gpickle")
    ap.add_argument("--metadata_file", type=str, default=None,
                    help="flat metadata JSON, matched on the source file recorded "
                         "in the graph")
    args = ap.parse_args()
    main(args.index_dir, args.kg_path, args.metadata_file)
