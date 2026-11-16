#!/usr/bin/env python3
"""
Import the PVAtlas graph (gpickle or gpickle.gz) into Neo4j, which the
subgraph queries read. Node label and relation type match the search module.

Usage:
  python -m pvatlas.graph.export_neo4j --kg_path graph.gpickle.gz \
      --neo4j_uri bolt://localhost:7687
  # or set NEO4J_URI and NEO4J_PASSWORD in the environment first
"""
from __future__ import annotations

import argparse
import gc
import gzip
import os
import pickle
import sys
import time
from pathlib import Path

try:
    import neo4j
except ImportError:
    neo4j = None

NODE_LABEL = "Node"
REL_TYPE = "REL"
CONSTRAINT_NAME = "node_id"
BATCH = 5000


def _constraint_exists(session) -> bool:
    """Whether the uniqueness constraint on Node.id already exists."""
    try:
        # supported by both Neo4j 4 and 5
        result = session.run("CALL db.constraints() YIELD name RETURN name")
        names = [rec["name"] for rec in result]
        return CONSTRAINT_NAME in names
    except Exception:
        # Unsupported version or insufficient rights: treat it as absent and
        # let CREATE IF NOT EXISTS below deal with it.
        return False


def _node_count(session) -> int:
    """How many nodes carry the Node label."""
    result = session.run(f"MATCH (n:{NODE_LABEL}) RETURN count(n) AS c")
    rec = result.single()
    return rec["c"] if rec else 0


def ensure_indexes(session) -> bool:
    """
    Ensure the uniqueness constraint on Node.id, and the index behind it,
    exist. They are what make WHERE n.id IN $seeds and the subgraph queries
    fast. Returns whether it exists or was created.
    """
    if _constraint_exists(session):
        return True
    try:
        session.run(f"CREATE CONSTRAINT {CONSTRAINT_NAME} IF NOT EXISTS FOR (n:{NODE_LABEL}) REQUIRE n.id IS UNIQUE")
        return True
    except Exception:
        return False


def _load_kg(kg_path: str):
    path = Path(kg_path)
    if not path.exists():
        raise FileNotFoundError(kg_path)
    if path.suffix == ".gz" or str(path).endswith(".gpickle.gz"):
        with gzip.open(path, "rb") as f:
            return pickle.load(f)
    with open(path, "rb") as f:
        return pickle.load(f)


def _serialize_val(v):
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    if hasattr(v, "item"):
        return v.item()
    return str(v)


def run(kg_path: str, uri: str, user: str, password: str, clear: bool = False, skip_if_populated: bool = False, min_nodes: int = 100_000):
    # Disable cyclic GC for the import: unpickling + list()-materializing a
    # 15.5M-edge graph otherwise triggers repeated full-heap GC scans (O(n^2)),
    # turning a ~2min load into 30-60min. Refcount-based freeing still works,
    # so non-cyclic garbage (per-batch dicts) is still reclaimed promptly.
    gc.disable()
    if neo4j is None:
        print("Install: pip install neo4j", file=sys.stderr)
        sys.exit(1)
    # Enough data already there and no reset asked for: skip the import
    if skip_if_populated and not clear:
        driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
        with driver.session() as session:
            n = _node_count(session)
        driver.close()
        if n >= min_nodes:
            print(f"Neo4j already has {n} Node(s) (>= {min_nodes}), skipping import.")
            return
    G = _load_kg(kg_path)
    nodes = list(G.nodes(data=True))
    edges = list(G.edges(data=True))
    print(f"Loaded KG: {len(nodes)} nodes, {len(edges)} edges")

    driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
    with driver.session() as session:
        # Check the constraint before creating it, and do it while memory is
        # still low: after DETACH DELETE this can exceed the transaction limit.
        if not ensure_indexes(session):
            print("WARNING: Could not create Node.id constraint (subgraph queries may be slow)", file=sys.stderr)
        else:
            print("Node.id index ready (for fast subgraph seed lookup)")
        if clear:
            session.run(f"MATCH (n:{NODE_LABEL}) DETACH DELETE n")
            print("Cleared existing Node/REL data")
    # Close the session after the wipe so Neo4j releases the transaction
    # memory, then open a new one for the bulk import, which otherwise OOMs.
    if clear:
        time.sleep(3)
    with driver.session() as session:
        for i in range(0, len(nodes), BATCH):
            batch = nodes[i : i + BATCH]
            query = (
                f"UNWIND $batch AS row "
                f"MERGE (n:{NODE_LABEL} {{id: row.id}}) SET n += row.props"
            )
            rows = []
            for nid, data in batch:
                nid_str = str(nid)
                props = {"id": nid_str}
                for k, v in (data or {}).items():
                    if k in ("id",):
                        continue
                    serialized = _serialize_val(v)
                    if serialized is not None and isinstance(serialized, (str, int, float, bool, list)):
                        props[str(k)] = serialized
                rows.append({"id": nid_str, "props": props})
            session.run(query, batch=rows)
            print(f"  Nodes {i+1}-{min(i+BATCH, len(nodes))}/{len(nodes)}")
        for i in range(0, len(edges), BATCH):
            batch = edges[i : i + BATCH]
            # Where the edge came from, such as a source database. Written
            # through when the edge data carries edge_source or source.
            query = (
                f"UNWIND $batch AS row "
                f"MATCH (a:{NODE_LABEL} {{id: row.src}}), (b:{NODE_LABEL} {{id: row.tgt}}) "
                f"MERGE (a)-[r:{REL_TYPE}]->(b) SET r.relation = row.rel, r.edge_source = row.edge_source"
            )
            rows = []
            for u, v, data in batch:
                rel = (data or {}).get("relation") or (data or {}).get("rel") or ""
                edge_src = (data or {}).get("edge_source") or (data or {}).get("source") or ""
                if isinstance(edge_src, (list, tuple)):
                    edge_src = ", ".join(str(x) for x in edge_src) if edge_src else ""
                edge_src = str(edge_src).strip() or None
                rows.append({"src": str(u), "tgt": str(v), "rel": str(rel).strip(), "edge_source": edge_src})
            session.run(query, batch=rows)
            print(f"  Edges {i+1}-{min(i+BATCH, len(edges))}/{len(edges)}")
    driver.close()
    print("Done.")


def main():
    ap = argparse.ArgumentParser(description="Export PVAtlas KG to Neo4j")
    ap.add_argument("--kg_path", type=str, default=os.getenv("KG_PATH", ""),
                    help="Path to kg gpickle or gpickle.gz")
    ap.add_argument("--index_dir", type=str, default=os.getenv("INDEX_DIR", ""),
                    help="Alternative: index dir, then kg = index_dir/PVAtlas.gpickle.gz or kg_with_guidelines.gpickle")
    ap.add_argument("--neo4j_uri", type=str, default=os.getenv("NEO4J_URI", "bolt://localhost:7687"))
    ap.add_argument("--neo4j_user", type=str, default=os.getenv("NEO4J_USER", "neo4j"))
    ap.add_argument("--neo4j_password", type=str, default=os.getenv("NEO4J_PASSWORD", ""))
    ap.add_argument("--clear", action="store_true", help="Clear existing Node/REL before import")
    ap.add_argument("--skip-if-populated", action="store_true", help="If Neo4j already has >= min_nodes Node(s), skip import (no load/upload)")
    ap.add_argument("--min-nodes", type=int, default=100_000, help="With --skip-if-populated: skip when Node count >= this (default 100000)")
    ap.add_argument("--check-only", action="store_true", help="Only check if Node.id constraint exists and exit (no KG path needed)")
    ap.add_argument("--ensure-indexes-only", action="store_true", help="Only create Node.id constraint/index if missing (no KG path needed); use to speed up subgraph queries on existing DB")
    ap.add_argument("--clear-only", action="store_true", help="Only clear existing Node/REL data in Neo4j and exit (no KG path needed); then you can re-run full import")
    args = ap.parse_args()
    if not args.neo4j_password:
        print("Set NEO4J_PASSWORD or --neo4j_password", file=sys.stderr)
        sys.exit(1)
    if args.ensure_indexes_only:
        driver = neo4j.GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_user, args.neo4j_password))
        with driver.session() as session:
            ok = ensure_indexes(session)
        driver.close()
        if ok:
            print("Node.id index/constraint ensured. Subgraph queries will use it.")
        else:
            print("Failed to ensure index (see Neo4j logs).", file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    if args.clear_only:
        driver = neo4j.GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_user, args.neo4j_password))
        with driver.session() as session:
            session.run(f"MATCH (n:{NODE_LABEL}) DETACH DELETE n")
        driver.close()
        print("Cleared existing Node/REL data. Re-run without --clear-only to import KG.")
        sys.exit(0)
    if args.check_only:
        driver = neo4j.GraphDatabase.driver(args.neo4j_uri, auth=(args.neo4j_user, args.neo4j_password))
        with driver.session() as session:
            exists = _constraint_exists(session)
        driver.close()
        if exists:
            print(f"Constraint '{CONSTRAINT_NAME}' (Node.id UNIQUE) already exists.")
        else:
            print(f"Constraint '{CONSTRAINT_NAME}' (Node.id UNIQUE) does NOT exist. Run import without --check-only to create it.")
        sys.exit(0)
    kg_path = args.kg_path
    if not kg_path and args.index_dir:
        d = Path(args.index_dir)
        for name in ["PVAtlas.gpickle.gz", "kg_with_guidelines.gpickle", "kg_with_guidelines.gpickle.gz"]:
            if (d / name).exists():
                kg_path = str(d / name)
                break
    if not kg_path:
        print("Specify --kg_path or --index_dir with a KG file", file=sys.stderr)
        sys.exit(1)
    run(kg_path, args.neo4j_uri, args.neo4j_user, args.neo4j_password, clear=args.clear,
        skip_if_populated=args.skip_if_populated, min_nodes=args.min_nodes)


if __name__ == "__main__":
    main()
