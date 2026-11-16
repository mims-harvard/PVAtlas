"""The PVAtlas query server: HTTP access to the records of the environment.

This is what an agent talks to. Every index under --index_dir is loaded once
at startup (the pickles, the FAISS indexes and the graph); --faiss_gpu moves
the FAISS indexes into GPU memory.

  python -m pvatlas.server --index_dir /path/to/index --port 8010
  python -m pvatlas.server --index_dir /path/to/index --port 8010 --faiss_gpu

API:
  GET  /health
  GET  /status
  POST /retrieve_section          { "query": str, "top_k": int?, "guideline_type": "pv"|"clinical"|null }
  POST /retrieve_guideline        { "question": str, "guideline_type"? , "top_k"? }
  POST /retrieve_subgraph_by_terms { "terms": list[str], ... }
  POST /debug_terms_to_cuis_and_nodes { "terms": list[str] }  # which CUI and node_id each term resolves to
  POST /retrieve_context_by_terms { "terms": list[str], "question"? , ... }
  POST /retrieve_context_by_cuis  { "cuis": list[str], "question"? , ... }
  POST /retrieve_entity_by_cui    { "cui": str, "entity_type": str? }
  POST /retrieve_entity_by_query   { "query": str, "entity_type": str?, "top_k": int? }  # semantic match on the medical terms in a question
  POST /get_node_ids_by_terms     { "terms": list[str] }  # term to CUI to node_id; the preferred route, since name to node to subgraph always goes through a CUI
  POST /get_node_ids_by_query     { "query": str, "entity_type": str?, "top_k": int? }  # the same, by semantic search
  POST /retrieve_subgraph         { "node_ids": list, "radius", "max_nodes" }
  POST /retrieve_entity_subgraph  { "cui"|"query", "entity_type", "radius", ... }
  POST /retrieve_question_context { "question": str, ... }
  POST /graph_coherence           { "nodes_a": list, "nodes_b": list }
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import pickle
import re
import shlex
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("pvatlas.server")

# make the package importable when run as a script
if __name__ == "__main__":
    _root = Path(__file__).resolve().parent.parent
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

try:
    from fastapi import FastAPI, HTTPException
    from fastapi.middleware.cors import CORSMiddleware
    from pydantic import BaseModel, Field, model_validator
    import uvicorn
except ImportError:
    print("Install: pip install fastapi uvicorn")
    sys.exit(1)

# The retriever comes from this package, and from nowhere else. An earlier
# revision of this line pointed at a second copy of the module, so the server
# served retrieval logic from a revision nobody believed was running. One copy
# is the whole point of the import below.
from .retrieval.search import PVAtlasRetriever

# ---------------------------------------------------------------------------
# The date rule of an episode
#
# One rule -- no record dated after the case may be returned -- applied by
# every action. The sources do not share one date field, so the rule lands on a
# different date in each: a case report has a receipt date, a drug label an
# effective date, a guideline a publication year, and a coding dictionary no
# per-record date at all. Every response therefore says both the cutoff it was
# served under and which date of the source that cutoff was applied to, so an
# ungated answer is never mistaken for a gated one and a caller never has to
# assume which date was meant.
# ---------------------------------------------------------------------------

#: For each kind of record: the date it carries, and whether a cutoff can
#: filter it. A kind marked False is a fixed snapshot with no per-record date;
#: the cutoff is reported on its answers and filters nothing, which is the
#: honest statement of what the rule can do there.
DATE_BASIS: Dict[str, Any] = {
    "guideline":  ("publication year of the guideline", True),
    "drug_label": ("effective date of the label version", True),
    "faers":      ("receipt date of the report", True),
    "meddra":     ("version of the dictionary, no per-record date", False),
    "graph":      ("version of the graph, no per-record date", False),
}


def _as_of_field():
    """The `as_of_date` field, worded the same way on every request."""
    return Field(
        None, description="the date of the case, YYYYMMDD or YYYY-MM-DD. A rule "
                          "of the episode, not a search option: no record dated "
                          "after it may be returned")


def _as_of(req) -> str:
    """The cutoff this request carries, as YYYYMMDD, or "" for none.

    This is a rule of the episode and not a search option, so it is read off
    the request as it was sent and never defaulted to today: a request that
    carries no date is served ungated, and the response says so.
    """
    raw = req.get("as_of_date") if isinstance(req, dict) else getattr(req, "as_of_date", None)
    if not raw:
        return ""
    digits = "".join(c for c in str(raw) if c.isdigit())
    if len(digits) >= 8:
        return digits[:8]
    if len(digits) == 6:
        return digits + "28"            # a month, taken to its last day
    if len(digits) == 4:
        return digits + "1231"          # a year, taken to its last day
    return ""


def _date_rule(req, kind: str, dropped: int = 0, undated: int = 0) -> Dict[str, Any]:
    """The block every answer carries, saying how it was dated."""
    cutoff = _as_of(req)
    basis, filterable = DATE_BASIS[kind]
    out: Dict[str, Any] = {
        "as_of_date": cutoff or None,
        "date_basis": basis,
        "date_gated": bool(cutoff) and filterable,
    }
    if filterable and cutoff:
        out["num_dropped_after_cutoff"] = dropped
        if kind == "guideline":
            # Kept because they cannot be judged, not because they passed.
            out["num_undated"] = undated
    return out


def _year_of(item) -> Optional[int]:
    """The publication year of a guideline item, or None when it carries none.

    Takes the item as a plain dict or as a response model, because the routes
    hold it as both and the rule has to read the same field either way.
    """
    raw = item.get("year", "") if isinstance(item, dict) else getattr(item, "year", "")
    digits = "".join(c for c in str(raw or "") if c.isdigit())
    return int(digits[:4]) if len(digits) >= 4 else None


def _apply_date_rule(items, cutoff: str):
    """Drop the guideline items published after the cutoff.

    Guidelines carry a year and not a day, so the comparison is by year and a
    guideline of the case's own year is kept. An item with no year cannot be
    judged: it is kept and counted, rather than dropped silently, because the
    corpus has guidelines whose year was never parsed and dropping them would
    quietly remove the oldest and most cited standards.

    Returns (kept, n_dropped, n_undated).
    """
    if not cutoff:
        return list(items), 0, 0
    limit = int(cutoff[:4])
    kept, dropped, undated = [], 0, 0
    for it in items:
        y = _year_of(it)
        if y is not None and y > limit:
            dropped += 1
            continue
        if y is None:
            undated += 1
        kept.append(it)
    return kept, dropped, undated


def _openfda_date_clause(field: str, cutoff: str) -> str:
    """An openFDA range clause bounding `field` at the cutoff, or "" for none."""
    return f'+AND+{field}:[19000101+TO+{cutoff}]' if cutoff else ""


# Server-side timeout for the subgraph routes, in seconds. On timeout they
# return 200 with success=False rather than an error, so a slow graph degrades
# instead of failing the episode. Raise SUBGRAPH_TIMEOUT for a large graph.
SUBGRAPH_TIMEOUT = float(os.environ.get("SUBGRAPH_TIMEOUT", os.environ.get("PVATLAS_SUBGRAPH_TIMEOUT", "55")))


# ---------- Request/Response models ----------
class SectionQueryRequest(BaseModel):
    query: str = Field(..., min_length=1)
    top_k: int = Field(20, ge=1, le=50)
    as_of_date: Optional[str] = _as_of_field()


class SectionResponseItem(BaseModel):
    section_id: str
    guideline_id: str
    text: str
    title: str
    section_path: str = ""
    level: int = 0
    pdf_url: str = ""
    guideline_name: str = ""
    organization: str = ""
    description: str = ""
    disease: str = ""
    topic: str = ""
    year: str = ""
    keywords: List[str] = Field(default_factory=list)
    guideline_type: str = ""
    region: str = ""
    scope: str = ""
    score: float = 0.0
    key_sentences: List[str] = Field(default_factory=list)
    # tag sections that came from sibling-guideline
    # expansion (top-1 from another guideline tagged with the same
    # disease/topic). Used by the downstream action formatter to render as
    # `[Gi] (guideline, sibling) ...`.
    is_sibling: bool = False
    sibling_parent_guideline_id: str = ""


class RetrieveSectionResponse(BaseModel):
    success: bool
    results: List[SectionResponseItem]
    num_results: int
    error: Optional[str] = None
    # How this answer was dated. See "The date rule of an episode".
    as_of_date: Optional[str] = None
    date_basis: str = ""
    date_gated: bool = False
    num_dropped_after_cutoff: int = 0
    num_undated: int = 0


class EntityByCuiRequest(BaseModel):
    cui: str = Field(..., min_length=1)
    entity_type: str = Field("drug", description="drug|disease|symptom|phenotype|adverse_event|lab_abnormality|anatomy")


class EntityByQueryRequest(BaseModel):
    query: str = Field(..., min_length=1)
    entity_type: Optional[str] = None
    top_k: int = Field(5, ge=1, le=50)


class RetrieveEntityResponse(BaseModel):
    success: bool
    results: List[Dict[str, Any]]
    num_results: int
    error: Optional[str] = None


class NodeIdsByTermsRequest(BaseModel):
    terms: List[str] = Field(..., min_length=1, description="medical terms, resolved to node ids through their CUI")

class NodeIdsByQueryResponse(BaseModel):
    """Node ids, ready for retrieve_subgraph or graph_coherence."""
    success: bool
    node_ids: List[str] = Field(default_factory=list, description="node ids in the graph")
    entities: List[Dict[str, Any]] = Field(default_factory=list, description="entity detail; get_node_ids_by_terms adds cui, entity_id and entity_type")
    error: Optional[str] = None


class UnifiedRetrieveRequest(BaseModel):
    query: str = Field(..., min_length=1, description="the query text for section-level search")
    top_k: int = Field(20, ge=1, le=50)
    guideline_type: Optional[str] = Field(None, description="pv|clinical|null for all")
    region: Optional[str] = Field(None, description="Where guideline was proposed (metadata.region.origin); use GET /status available_regions")
    scope: Optional[str] = Field(None, description="Global vs local applicability (metadata.region.scope); use GET /status available_scopes")
    task_type: Optional[str] = Field(None, description="PV activity id; boosts guidelines relevant to that activity")
    statement: Optional[str] = None  # some clients send the query as statement
    as_of_date: Optional[str] = Field(
        None, description="the date of the case; no dated record later than "
                          "this may be returned")


class SubgraphRequest(BaseModel):
    node_ids: List[str] = Field(..., min_length=1, description="Seed node IDs in KG")
    radius: int = Field(1, ge=0, le=5)
    max_nodes: int = Field(100, ge=1, le=2000, description="Cap subgraph node count; default 100")
    max_edges: int = Field(200, ge=1, le=5000, description="Cap subgraph edge count to reduce payload; default 200")
    relation_types: Optional[List[str]] = Field(None, description="If set, only keep edges with these relation types (e.g. contraindicates, causes)")


class EntitySubgraphRequest(BaseModel):
    cui: Optional[str] = Field(None)
    query: Optional[str] = Field(None)
    entity_type: str = Field("drug")
    radius: int = Field(2, ge=0, le=5)
    max_nodes: int = Field(100, ge=1, le=2000)
    max_edges: int = Field(200, ge=1, le=5000)
    top_k_entities: int = Field(5, ge=1, le=20)

    @model_validator(mode="after")
    def require_cui_or_query(self):
        if not self.cui and not self.query:
            raise ValueError("At least one of cui or query must be provided")
        return self


class SubgraphResponse(BaseModel):
    success: bool
    nodes: List[Dict[str, Any]] = Field(default_factory=list)
    edges: List[Dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None


class QuestionContextRequest(BaseModel):
    question: str = Field(..., min_length=1, description="Input question / query")
    top_k_sections: int = Field(20, ge=1, le=50)
    top_k_entities: int = Field(5, ge=1, le=20)
    guideline_type: Optional[str] = Field(None, description="pv|clinical|null for all")
    region: Optional[str] = Field(None, description="Where guideline was proposed; use GET /status available_regions")
    scope: Optional[str] = Field(None, description="Global vs local; use GET /status available_scopes")
    subgraph_radius: int = Field(1, ge=0, le=1, description="0=seeds only; 1=1-hop")
    max_subgraph_nodes: int = Field(100, ge=1, le=2000, description="Default 100 for focused subgraph")
    simplify_subgraph: bool = Field(True)
    relation_types: Optional[List[str]] = Field(None, description="If set, only edges with these relation types")


class QuestionContextResponse(BaseModel):
    success: bool
    sections: List[Dict[str, Any]] = Field(default_factory=list)
    entities: List[Dict[str, Any]] = Field(default_factory=list)
    subgraph: Dict[str, Any] = Field(default_factory=lambda: {"nodes": [], "edges": []})
    error: Optional[str] = None


class ContextByCuisRequest(BaseModel):
    cuis: List[str] = Field(..., min_length=1, description="CUI codes (for direct CUI call)")
    question: Optional[str] = Field(None)
    guideline_type: Optional[str] = Field(None)
    region: Optional[str] = Field(None, description="Where guideline was proposed; use GET /status available_regions")
    scope: Optional[str] = Field(None, description="Global vs local; use GET /status available_scopes")
    top_k_sections: int = Field(20, ge=1, le=50)
    subgraph_radius: int = Field(1, ge=0, le=1)
    max_subgraph_nodes: int = Field(100, ge=1, le=2000)
    simplify_subgraph: bool = Field(True)
    relation_types: Optional[List[str]] = Field(None, description="If set, only edges with these relation types")


class ContextByTermsRequest(BaseModel):
    terms: List[str] = Field(..., min_length=1, description="Medical terminologies from agent; API maps terms→CUI then retrieves subgraph")
    question: Optional[str] = Field(None, description="If set, also retrieve sections by semantic search")
    guideline_type: Optional[str] = Field(None, description="pv|clinical|null")
    region: Optional[str] = Field(None, description="Where guideline was proposed; use GET /status available_regions")
    scope: Optional[str] = Field(None, description="Global vs local; use GET /status available_scopes")
    top_k_sections: int = Field(20, ge=1, le=50)
    subgraph_radius: int = Field(1, ge=0, le=1)
    max_subgraph_nodes: int = Field(100, ge=1, le=2000)
    simplify_subgraph: bool = Field(True)
    relation_types: Optional[List[str]] = Field(None, description="If set, only edges with these relation types (e.g. contraindicates, causes)")


class RetrieveGuidelineRequest(BaseModel):
    question: str = Field(..., min_length=1, description="Query for section-level semantic search (same backend as retrieve_section)")
    guideline_type: Optional[str] = Field(None, description="pv|clinical|null for all")
    region: Optional[str] = Field(None, description="Where guideline was proposed (metadata.region.origin); use GET /status available_regions")
    scope: Optional[str] = Field(None, description="Global vs local (metadata.region.scope); use GET /status available_scopes")
    top_k: int = Field(20, ge=1, le=50)
    as_of_date: Optional[str] = _as_of_field()


class RetrieveGuidelineMultiQueryRequest(BaseModel):
    queries: List[str] = Field(..., min_length=1, description="List of focused query strings; results merged and deduplicated")
    guideline_type: Optional[str] = Field(None, description="pv|clinical|null for all")
    region: Optional[str] = Field(None)
    scope: Optional[str] = Field(None)
    top_k: int = Field(20, ge=1, le=50)
    as_of_date: Optional[str] = _as_of_field()


class SubgraphByTermsRequest(BaseModel):
    terms: List[str] = Field(..., min_length=1, description="Medical terminologies (e.g. drug, disease, symptom)")
    as_of_date: Optional[str] = _as_of_field()
    subgraph_radius: int = Field(1, ge=0, le=2, description="0=seeds only, 1=1-hop, 2=up to 2-hop")
    max_subgraph_nodes: int = Field(100, ge=1, le=2000)
    max_subgraph_edges: int = Field(100, ge=1, le=500, description="Max edges in subgraph (smaller = faster)")
    relation_types: Optional[List[str]] = Field(None, description="If set, only edges with these relation types")
    simplify_subgraph: bool = Field(True)


class GuidelineOnlyResponse(BaseModel):
    success: bool
    sections: List[Dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None
    # How this answer was dated. See "The date rule of an episode".
    as_of_date: Optional[str] = None
    date_basis: str = ""
    date_gated: bool = False
    num_dropped_after_cutoff: int = 0
    num_undated: int = 0


class SubgraphByTermsResponse(BaseModel):
    success: bool
    entities: List[Dict[str, Any]] = Field(default_factory=list)
    subgraph: Dict[str, Any] = Field(default_factory=lambda: {"nodes": [], "edges": []})
    # How this answer was dated. See "The date rule of an episode".
    as_of_date: Optional[str] = None
    date_basis: str = ""
    date_gated: bool = False
    neo4j_used: Optional[bool] = Field(None, description="True if subgraph was fetched from Neo4j; False/None means 0 nodes/edges when Neo4j not configured")
    error: Optional[str] = None


class DebugTermsRequest(BaseModel):
    terms: List[str] = Field(..., min_length=1, description="Terms to resolve (same as retrieve_subgraph_by_terms); returns per-term CUI and node_id for debugging.")


class DebugTermsResponse(BaseModel):
    success: bool
    per_term: List[Dict[str, Any]] = Field(default_factory=list, description="Each item: term, cuis, seed_node_ids, entities")
    error: Optional[str] = None


class GraphCoherenceRequest(BaseModel):
    nodes_a: List[str] = Field(..., description="First set of KG node IDs (e.g. from thought 1)")
    nodes_b: List[str] = Field(..., description="Second set of KG node IDs (e.g. from thought 2)")


class GraphCoherenceResponse(BaseModel):
    success: bool
    coherence_score: float = 0.0
    connected: bool = False
    connected_pairs: List[List[str]] = Field(default_factory=list)
    error: Optional[str] = None


# ---------- App ----------
app = FastAPI(
    title="PVAtlas Query Server",
    description="PVAtlas index retrieval: PV/clinical sections and entity lookup",
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_retriever: Optional[PVAtlasRetriever] = None
# Cap concurrent retrievals so that too many threads do not embed at once.
_concurrent_semaphore: Optional[asyncio.Semaphore] = None
_concurrent_limit: int = 32


def get_semaphore() -> asyncio.Semaphore:
    global _concurrent_semaphore
    if _concurrent_semaphore is None:
        _concurrent_semaphore = asyncio.Semaphore(_concurrent_limit)
    return _concurrent_semaphore


def get_retriever() -> PVAtlasRetriever:
    if _retriever is None:
        raise HTTPException(status_code=503, detail="Retriever not initialized")
    return _retriever


def _str(v, default=""):
    """Safely convert to string — handles dict/list/None."""
    if v is None:
        return default
    if isinstance(v, (dict, list)):
        return str(v)
    return str(v)


def _build_section_item(x: dict) -> SectionResponseItem:
    return SectionResponseItem(
        section_id=x.get("section_id", ""),
        guideline_id=x.get("guideline_id", ""),
        text=x.get("text", ""),
        title=x.get("title", ""),
        section_path=_str(x.get("section_path")),
        level=x.get("level", 0) or 0,
        pdf_url=_str(x.get("pdf_url")),
        guideline_name=_str(x.get("guideline_name")),
        organization=_str(x.get("organization")),
        description=_str(x.get("description")),
        disease=_str(x.get("disease")),
        topic=_str(x.get("topic")),
        year=_str(x.get("year")),
        keywords=x.get("keywords") or [],
        guideline_type=_str(x.get("guideline_type")),
        region=_str(x.get("region")),
        scope=_str(x.get("scope")),
        score=float(x.get("score", 0.0) or 0),
        # propagate sibling flag set by
        # PVAtlasRetriever._append_sibling_sections.
        is_sibling=bool(x.get("_sibling", False)),
        sibling_parent_guideline_id=_str(x.get("_sibling_parent_guideline_id", "")),
    )


# ── Predefined authoritative-rule section map ──────────────────────────────────────────────────────
# Same /retrieve_section endpoint, augmented algorithm: when a PV-guideline query concerns a known
# assessment task, DIRECTLY return the curated REAL PVAtlas section(s) carrying that task's decision
# rule (by section_id lookup, no FAISS) — instead of hoping FAISS surfaces it among 300k sections.
# Response still comes from real PVAtlas sections; we only predefine WHICH. Keyed by task_type (exact,
# robust) with a query-keyword fallback. Region-keyed so ICH/FDA/EMA/WHO can differ. rule_section_map.json.
_RULE_MAP = None
def _load_rule_map():
    global _RULE_MAP
    if _RULE_MAP is None:
        import json as _json
        try:
            _RULE_MAP = _json.load(open(os.getenv(
                "PV_RULE_SECTION_MAP",
                os.path.join(os.path.dirname(__file__), "rule_section_map.json"))))
        except Exception as _e:
            logger.warning("rule_section_map load failed: %s", _e)
            _RULE_MAP = {"tasks": {}}
    return _RULE_MAP

def _norm_task(s) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(s or "").lower()).strip("_")

def _lookup_rule_sections(query, region, r, task_type=None) -> list:
    """Pick the task (exact task_type match, else query match_keys), then fetch its predefined
    authoritative section(s) from the real corpus (r.section_index) by section_id. section_id injected,
    embedding stripped, score=1.0. Empty if no task matches or the task is a known gap (empty list)."""
    m = _load_rule_map()
    tasks = m.get("tasks") or {}
    chosen = None
    if task_type:
        _nt = _norm_task(task_type)
        for _tn, _tc in tasks.items():
            if _norm_task(_tn) == _nt:
                chosen = _tc
                break
        # Two naming schemes that never lined up. The task detector returns
        # short names (causality, seriousness, dili, meddra, signal, 13 of
        # them) while the keys here are long names (causality_assessment,
        # seriousness_assessment, 16 of them). Exact equality matched only
        # case_validity and expedited_reporting, so passing task_type in did
        # nothing for 14 of the 16.
        #
        # A unique-prefix match is added: a short name that prefixes exactly
        # one long name counts as a hit. "signal" prefixes signal_detection,
        # signal_validation and signal_prioritization, and that ambiguity has
        # to be abandoned in favour of plain query matching -- picking one of
        # three would hand the model the rules of the wrong activity.
        if chosen is None:
            _cand = [_tc for _tn, _tc in tasks.items() if _norm_task(_tn).startswith(_nt + "_")]
            if len(_cand) == 1:
                chosen = _cand[0]
    if chosen is None:
        _ql = (query or "").lower()
        for _tn, _tc in tasks.items():
            if any(k in _ql for k in _tc.get("match_keys", [])):
                chosen = _tc
                break
    if not chosen:
        return []
    _reg = str(region or "").strip() or "default"
    _regions = chosen.get("regions", {}) or {}
    sids = _regions.get(_reg) or _regions.get("default") or []
    out = []
    for sid in sids:
        sec = r.section_index.get(sid) if getattr(r, "section_index", None) else None
        if sec:
            d = {k: v for k, v in sec.items() if k != "embedding"}
            d["section_id"] = sid
            d["score"] = 1.0
            out.append(d)
    return out


# Multi-worker support. uvicorn --workers N forks processes that import this
# module without ever running __main__, so _retriever stayed None and every
# request returned 503. This hook re-runs the same initialisation inside each
# worker from the argv the parent stashed. It is a no-op with one worker.
# An experimental alternative retrieval leg can be plugged in here. None means
# the two-stage search below is the only path, which is the configuration the
# paper describes and the one this repository ships.
_ALT_LEG = None

@app.on_event("startup")
def _worker_init_hook():
    global _retriever
    if _retriever is not None:
        return
    argv = os.environ.get("PVATLAS_WORKER_ARGV")
    if not argv:
        return
    import shlex as _shlex
    try:
        sys.argv = [sys.argv[0]] + _shlex.split(argv)
        print(f"[worker {os.getpid()}] initialising retriever from PVATLAS_WORKER_ARGV ...")
        main(serve=False)
        print(f"[worker {os.getpid()}] retriever ready")
    except Exception as e:
        print(f"[worker {os.getpid()}] FAILED to initialise retriever: {e!r}")
        raise


# persist embedding cache on graceful shutdown.
# Also shuts down the request-coalescing batcher worker threads.
@app.on_event("shutdown")
async def _shutdown_hook():
    global _retriever
    if _retriever is None:
        return
    try:
        _retriever.save_embedding_cache_pickle()
    except Exception as e:
        print(f"[shutdown] embedding cache persist failed: {e!r}")
    try:
        _retriever.shutdown_batchers()
    except Exception as e:
        print(f"[shutdown] batcher shutdown failed: {e!r}")


@app.get("/health")
async def health():
    return {"status": "healthy"}


@app.get("/perf_stats")
async def perf_stats():
    """Phase 2 diagnostics: batcher stats + stage-1 cache hit-rate."""
    try:
        r = get_retriever()
    except Exception:
        return {"available": False}
    out: Dict[str, Any] = {"available": True}
    for attr in (
        "_rerank_batcher",
        "_qenc_batcher",
        "_section_faiss_batcher",
        "_entity_faiss_batcher",
        "_gl_desc_faiss_batcher",
    ):
        b = getattr(r, attr, None)
        if b is not None:
            try:
                out[attr] = b.stats()
            except Exception:
                pass
    try:
        out["stage1_cache"] = r.stage1_cache_stats()
    except Exception:
        pass
    try:
        out["embedding_cache_size"] = len(r.embedding_cache)
    except Exception:
        pass
    return out


@app.get("/status")
async def status():
    try:
        r = get_retriever()
        st = r.status()
        # Expose Neo4j capability clearly for clients (alias of neo4j_subgraph)
        st["neo4j_configured"] = st.get("neo4j_subgraph", False)
        return {"status": "running", **st}
    except Exception as e:
        return {"status": "error", "detail": str(e)}


@app.get("/debug_subgraph")
async def debug_subgraph(cui: str = "C0011849"):
    """Why a subgraph came back empty: the result of each step, from CUI to seed
    ids to the Neo4j filter to the subgraph itself."""
    try:
        r = get_retriever()
        seed_ids, entities = await asyncio.to_thread(r._resolve_cuis_to_node_ids, [cui])
        neo4j_configured = r._neo4j_driver is not None
        seeds_in_neo4j: List[str] = list(seed_ids) if seed_ids else []
        seeds_missing: List[str] = []
        subgraph_nodes = 0
        subgraph_edges = 0
        if seeds_in_neo4j:
            out = await asyncio.to_thread(
                r._get_subgraph_neo4j, seeds_in_neo4j, 1, 100, 200, True, None
            )
            if out:
                subgraph_nodes = len(out.get("nodes", []))
                subgraph_edges = len(out.get("edges", []))
        return {
            "cui": cui,
            "neo4j_configured": neo4j_configured,
            "seed_ids_from_cui": seed_ids,
            "entities_count": len(entities),
            "seeds_in_neo4j": seeds_in_neo4j,
            "seeds_missing": seeds_missing,
            "subgraph_nodes": subgraph_nodes,
            "subgraph_edges": subgraph_edges,
        }
    except Exception as e:
        return {"error": str(e), "cui": cui}


@app.post("/retrieve_section", response_model=RetrieveSectionResponse)
async def retrieve_section(req: UnifiedRetrieveRequest):
    """Section-level search: embed the query, search the section index, return the
    top_k sections. guideline_type limits it to pv or clinical."""
    query = req.query or req.statement or ""
    if not query:
        return RetrieveSectionResponse(success=False, results=[], num_results=0, error="query required")
    async with get_semaphore():
        try:
            import time as _time
            _t0 = _time.perf_counter()
            r = get_retriever()
            logger.info("retrieve_section: query=%r, top_k=%d, type=%s, gl_index=%d, sec_index=%d, faiss=%s",
                        query[:60], req.top_k, req.guideline_type,
                        len(r.guideline_index) if r.guideline_index else 0,
                        len(r.section_index) if r.section_index else 0,
                        r.section_faiss_index is not None)
            results = await asyncio.to_thread(
                r.retrieve_sections, query, req.top_k, req.guideline_type, req.region, req.scope,
                req.task_type
            )
            _elapsed = _time.perf_counter() - _t0
            logger.info("retrieve_section: got %d results in %.1fs", len(results), _elapsed)
            items = [_build_section_item(x) for x in results]
            # SAME endpoint, augmented algorithm: prepend the task's authoritative decision-rule SECTION
            # (real PVAtlas section, direct id lookup, no FAISS) so the model reliably gets the curated
            # criteria instead of near-miss FAISS hits. task_type-keyed with query fallback; env-gated.
            if os.getenv("PVATLAS_RUBRIC_IN_RETRIEVER", "1") == "1" and req.guideline_type in (None, "pv", "pv_guideline"):
                for _s in _lookup_rule_sections(query, req.region, r, getattr(req, "task_type", None)):
                    items = [_build_section_item(_s)] + items
            # The rule of the episode, applied last so that nothing added
            # above it -- including the authoritative sections prepended just
            # now -- can slip past the cutoff.
            items, _drop, _und = _apply_date_rule(items, _as_of(req))
            return RetrieveSectionResponse(success=True, results=items, num_results=len(items),
                                           **_date_rule(req, "guideline", _drop, _und))
        except Exception as e:
            err_msg = str(e)
            if not err_msg:
                err_msg = f"{type(e).__name__}: {repr(e)}"
            logger.error("retrieve_section error: %s", err_msg[:500])
            return RetrieveSectionResponse(success=False, results=[], num_results=0, error=err_msg[:500])


@app.post("/retrieve_entity_by_cui", response_model=RetrieveEntityResponse)
async def retrieve_entity_by_cui(req: EntityByCuiRequest):
    async with get_semaphore():
        try:
            r = get_retriever()
            results = await asyncio.to_thread(r.retrieve_entity_by_cui, req.cui, req.entity_type)
            return RetrieveEntityResponse(success=True, results=results, num_results=len(results))
        except Exception as e:
            return RetrieveEntityResponse(success=False, results=[], num_results=0, error=str(e))


@app.post("/retrieve_entity_by_query", response_model=RetrieveEntityResponse)
async def retrieve_entity_by_query(req: EntityByQueryRequest):
    """Semantic match on the medical terms of a question."""
    async with get_semaphore():
        try:
            r = get_retriever()
            results = await asyncio.to_thread(r.retrieve_entity_by_query, req.query, req.entity_type, req.top_k)
            return RetrieveEntityResponse(success=True, results=results, num_results=len(results))
        except Exception as e:
            return RetrieveEntityResponse(success=False, results=[], num_results=0, error=str(e))


@app.post("/get_node_ids_by_terms", response_model=NodeIdsByQueryResponse)
async def get_node_ids_by_terms(req: NodeIdsByTermsRequest):
    """Term to CUI to node_id. Name to node to subgraph goes through here, and the
    node ids it returns are what retrieve_subgraph and graph_coherence take."""
    async with get_semaphore():
        try:
            r = get_retriever()
            node_ids, entities = await asyncio.to_thread(r.get_node_ids_by_terms, req.terms)
            return NodeIdsByQueryResponse(success=True, node_ids=node_ids, entities=entities)
        except Exception as e:
            return NodeIdsByQueryResponse(success=False, node_ids=[], entities=[], error=str(e))


@app.post("/get_node_ids_by_query", response_model=NodeIdsByQueryResponse)
async def get_node_ids_by_query(req: EntityByQueryRequest):
    """Node ids by semantic search, falling back to name lookup when there is no
    entity FAISS index."""
    async with get_semaphore():
        try:
            r = get_retriever()
            results = await asyncio.to_thread(r.retrieve_entity_by_query, req.query, req.entity_type, req.top_k)
            node_ids = [x.get("entity_id") for x in results if x.get("entity_id")]
            if not node_ids:
                seed_ids, entities = await asyncio.to_thread(r.get_node_ids_by_terms, [req.query.strip()])
                if req.entity_type:
                    entities = [e for e in entities if e.get("entity_type") == req.entity_type]
                    seed_ids = list(dict.fromkeys(e.get("entity_id") for e in entities if e.get("entity_id")))
                node_ids = seed_ids[: req.top_k] if req.top_k else seed_ids
                results = entities[: len(node_ids)]
            return NodeIdsByQueryResponse(success=True, node_ids=node_ids, entities=results)
        except Exception as e:
            return NodeIdsByQueryResponse(success=False, node_ids=[], entities=[], error=str(e))


@app.post("/retrieve_subgraph", response_model=SubgraphResponse)
async def retrieve_subgraph(req: SubgraphRequest):
    """The k-hop subgraph around the given seed node ids. Needs a graph file in
    the index directory."""
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.wait_for(
                asyncio.to_thread(
                    r.get_subgraph,
                    req.node_ids,
                    req.radius,
                    req.max_nodes,
                    req.max_edges,
                    False,
                    req.relation_types,
                ),
                timeout=SUBGRAPH_TIMEOUT,
            )
            if out is None:
                return SubgraphResponse(success=False, error="KG not loaded or subgraph unavailable")
            return SubgraphResponse(success=True, nodes=out.get("nodes", []), edges=out.get("edges", []))
        except asyncio.TimeoutError:
            return SubgraphResponse(success=False, error=f"Subgraph retrieval timed out ({SUBGRAPH_TIMEOUT}s)")
        except Exception as e:
            return SubgraphResponse(success=False, error=str(e))


@app.post("/retrieve_entity_subgraph", response_model=SubgraphResponse)
async def retrieve_entity_subgraph(req: EntitySubgraphRequest):
    """Resolve entities by CUI or query, then the k-hop subgraph around them."""
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.to_thread(
                r.retrieve_entity_subgraph,
                cui=req.cui,
                query=req.query,
                entity_type=req.entity_type,
                radius=req.radius,
                max_nodes=req.max_nodes,
                max_edges=req.max_edges,
                top_k_entities=req.top_k_entities,
            )
            if out is None:
                return SubgraphResponse(success=False, error="No entities found or KG not loaded")
            return SubgraphResponse(success=True, nodes=out.get("nodes", []), edges=out.get("edges", []))
        except Exception as e:
            return SubgraphResponse(success=False, error=str(e))


@app.post("/retrieve_question_context", response_model=QuestionContextResponse)
async def retrieve_question_context(req: QuestionContextRequest):
    """
    One call for a question: the relevant guideline sections, the entities in
    it, and the one-hop subgraph they form.

    One hop, not more. What a reasoning step needs is the immediate neighbour
    of a node, and each further hop costs far more than it returns. The query
    is embedded once; the subgraph is capped at 300 nodes and simplified.
    """
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.to_thread(
                r.retrieve_question_context,
                req.question,
                top_k_sections=req.top_k_sections,
                top_k_entities=req.top_k_entities,
                guideline_type=req.guideline_type,
                region=req.region,
                scope=req.scope,
                subgraph_radius=req.subgraph_radius,
                max_subgraph_nodes=req.max_subgraph_nodes,
                simplify_subgraph=req.simplify_subgraph,
                relation_types=req.relation_types,
            )
            return QuestionContextResponse(
                success=True,
                sections=out.get("sections", []),
                entities=out.get("entities", []),
                subgraph=out.get("subgraph", {"nodes": [], "edges": []}),
            )
        except Exception as e:
            return QuestionContextResponse(success=False, error=str(e))


@app.post("/retrieve_context_by_cuis", response_model=QuestionContextResponse)
async def retrieve_context_by_cuis(req: ContextByCuisRequest):
    """A list of CUIs, resolved to entities, then their one-hop subgraph. Pass a
    question to retrieve sections as well."""
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.to_thread(
                r.retrieve_context_by_cuis,
                req.cuis,
                question=req.question,
                guideline_type=req.guideline_type,
                region=req.region,
                scope=req.scope,
                top_k_sections=req.top_k_sections,
                subgraph_radius=req.subgraph_radius,
                max_subgraph_nodes=req.max_subgraph_nodes,
                simplify_subgraph=req.simplify_subgraph,
                relation_types=req.relation_types,
            )
            return QuestionContextResponse(
                success=True,
                sections=out.get("sections", []),
                entities=out.get("entities", []),
                subgraph=out.get("subgraph", {"nodes": [], "edges": []}),
            )
        except Exception as e:
            return QuestionContextResponse(success=False, error=str(e))


@app.post("/retrieve_context_by_terms", response_model=QuestionContextResponse)
async def retrieve_context_by_terms(req: ContextByTermsRequest):
    """
    The caller passes medical terms; they are mapped to CUIs here.

    terms -> CUI by name -> node ids -> one-hop subgraph. Pass a question to
    retrieve sections as well.
    """
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.wait_for(
                asyncio.to_thread(
                    r.retrieve_context_by_terms,
                    req.terms,
                    question=req.question,
                    guideline_type=req.guideline_type,
                    region=req.region,
                    scope=req.scope,
                    top_k_sections=req.top_k_sections,
                    subgraph_radius=req.subgraph_radius,
                    max_subgraph_nodes=req.max_subgraph_nodes,
                    simplify_subgraph=req.simplify_subgraph,
                    relation_types=req.relation_types,
                ),
                timeout=SUBGRAPH_TIMEOUT,
            )
            return QuestionContextResponse(
                success=True,
                sections=out.get("sections", []),
                entities=out.get("entities", []),
                subgraph=out.get("subgraph", {"nodes": [], "edges": []}),
            )
        except asyncio.TimeoutError:
            return QuestionContextResponse(
                success=False,
                error=f"Subgraph retrieval timed out ({SUBGRAPH_TIMEOUT}s)",
            )
        except Exception as e:
            return QuestionContextResponse(success=False, error=str(e))


class RetrieveRequest(BaseModel):
    """Lightweight alias used by the evaluation client."""
    question: Optional[str] = Field(None)
    terms: List[str] = Field(default_factory=list)
    region: Optional[str] = Field(None)
    top_k_sections: int = Field(20, ge=1, le=50)
    as_of_date: Optional[str] = _as_of_field()


@app.post("/retrieve")
async def retrieve(req: RetrieveRequest):
    """
    Alias endpoint for the eval client.
    Delegates to retrieve_context_by_terms and returns display_text.
    """
    async with get_semaphore():
        try:
            r = get_retriever()
            terms = req.terms or []
            out = await asyncio.wait_for(
                asyncio.to_thread(
                    r.retrieve_context_by_terms,
                    terms,
                    question=req.question or "",
                    region=req.region,
                    top_k_sections=req.top_k_sections,
                ),
                timeout=SUBGRAPH_TIMEOUT,
            )
            # Format into display_text
            sections, _drop, _und = _apply_date_rule(out.get("sections", []), _as_of(req))
            entities = out.get("entities", [])
            parts = []
            if sections:
                parts.append("=== Guideline Sections ===")
                for s in sections:
                    title = s.get("title") or s.get("section") or ""
                    text  = (s.get("text") or s.get("content") or "")[:600]
                    if title:
                        parts.append(f"[{title}] {text}")
                    else:
                        parts.append(text)
            if entities:
                parts.append("=== Related Entities ===")
                for e in entities[:20]:
                    name = e.get("name") or e.get("node_name") or str(e)
                    parts.append(f"- {name}")
            display_text = "\n".join(parts) if parts else "(No evidence retrieved.)"
            return {"display_text": display_text, "sections": sections, "entities": entities,
                    **_date_rule(req, "guideline", _drop, _und)}
        except asyncio.TimeoutError:
            return {"display_text": "(Retrieval timed out.)", "sections": [], "entities": []}
        except Exception as e:
            return {"display_text": f"(Retrieval error: {e})", "sections": [], "entities": []}


@app.post("/retrieve_guideline", response_model=GuidelineOnlyResponse)
async def retrieve_guideline(req: RetrieveGuidelineRequest):
    """
    Section-level search over the same backend as retrieve_section, taking the
    text as `question` instead of `query`.
    """
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.to_thread(
                r.retrieve_guideline_only,
                req.question,
                guideline_type=req.guideline_type,
                top_k=req.top_k,
                region=req.region,
                scope=req.scope,
            )
            sections, _drop, _und = _apply_date_rule(out.get("sections", []), _as_of(req))
            logger.info(
                "[retrieve_guideline] question=%.80s → sections=%d (%d after cutoff)",
                req.question, len(sections), _drop,
            )
            return GuidelineOnlyResponse(
                success=True,
                sections=sections,
                **_date_rule(req, "guideline", _drop, _und),
            )
        except Exception as e:
            return GuidelineOnlyResponse(success=False, sections=[], error=str(e))


@app.post("/retrieve_guideline_multi_query")
async def retrieve_guideline_multi_query(req: RetrieveGuidelineMultiQueryRequest):
    """Multi-query guideline retrieval: run multiple focused queries and merge results."""
    try:
        r = get_retriever()
        result = await asyncio.wait_for(
            asyncio.get_event_loop().run_in_executor(
                None,
                lambda: r.retrieve_guideline_multi_query(
                    queries=req.queries,
                    guideline_type=req.guideline_type,
                    top_k=req.top_k,
                    region=req.region,
                    scope=req.scope,
                ),
            ),
            timeout=60.0,
        )
        sections, _drop, _und = _apply_date_rule(result.get("sections", []), _as_of(req))
        return {"success": True, "sections": sections, "num_results": len(sections),
                **_date_rule(req, "guideline", _drop, _und)}
    except asyncio.TimeoutError:
        return {"success": False, "sections": [], "num_results": 0, "error": "timeout"}
    except Exception as e:
        return {"success": False, "sections": [], "num_results": 0, "error": str(e)}


@app.post("/retrieve_subgraph_by_terms", response_model=SubgraphByTermsResponse)
async def retrieve_subgraph_by_terms(req: SubgraphByTermsRequest):
    """
    Subgraph-only: API maps terms→CUI, then retrieves 1-hop subgraph. No guideline sections.
    Use with retrieve_guideline for two-call agent flow.
    """
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.wait_for(
                asyncio.to_thread(
                    r.retrieve_subgraph_by_terms_only,
                    req.terms,
                    subgraph_radius=req.subgraph_radius,
                    max_subgraph_nodes=req.max_subgraph_nodes,
                    max_subgraph_edges=req.max_subgraph_edges,
                    simplify_subgraph=req.simplify_subgraph,
                    relation_types=req.relation_types,
                ),
                timeout=SUBGRAPH_TIMEOUT,
            )
            sg = out.get("subgraph", {"nodes": [], "edges": []})
            ents = out.get("entities", [])
            n_nodes = len(sg.get("nodes", []))
            n_edges = len(sg.get("edges", []))
            logger.info(
                "[retrieve_subgraph_by_terms] terms=%s → entities=%d, subgraph nodes=%d, edges=%d, neo4j_used=%s",
                req.terms, len(ents), n_nodes, n_edges, out.get("neo4j_used"),
            )
            return SubgraphByTermsResponse(
                success=True,
                entities=ents,
                subgraph=sg,
                neo4j_used=out.get("neo4j_used"),
                **_date_rule(req, "graph"),
            )
        except asyncio.TimeoutError:
            return SubgraphByTermsResponse(
                success=False,
                entities=[],
                subgraph={"nodes": [], "edges": []},
                error=f"Subgraph retrieval timed out ({SUBGRAPH_TIMEOUT}s)",
            )
        except Exception as e:
            return SubgraphByTermsResponse(success=False, entities=[], subgraph={"nodes": [], "edges": []}, error=str(e))


@app.post("/retrieve_path_between")
async def retrieve_path_between(req: dict):
    """Mechanistic shortest path between two drug entity sets (added 20260718).

    Body: {"terms_a": [...], "terms_b": [...], "max_hops": 4, "k": 3}
    Returns {"found": bool, "paths": [{"names": [...], "rels": [...]}], ...}.
    Used as the DDI action's fallback when no DIRECT interaction edge exists: a path
    constrained to mechanistic relations (enzyme/target/transporter/…) surfaces
    WHY two drugs may interact instead of returning nothing.
    """
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.wait_for(
                asyncio.to_thread(
                    r.get_mechanistic_path_between,
                    req.get("terms_a", []),
                    req.get("terms_b", []),
                    int(req.get("max_hops", 4)),
                    int(req.get("k", 3)),
                    req.get("allowed_rels"),
                ),
                timeout=SUBGRAPH_TIMEOUT,
            )
            logger.info("[retrieve_path_between] a=%s b=%s → found=%s paths=%d",
                        req.get("terms_a"), req.get("terms_b"),
                        out.get("found"), len(out.get("paths", [])))
            return out
        except asyncio.TimeoutError:
            return {"found": False, "paths": [], "error": f"path timed out ({SUBGRAPH_TIMEOUT}s)"}
        except Exception as e:  # noqa: BLE001
            return {"found": False, "paths": [], "error": str(e)}


@app.post("/debug_terms_to_cuis_and_nodes", response_model=DebugTermsResponse)
async def debug_terms_to_cuis_and_nodes(req: DebugTermsRequest):
    """
    For each term, the CUI and the node ids it resolves to.
    This is what tells a subgraph that looks unrelated to the input from one
    whose drug names never resolved to the right concept at all.
    """
    try:
        r = get_retriever()
        per_term = await asyncio.to_thread(r.debug_terms_to_cuis_and_nodes, req.terms)
        return DebugTermsResponse(success=True, per_term=per_term)
    except Exception as e:
        return DebugTermsResponse(success=False, per_term=[], error=str(e))


@app.post("/graph_coherence", response_model=GraphCoherenceResponse)
async def graph_coherence(req: GraphCoherenceRequest):
    """
    Whether two sets of nodes are connected by a direct edge, over the whole
    graph. coherence_score is 1.0 for the same node or a direct edge, and
    otherwise scores by shared neighbours; connected_pairs lists the pairs.

    A caller that already retrieved a subgraph for the question should compute
    this locally from the nodes and edges it holds rather than calling here.
    """
    async with get_semaphore():
        try:
            r = get_retriever()
            out = await asyncio.to_thread(r.graph_coherence, req.nodes_a, req.nodes_b)
            return GraphCoherenceResponse(
                success=out.get("error") is None,
                coherence_score=out.get("coherence_score", 0.0),
                connected=out.get("connected", False),
                connected_pairs=out.get("connected_pairs", []),
                error=out.get("error"),
            )
        except Exception as e:
            return GraphCoherenceResponse(success=False, error=str(e))


# ============================================================================
# Precision endpoints
# ============================================================================

class MatchGuidelinesRequest(BaseModel):
    """Match query against guideline-level descriptions/embeddings."""
    query: str = Field(..., min_length=1)
    top_n: int = Field(10, ge=1, le=50, description="Number of guidelines to return")
    guideline_type: Optional[str] = Field(None, description="pv|clinical|null")
    region: Optional[str] = Field(None)
    organization: Optional[str] = Field(None, description="ICH|CIOMS|WHO|etc.")
    task_type: Optional[str] = Field(None, description="PV task id → boosts task-relevant guidelines")
    as_of_date: Optional[str] = _as_of_field()

class SearchSectionsInGuidelinesRequest(BaseModel):
    """Search sections within specified guideline_ids only."""
    query: str = Field(..., min_length=1)
    guideline_ids: List[str] = Field(..., min_length=1, description="Restrict search to these guidelines")
    top_k: int = Field(10, ge=1, le=50)
    as_of_date: Optional[str] = _as_of_field()

class TwoStageRetrieveRequest(BaseModel):
    """Two-stage retrieval: first match guidelines, then search sections within them."""
    query: str = Field(..., min_length=1)
    top_n_guidelines: int = Field(10, ge=1, le=30, description="Stage 1: how many guidelines to select")
    top_k_sections: int = Field(8, ge=1, le=30, description="Stage 2: how many sections to return")
    guideline_type: Optional[str] = Field(None, description="pv|clinical|null")
    region: Optional[str] = Field(None)
    organization: Optional[str] = Field(None)
    boost_queries: Optional[List[str]] = Field(None, description="Additional queries for stage 1 guideline matching")
    task_type: Optional[str] = Field(None, description="PV activity id; boosts guidelines relevant to that activity")
    as_of_date: Optional[str] = Field(
        None, description="the date of the case, YYYYMMDD or YYYY-MM-DD. A rule "
                          "of the episode, not a search option: no dated record "
                          "later than this may be returned")


@app.post("/match_guidelines")
async def match_guidelines(req: MatchGuidelinesRequest):
    """Stage 1: Match query against guideline descriptions using embedding similarity."""
    async with get_semaphore():
        try:
            import time as _time; _t0 = _time.perf_counter()
            r = get_retriever()
            results = await asyncio.to_thread(
                _match_guidelines_impl, r, req.query, req.top_n,
                req.guideline_type, req.region, req.organization,
                req.task_type
            )
            results, _drop, _und = _apply_date_rule(results, _as_of(req))
            logger.info("match_guidelines: %d results in %.1fs (%d after cutoff)",
                        len(results), _time.perf_counter() - _t0, _drop)
            return {"success": True, "guidelines": results, "num_results": len(results),
                    **_date_rule(req, "guideline", _drop, _und)}
        except Exception as e:
            return {"success": False, "guidelines": [], "error": str(e)}


def _match_guidelines_impl(
    retriever, query: str, top_n: int,
    guideline_type: Optional[str], region: Optional[str], organization: Optional[str],
    task_type: Optional[str] = None,
) -> list:
    """Match query against guideline-level embeddings + keyword boosting.

    Uses multiple signals:
      1. Guideline description FAISS (when the index is present) or fallback to guideline_index embeddings
      2. PV keyword index boost (when the index is present)
      3. Title/description keyword overlap
      4. Guideline task relevance (from the index) — ACTIVATED 20260718. `_guideline_task_relevance`
         shipped + was loaded but never scored into the fusion; the compliance tasks whose
         answer lives in a specific guideline (case_validity → ICH/EMA minimum-ICSR guides,
         score ~302) were left to pure semantic search. Now boosts the task's relevant
         guidelines in stage-1 SELECTION so their sections even become candidates.
    """
    import numpy as np

    # ── Signal 4 prep: task→relevant-guideline scores for THIS task_type ──
    _task_rel_scores: Dict[str, float] = {}
    if task_type:
        _tr = getattr(retriever, "_guideline_task_relevance", None) or {}
        if isinstance(_tr, dict) and _tr:
            _tt = str(task_type).strip().lower()
            _tkey = _tt if _tt in _tr else None
            if _tkey is None:  # 'signal_detection'→'signal', 'pregnancy_safety'→'pregnancy'
                for _kk in _tr:
                    if _kk in _tt or _tt in _kk:
                        if _tkey is None or len(_kk) > len(_tkey):
                            _tkey = _kk
            for _e in (_tr.get(_tkey, []) if _tkey else []):
                if isinstance(_e, dict):
                    _gid = _e.get("guideline_id"); _sc = _e.get("score")
                    if _gid and _sc is not None:
                        try:
                            _task_rel_scores[str(_gid)] = float(_sc)
                        except (TypeError, ValueError):
                            pass
    _TASK_REL_NORM = 150.0   # raw score at which task boost saturates
    _TASK_REL_WEIGHT = 0.4   # fusion weight — strong: task→guideline is the most specific signal

    # stage-1 LRU cache. KB does not change at runtime,
    # so a (query, region_canon, type, org) tuple has deterministic output.
    _cache_hit = retriever.stage1_cache_lookup(query, guideline_type, region, organization, top_n)
    if _cache_hit is not None:
        return _cache_hit

    gl_index = retriever.guideline_index
    if not gl_index:
        return []

    # Filter by guideline_type
    if guideline_type == "pv":
        candidate_ids = set(retriever.guideline_type_index.get("pv_guideline_ids", []))
    elif guideline_type == "clinical":
        candidate_ids = set(retriever.guideline_type_index.get("clinical_guideline_ids", []))
    else:
        candidate_ids = set(gl_index.keys())

    # Filter by region
    if region:
        candidate_ids = set(retriever._guideline_ids_by_region(list(candidate_ids), region))

    # Filter by organization
    if organization:
        org_lower = organization.lower()
        candidate_ids = {
            gid for gid in candidate_ids
            if org_lower in (gl_index.get(gid, {}).get("organization", "") or "").lower()
        }

    if not candidate_ids:
        return []

    # ── Signal 1: FAISS dense score ──
    # Real 2-stage funnel — stage 1 queries the dedicated
    # `guideline_description_faiss.index` (built from each guideline's
    # description, not its section text). Combined with  (MedCPT 768-d
    # encoder matches index dim), this gives an actually-meaningful guideline
    # short-list before stage 2 drills into sections. Over-fetch widened from
    # top_n * 5 to top_n * 8 so post-fusion top_n still has signal-bearing
    # candidates after PV-keyword + overlap boosting.
    dense_scores: Dict[str, float] = {}

    v3_faiss = getattr(retriever, '_gl_desc_faiss', None)
    v3_faiss_id_map = getattr(retriever, '_gl_desc_faiss_id_map', None)
    if v3_faiss is not None and v3_faiss_id_map is not None:
        # Use dedicated guideline description FAISS
        q_emb = retriever._get_query_embedding(query)
        if q_emb is not None:
            q_emb = (q_emb / (np.linalg.norm(q_emb) + 1e-8))
            k_search = min(top_n * 8, v3_faiss.ntotal)
            # coalesce concurrent gl-desc FAISS queries.
            scores, indices = retriever._faiss_gl_desc_search(q_emb.reshape(-1), k_search)
            idx_to_gid = v3_faiss_id_map.get("guideline_index_to_id", [])
            if scores is not None and indices is not None:
                for sc, idx in zip(scores[0], indices[0]):
                    if 0 <= idx < len(idx_to_gid):
                        gid = idx_to_gid[idx]
                        if gid in candidate_ids:
                            dense_scores[gid] = float(sc)
    else:
        # Fallback: use embeddings stored in guideline_index
        q_emb = retriever._get_query_embedding(query)
        if q_emb is not None:
            q_emb = q_emb / (np.linalg.norm(q_emb) + 1e-8)
            for gid in candidate_ids:
                emb = gl_index.get(gid, {}).get("embedding")
                if emb is None:
                    continue
                emb = np.array(emb, dtype=np.float32)
                emb = emb / (np.linalg.norm(emb) + 1e-8)
                dense_scores[gid] = float(np.dot(q_emb, emb))

    # ── Signal 2: PV keyword index boost ──
    keyword_scores: Dict[str, float] = {}
    pv_kw_index = getattr(retriever, '_pv_keyword_index', None)
    if pv_kw_index is not None:
        kw_to_gl = pv_kw_index.get("keyword_to_guidelines", {})
        q_lower = query.lower()
        for kw, gids in kw_to_gl.items():
            if kw in q_lower:
                for gid in gids:
                    if gid in candidate_ids:
                        keyword_scores[gid] = keyword_scores.get(gid, 0) + 1.0

    # ── Signal 3: Title/description keyword overlap ──
    overlap_scores: Dict[str, float] = {}
    q_tokens = set(query.lower().split())
    for gid in candidate_ids:
        info = gl_index.get(gid, {})
        title = (info.get("title", "") or "").lower()
        desc = (info.get("description", "") or "").lower()
        title_hits = len(q_tokens & set(title.split()))
        desc_hits = len(q_tokens & set(desc.split()))
        if title_hits > 0 or desc_hits > 0:
            overlap_scores[gid] = title_hits * 2.0 + desc_hits * 0.5

    # ── Fuse scores ──
    all_gids = set(dense_scores.keys()) | set(keyword_scores.keys()) | set(overlap_scores.keys())
    if not all_gids:
        all_gids = candidate_ids  # Return something even if no scores

    max_dense = max(dense_scores.values()) if dense_scores else 1.0
    max_kw = max(keyword_scores.values()) if keyword_scores else 1.0
    max_overlap = max(overlap_scores.values()) if overlap_scores else 1.0

    scored = []
    for gid in all_gids:
        d = dense_scores.get(gid, 0.0) / max(max_dense, 1e-8)
        k = keyword_scores.get(gid, 0.0) / max(max_kw, 1e-8)
        o = overlap_scores.get(gid, 0.0) / max(max_overlap, 1e-8)
        # Weighted fusion: dense 0.5, keyword 0.3, overlap 0.2
        fused = 0.5 * d + 0.3 * k + 0.2 * o
        # Signal 4 (20260718): additive task-relevance boost. Scaled by raw score so
        # high-confidence tasks (case_validity ~302 → saturates) boost hard and noisy
        # ones (expedited ~33) barely move → auto fallback to semantic where unreliable.
        if _task_rel_scores:
            _t = min(1.0, _task_rel_scores.get(gid, 0.0) / _TASK_REL_NORM)
            fused += _TASK_REL_WEIGHT * _t
        scored.append((gid, fused, gl_index.get(gid, {})))

    scored.sort(key=lambda x: -x[1])

    # ── Two-pass deduplication ────────────────────────────────────────────
    # The guideline_index has known duplicates (analysis: 6199 total → 5445
    # unique by (title, organization, description[:200]); 12% are real content
    # duplicates, plus another ~25% of "same title, different content"
    # entries that still confuse the model when several land in the same
    # top_n list.
    #
    # Pass 1: drop EXACT-CONTENT duplicates by (title, org, desc[:200]).
    # Pass 2: cap variants-per-title at MAX_VARIANTS_PER_TITLE so the model
    # never sees, e.g., 35 entries titled "suspected cancer" — it can't tell
    # them apart in <reasoning>, so the extras add no informational value.
    MAX_VARIANTS_PER_TITLE = 2

    def _content_key(info: Dict[str, Any]) -> tuple:
        title = (info.get("title", "") or "").strip().lower()
        org = (info.get("organization", "") or "").strip().lower()
        desc = (info.get("description", "") or "").strip()[:200].lower()
        return (title, org, desc)

    seen_content: set = set()
    no_content_dups: list = []
    for gid, score, info in scored:
        k = _content_key(info)
        if k in seen_content:
            continue
        seen_content.add(k)
        no_content_dups.append((gid, score, info))

    title_counts: Dict[str, int] = {}
    deduped: list = []
    for gid, score, info in no_content_dups:
        title = (info.get("title", "") or "").strip().lower()
        # Empty titles can't be variant-capped (they'd all map to the same
        # bucket); pass-1 already dropped exact-content duplicates among them
        # so leave the rest alone.
        if title:
            if title_counts.get(title, 0) >= MAX_VARIANTS_PER_TITLE:
                continue
            title_counts[title] = title_counts.get(title, 0) + 1
        deduped.append((gid, score, info))
        if len(deduped) >= top_n:
            break

    out = [
        {
            "guideline_id": gid,
            "score": round(score, 4),
            "title": info.get("title", ""),
            "description": (info.get("description", "") or "")[:300],
            "organization": info.get("organization", ""),
            "guideline_type": info.get("guideline_type", ""),
            "region": info.get("region", ""),
        }
        for gid, score, info in deduped
    ]
    # populate stage-1 LRU cache.
    try:
        retriever.stage1_cache_store(query, guideline_type, region, organization, out)
    except Exception:
        pass
    return out


@app.post("/search_sections_in_guidelines")
async def search_sections_in_guidelines(req: SearchSectionsInGuidelinesRequest):
    """Stage 2: Search sections within specified guideline_ids only.
    Call after /match_guidelines to do focused section-level retrieval."""
    async with get_semaphore():
        try:
            r = get_retriever()
            results = await asyncio.to_thread(
                _search_in_guidelines_impl, r, req.query, req.guideline_ids, req.top_k
            )
            items, _drop, _und = _apply_date_rule(
                [_build_section_item(x) for x in results], _as_of(req))
            return {"success": True, "sections": items, "num_results": len(items),
                    **_date_rule(req, "guideline", _drop, _und)}
        except Exception as e:
            err_msg = str(e) or f"{type(e).__name__}: {repr(e)}"
            return {"success": False, "sections": [], "error": err_msg[:500]}


def _search_in_guidelines_impl(retriever, query: str, guideline_ids: list, top_k: int) -> list:
    """Search sections within specified guidelines. Uses retrieve_sections() to leverage cache + rerank_lock."""
    # The same code path as retrieve_sections, which has:
    # 1. Result cache (_section_cache) — repeated queries return instantly
    # 2. Cross-encoder with _rerank_lock — serialized, no CPU contention
    # The only difference: we pass specific guideline_ids instead of all
    # Cache by query + top_k + guideline_ids hash
    # Same query + same guidelines → same results
    gid_hash = hash(tuple(sorted(guideline_ids[:20])))
    cache_key = retriever._stable_key("sections_2s", query, top_k, gid_hash)
    cached = retriever._cache_get(retriever._section_cache, cache_key)
    if cached is not None:
        return list(cached[:top_k])

    bm25_q = retriever._expand_pv_query(query)
    if retriever.use_hybrid_section:
        out = retriever._search_sections_hybrid(query, guideline_ids, top_k * 2, bm25_query=bm25_q)
    else:
        out = retriever._search_sections(query, guideline_ids, top_k * 2)
    out = retriever._deduplicate_sections(out, jaccard_thresh=0.62)
    out = retriever._enforce_guideline_diversity(out, max_per_guideline=4, min_results=min(5, top_k))
    out = out[:top_k]
    retriever._cache_set(retriever._section_cache, cache_key, list(out), retriever.CACHE_MAX_SECTIONS)
    return out


@app.post("/retrieve_two_stage")
async def retrieve_two_stage(req: TwoStageRetrieveRequest):
    """Two-stage precision retrieval:
    Stage 1: Match query against guideline descriptions → select top N guidelines
    Stage 2: Hybrid search sections within those guidelines → return top K sections

    This avoids irrelevant clinical guidelines drowning PV-specific results."""
    async with get_semaphore():
        try:
            r = get_retriever()

            # An alternative three-leg retrieval: literal FTS5, a stronger
            # semantic leg, and assembly that walks back up the section tree.
            # Off by default, because a new behaviour has to be measured
            # before it becomes the default, or it contaminates a running A/B.
            #
            # Why it is worth having: the section vectors here embed the body
            # and not the title, with a small general-purpose encoder, while
            # the information in a criteria section is often entirely in its
            # title -- the WHO criteria table is titled "CAUSALITY CATEGORIES"
            # and nothing else. This path also returns an 800-character raw
            # slice with key sentences in place of the body, which is the
            # mechanical reason guideline passages are cited in 34.4% of
            # episodes against 94.9% for drug labels. The alternative leg
            # returns whole citable units instead.
            #
            # Any failure returns None and falls back to the path below.
            if _ALT_LEG is not None and _ALT_LEG.enabled():
                _items, _gids = _ALT_LEG.two_stage_items(
                    req.query, req.top_n_guidelines, req.top_k_sections, req.organization)
                if _items is not None:
                    return {
                        "success": True,
                        "num_guidelines_matched": len(_gids or []),
                        "guideline_ids": _gids or [],
                        "sections": _items,
                        "num_sections": len(_items),
                        "retriever": "rv2",
                    }

            # Stage 1: match guidelines
            all_queries = [req.query] + (req.boost_queries or [])
            all_matched_ids = set()
            for q in all_queries:
                matched = await asyncio.to_thread(
                    _match_guidelines_impl, r, q, req.top_n_guidelines,
                    req.guideline_type, req.region, req.organization,
                    req.task_type
                )
                for m in matched:
                    all_matched_ids.add(m["guideline_id"])

            # Stage-1 fallback policy. Previously, if stage 1 matched zero
            # guidelines we silently expanded to ALL guidelines of the type
            # — this destroyed the precision goal of two-stage retrieval and
            # turned "specific query had no matches" into a 5000-guideline
            # blind search that confused downstream rerank.
            # New behavior: return an explicit, agent-readable empty result
            # so the SFT student learns to refine the query (or pick a
            # different tool) instead of being trained on noise.
            if not all_matched_ids:
                return {
                    "success": True,
                    "num_guidelines_matched": 0,
                    "guideline_ids": [],
                    "sections": [],
                    "num_sections": 0,
                    "note": (
                        "no guidelines matched the query at stage 1 — "
                        "reformulate with more specific clinical / regulatory "
                        "terms, or call a different tool"
                    ),
                }

            guideline_ids = list(all_matched_ids)

            # Stage 2: search sections within matched guidelines
            sections = await asyncio.to_thread(
                _search_in_guidelines_impl, r, req.query, guideline_ids, req.top_k_sections
            )

            items = [
                {
                    "section_id": x["section_id"],
                    "guideline_id": x["guideline_id"],
                    "text": x["text"],
                    "title": x["title"],
                    "guideline_name": x.get("guideline_name", ""),
                    "organization": x.get("organization", ""),
                    "guideline_type": x.get("guideline_type", ""),
                    "score": x.get("score", 0.0),
                    "key_sentences": x.get("key_sentences", []),
                }
                for x in sections
            ]

            # Attach the curated authoritative rule sections to the two-stage
            # route as well.
            #
            # They used to hang off the single-stage route only, which is the
            # fallback; the route the actions actually use is this one. Measured
            # over 6,837 tasks in the 13 activities that have a mapping, a
            # predefined rule section appeared in only 1,028 traces, 15.0%.
            # Causality reached 83.4%, most likely because those sections rank
            # well on their own, while benefit-risk and DILI were at 0.0% and
            # the two signal activities at 0.3% each. In other words the
            # curated mapping almost never fired on the route that matters.
            #
            # Off by default: measure the gain before changing the default.
            if os.getenv("PVATLAS_RULE_IN_TWOSTAGE", "0") == "1":
                _seen = {x.get("section_id") for x in items}
                _pre = []
                for _s in _lookup_rule_sections(req.query, req.region, r, req.task_type):
                    if _s.get("section_id") in _seen:
                        continue          # already found by the index; do not add it twice
                    _pre.append({
                        "section_id": _s.get("section_id", ""),
                        "guideline_id": _s.get("guideline_id", ""),
                        "text": _s.get("text", ""),
                        "title": _s.get("title", ""),
                        "guideline_name": _s.get("guideline_name", ""),
                        "organization": _s.get("organization", ""),
                        "guideline_type": _s.get("guideline_type", ""),
                        "score": 1.0,
                        "key_sentences": _s.get("key_sentences", []),
                    })
                if _pre:
                    items = _pre + items
                    logger.info("rule_sections: prepended %d authoritative section(s) task_type=%s",
                                len(_pre), req.task_type)

            # The rule of the episode, applied last so that nothing added
            # above it can slip past the cutoff.
            items, _drop, _und = _apply_date_rule(items, _as_of(req))
            return {
                "success": True,
                "num_guidelines_matched": len(guideline_ids),
                "guideline_ids": guideline_ids,
                "sections": items,
                "num_sections": len(items),
                "num_rule_sections": len(_pre) if os.getenv("PVATLAS_RULE_IN_TWOSTAGE", "0") == "1" else 0,
                **_date_rule(req, "guideline", _drop, _und),
            }
        except Exception as e:
            return {"success": False, "sections": [], "error": str(e)}


# ============================================================================
# Drug label, FAERS and MedDRA routes
# ============================================================================

import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET


def _rxnorm_normalize(drug_name: str, timeout: int = 10) -> Optional[str]:
    """Normalize drug name to INN via RxNorm (e.g. Frusemide → furosemide)."""
    enc = urllib.parse.quote(drug_name)
    try:
        url = f"https://rxnav.nlm.nih.gov/REST/approximateTerm.json?term={enc}&maxEntries=1"
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read())
            candidates = data.get("approximateGroup", {}).get("candidate", [])
            if not candidates:
                return None
            rxcui = candidates[0].get("rxcui", "")
            if not rxcui:
                return None
        url2 = f"https://rxnav.nlm.nih.gov/REST/rxcui/{rxcui}/properties.json"
        with urllib.request.urlopen(url2, timeout=timeout) as resp:
            data = json.loads(resp.read())
            inn = data.get("properties", {}).get("name", "")
            if inn and inn.lower() != drug_name.lower():
                return inn
    except Exception:
        pass
    return None


_inn_cache: Dict[str, Optional[str]] = {}

_DRUG_LABEL_LOINC = {
    "adverse_reactions": "34084-4", "drug_interactions": "34073-7",
    "warnings_and_precautions": "43685-7", "warnings": "34071-1",
    "contraindications": "34070-3", "pregnancy": "42228-7",
    "indications_and_usage": "34067-9", "boxed_warning": "34066-1",
    # A benefit-risk judgment needs the size of the benefit, and the clinical
    # studies section was not implemented at all, so the model was weighing
    # benefit against risk with only the risk side in hand. Additive: this
    # fires only when section="clinical_studies" is requested.
    "clinical_studies": "34092-7", "clinical_pharmacology": "34090-1",
    "use_in_specific_populations": "42228-7",
}
_DRUG_LABEL_LOINC_REV = {v: k for k, v in _DRUG_LABEL_LOINC.items()}


@app.post("/retrieve_drug_label")
async def retrieve_drug_label(req: Dict[str, Any] = {}):
    """Retrieve drug label sections from DailyMed/openFDA with RxNorm INN normalization.
    Args: {"drug": "drug_name", "section": "adverse_reactions"}
    """
    drug_name = req.get("drug", "")
    section = req.get("section", "adverse_reactions")
    if not drug_name:
        return {"success": False, "text": "", "error": "drug name required"}

    async with get_semaphore():
        try:
            result = await asyncio.to_thread(
                _fetch_drug_label_sync, drug_name, section, _as_of(req))
            return {"success": True, "drug": drug_name, "section": section, "text": result,
                    **_date_rule(req, "drug_label")}
        except Exception as e:
            return {"success": False, "text": "", "error": str(e)[:200]}


def _fetch_drug_label_sync(drug_name: str, section: str = "adverse_reactions",
                           as_of: str = "") -> str:
    """Synchronous drug label fetch — called in thread.

    Under a cutoff the label has to be the one in force on the date of the
    case, not today's. DailyMed serves the current version of an SPL and this
    API gives no way to ask for the version in force on a past date, so a
    gated request goes to openFDA instead, where `effective_time` can be
    bounded and the most recent version at or before the cutoff asked for by
    sort order. An ungated request keeps the DailyMed path, whose sections are
    fuller. When neither can serve a version at or before the cutoff the
    answer says so and returns nothing, rather than quietly handing back a
    label the case could not have had.
    """
    import re as _re

    sections = [section] if section and section != "all" else [
        "adverse_reactions", "drug_interactions", "warnings_and_precautions", "contraindications",
    ]

    def _clean_xml(elem):
        texts = []
        if elem.text:
            texts.append(elem.text.strip())
        for child in elem:
            texts.append(_clean_xml(child))
            if child.tail:
                texts.append(child.tail.strip())
        return " ".join(t for t in texts if t)

    # INN normalization
    cache_key = drug_name.strip().lower()
    if cache_key not in _inn_cache:
        _inn_cache[cache_key] = _rxnorm_normalize(drug_name)
    inn_name = _inn_cache[cache_key]

    search_names = []
    if inn_name:
        search_names.append(inn_name)
    search_names.append(drug_name)
    # Strip salt suffixes
    stripped = _re.sub(
        r"\s+(sodium|potassium|calcium|hydrochloride|bromide|sulphate|sulfate|"
        r"maleate|fumarate|tartrate|mesylate|besylate|acetate|phosphate|"
        r"succinate|citrate|dihydrate|monohydrate|hcl)\b",
        "", drug_name, flags=_re.IGNORECASE,
    ).strip()
    if stripped.lower() != drug_name.lower() and stripped not in search_names:
        search_names.append(stripped)

    # Try DailyMed first -- but only when no cutoff applies, because DailyMed
    # answers with the current version of the label and cannot be asked for
    # the one in force on the date of the case.
    setid = None
    for name in (search_names if not as_of else []):
        enc = urllib.parse.quote(name, safe="")
        url = f"https://dailymed.nlm.nih.gov/dailymed/services/v2/spls.json?drug_name={enc}&pagesize=1"
        try:
            req_obj = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req_obj, timeout=15) as resp:
                data = json.loads(resp.read())
                results = data.get("data", [])
                if results:
                    setid = results[0].get("setid")
                    break
        except Exception:
            continue

    if not setid:
        # openFDA: the fallback when DailyMed has nothing, and the only path
        # under a cutoff. The range clause bounds the label's effective date
        # and the sort takes the latest version still at or before it.
        date_clause = _openfda_date_clause("effective_time", as_of)
        for name in search_names:
            for field in ("openfda.generic_name", "openfda.brand_name"):
                query = f'{field}:"{urllib.parse.quote(name)}"{date_clause}'
                url = (f"https://api.fda.gov/drug/label.json?search={query}"
                       f"&sort=effective_time:desc&limit=1")
                try:
                    req_obj = urllib.request.Request(url, headers={"User-Agent": "PVAtlas/0.1"})
                    with urllib.request.urlopen(req_obj, timeout=15) as resp:
                        data = json.loads(resp.read())
                        results = data.get("results", [])
                        if results:
                            label = results[0]
                            eff = str(label.get("effective_time", "") or "")
                            if as_of and eff and eff > as_of:
                                # The API answered outside the range it was
                                # given. Refuse it rather than trust the query.
                                continue
                            head = f"DRUG LABEL: {drug_name.upper()} (openFDA"
                            head += f", version effective {eff}" if eff else ""
                            parts = [head + ")"]
                            for sec in sections:
                                val = label.get(sec)
                                if val:
                                    text = " ".join(val) if isinstance(val, list) else str(val)
                                    text = _re.sub(r"<[^>]+>", " ", text)
                                    text = _re.sub(r"\s+", " ", text).strip()[:1500]
                                    parts.append(f"\n[{sec.upper().replace('_',' ')}]\n{text}")
                            if len(parts) > 1:
                                return "\n".join(parts)
                except Exception:
                    continue
        if as_of:
            return (f"(No drug label for '{drug_name}' with a version effective on or "
                    f"before {as_of}. Later versions exist and were not returned.)")
        return f"(No drug label found for '{drug_name}')"

    # Parse DailyMed SPL XML
    url = f"https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/{setid}.xml"
    try:
        req_obj = urllib.request.Request(url)
        with urllib.request.urlopen(req_obj, timeout=20) as resp:
            xml_text = resp.read().decode("utf-8", errors="replace")
    except Exception:
        return f"(Failed to fetch DailyMed XML for '{drug_name}')"

    ns_match = _re.search(r'xmlns="([^"]+)"', xml_text)
    ns_prefix = "{" + ns_match.group(1) + "}" if ns_match else ""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return f"(Failed to parse DailyMed XML for '{drug_name}')"

    requested_codes = {_DRUG_LABEL_LOINC[s] for s in sections if s in _DRUG_LABEL_LOINC}
    if not requested_codes:
        requested_codes = set(_DRUG_LABEL_LOINC.values())

    found = {}
    for component in root.iter(f"{ns_prefix}component"):
        for sec_elem in component.iter(f"{ns_prefix}section"):
            code_elem = sec_elem.find(f"{ns_prefix}code")
            if code_elem is None:
                continue
            loinc = code_elem.get("code", "")
            if loinc not in requested_codes:
                continue
            sec_name = _DRUG_LABEL_LOINC_REV.get(loinc, loinc)
            if sec_name in found:
                continue
            # The truncation cap for a DailyMed section. Measured on drug
            # interaction tasks, the median returned item was exactly 2,000
            # characters and 57.2% hit the cap, which says the interactions
            # section is far longer than that.
            text = _clean_xml(sec_elem)[:int(os.getenv("PVATLAS_LABEL_SECTION_CHARS", "2000"))]
            found[sec_name] = text

    if not found:
        return f"(Drug label found for '{drug_name}' but no matching sections)"

    parts = [f"DRUG LABEL: {drug_name.upper()} (DailyMed)"]
    for sec_name, text in found.items():
        parts.append(f"\n[{sec_name.upper().replace('_',' ')}]\n{text}")
    return "\n".join(parts)


@app.post("/retrieve_faers")
async def retrieve_faers(req: Dict[str, Any] = {}):
    """Query openFDA FAERS for adverse event report counts.
    Args: {"drug": "drug_name", "event": "adverse_event_term"}
    Returns report counts and basic disproportionality signal.
    """
    drug = req.get("drug", "")
    event = req.get("event", "")
    if not drug:
        return {"success": False, "text": "", "error": "drug name required"}

    async with get_semaphore():
        try:
            result = await asyncio.to_thread(_fetch_faers_sync, drug, event, _as_of(req))
            return {"success": True, "drug": drug, "event": event, "text": result,
                    **_date_rule(req, "faers")}
        except Exception as e:
            return {"success": False, "text": "", "error": str(e)[:200]}


def _fetch_faers_sync(drug: str, event: str = "", as_of: str = "") -> str:
    """FAERS report counts through openFDA, as readable text.

    This endpoint answers with counts: the events most reported for a drug, and
    the drugs most reported with an event. The disproportionality measures the
    paper reports -- PRR, ROR and IC, computed from the four counts N, n_drug,
    n_event and n_drug_event -- are produced by the search_faers_signal query
    action, which calls openFDA itself under the date rule of the episode.
    """
    return _fetch_faers_basic(drug, event, as_of)


def _format_faers_rich(drug: str, event: str, d) -> str:
    """Render the FAERS result as text the agent can read."""
    if not isinstance(d, dict) or not d.get("found"):
        return f"(No FAERS data found for '{drug}'" + (f" + '{event}'" if event else "") + ")"
    L = [f"FAERS (openFDA) for {drug.upper()}" + (f" + {event.upper()}" if event else "") + ":"]
    tr = d.get("top_reactions") or []
    if tr:
        L.append("Top reported reactions:")
        for r in tr[:10]:
            L.append(f"  - {r.get('term')}: {r.get('count')} reports")
    sig = d.get("signal") or {}
    cnt = sig.get("counts") or {}
    if cnt:
        L.append("Disproportionality 2x2 [a=drug&event, b=drug-only, c=event-only, d=neither]:")
        L.append(f"  a={cnt.get('drug_event')} drug_total={cnt.get('drug_total')} "
                 f"event_total={cnt.get('event_total')} all_total={cnt.get('all_total')}")
    if sig.get("prr") is not None or sig.get("ror") is not None:
        L.append(f"  PRR={sig.get('prr')} ROR={sig.get('ror')} "
                 f"signal_positive={sig.get('signal_positive')} (threshold: PRR>=2 & a>=3)")

    def _yes(v):
        if isinstance(v, list):
            for b in v:
                if str(b.get("term")) == "1":
                    return b.get("count")
        return None
    ser = sig.get("seriousness") or {}
    ser_parts = [f"{k}={_yes(v)}" for k, v in ser.items() if _yes(v)]
    if ser_parts:
        L.append("  Serious-outcome reports: " + ", ".join(ser_parts))
    tto = sig.get("tto") or {}
    if tto and tto.get("median_days") is not None:
        L.append(f"  Time-to-onset: median={tto.get('median_days')}d "
                 f"[IQR {tto.get('p25')}-{tto.get('p75')}], n={tto.get('n_with_tto')}/{tto.get('n_sampled')}")
    con = sig.get("concomitants") or []
    if con:
        L.append("  Top concomitant drugs: "
                 + ", ".join(f"{c.get('term')}({c.get('count')})" for c in con[:5]))
    return "\n".join(L)


def _fetch_faers_basic(drug: str, event: str = "", as_of: str = "") -> str:
    """Basic FAERS report counts (fallback when the rich path is unavailable).

    Under a cutoff the counts are of reports received on or before the date of
    the case. The bound goes into the query, so the counts are the ones a
    reviewer would have seen then, not the ones that accumulated since.
    """
    base = "https://api.fda.gov/drug/event.json"
    date_clause = _openfda_date_clause("receivedate", as_of)
    parts = []
    if as_of:
        parts.append(f"(Counts are of reports received on or before {as_of}.)")

    # Query 1: total reports for this drug
    drug_enc = urllib.parse.quote(drug)
    url = (f'{base}?search=patient.drug.openfda.generic_name:"{drug_enc}"{date_clause}'
           f'&count=patient.reaction.reactionmeddrapt.exact&limit=20')
    try:
        req_obj = urllib.request.Request(url, headers={"User-Agent": "PVAtlas/0.1"})
        with urllib.request.urlopen(req_obj, timeout=20) as resp:
            data = json.loads(resp.read())
            results = data.get("results", [])
            if results:
                parts.append(f"FAERS REPORT COUNTS for {drug.upper()}:")
                parts.append(f"Top adverse events reported:")
                for r in results[:15]:
                    parts.append(f"  - {r['term']}: {r['count']} reports")

                # If specific event requested, check if it's in top results
                if event:
                    event_lower = event.lower()
                    matched = [r for r in results if event_lower in r['term'].lower()]
                    if matched:
                        parts.append(f"\n'{event}' found: {matched[0]['count']} reports (rank in top 20)")
                    else:
                        parts.append(f"\n'{event}' NOT in top 20 reported events for {drug}")
    except Exception as e:
        parts.append(f"(FAERS drug query failed: {e})")

    # Query 2: if event specified, get drug breakdown for that event
    if event:
        event_enc = urllib.parse.quote(event)
        url2 = (f'{base}?search=patient.reaction.reactionmeddrapt:"{event_enc}"{date_clause}'
                f'&count=patient.drug.openfda.generic_name.exact&limit=10')
        try:
            req_obj = urllib.request.Request(url2, headers={"User-Agent": "PVAtlas/0.1"})
            with urllib.request.urlopen(req_obj, timeout=20) as resp:
                data = json.loads(resp.read())
                results = data.get("results", [])
                if results:
                    parts.append(f"\nDrugs most reported with '{event}':")
                    for r in results[:10]:
                        marker = " ← suspect drug" if drug.lower() in r['term'].lower() else ""
                        parts.append(f"  - {r['term']}: {r['count']} reports{marker}")
        except Exception:
            pass

    if not parts:
        return f"(No FAERS data found for '{drug}'" + (f" + '{event}'" if event else "") + ")"
    return "\n".join(parts)


@app.post("/retrieve_meddra")
async def retrieve_meddra(req: Dict[str, Any] = {}):
    """Look up MedDRA coding hierarchy for a medical term.
    Args: {"term": "adverse event term"}
    Uses KG nodes (meddra:XXXXX) for hierarchy, with semantic fallback.
    """
    term = req.get("term", "")
    if not term:
        return {"success": False, "text": "", "error": "term required"}

    async with get_semaphore():
        try:
            r = get_retriever()
            result = await asyncio.to_thread(_lookup_meddra_sync, r, term)
            # MedDRA is a dictionary, not a stream of dated records: the cutoff
            # is reported and filters nothing. The version of the dictionary is
            # what dates this answer, and it is fixed for the whole corpus.
            return {"success": True, "term": term, "text": result,
                    **_date_rule(req, "meddra")}
        except Exception as e:
            return {"success": False, "text": "", "error": str(e)[:200]}


def _lookup_meddra_sync(retriever, term: str) -> str:
    """Look up MedDRA term in KG and build hierarchy."""
    parts = []

    # Step 1: Resolve term to MedDRA node via CUI/semantic search
    node_ids, entities = retriever.get_node_ids_by_terms([term])

    meddra_entities = [e for e in entities if "meddra" in str(e.get("entity_id", "")).lower()
                       or "meddra" in str(e.get("entity_type", "")).lower()]

    if not meddra_entities:
        # Try semantic search on entity FAISS
        sem_results = retriever.retrieve_entity_by_query(term, entity_type=None, top_k=5)
        meddra_entities = [e for e in sem_results
                          if "meddra" in str(e.get("entity_id", "")).lower()]

    if meddra_entities:
        parts.append(f"MedDRA CODING for '{term}':")
        for e in meddra_entities[:3]:
            eid = e.get("entity_id", "")
            ename = e.get("node_name", e.get("name", eid))
            etype = e.get("entity_type", "")
            parts.append(f"  Preferred Term (PT): {ename}")
            parts.append(f"  MedDRA code: {eid}")
            if etype:
                parts.append(f"  Entity type: {etype}")

            # Try to get hierarchy from KG subgraph
            if eid and retriever._neo4j_driver is not None:
                try:
                    subgraph = retriever._get_subgraph_neo4j([eid], radius=2, max_nodes=20,
                                                             max_edges=30, simplify=True,
                                                             relation_types=None)
                    if subgraph:
                        nodes = subgraph.get("nodes", [])
                        edges = subgraph.get("edges", [])
                        # Find parent SOC/HLT/HLGT nodes
                        soc_nodes = [n for n in nodes if "soc" in str(n.get("node_type", "")).lower()
                                     or "system_organ_class" in str(n.get("node_type", "")).lower()]
                        hlt_nodes = [n for n in nodes if "hlt" in str(n.get("node_type", "")).lower()
                                     or "high_level" in str(n.get("node_type", "")).lower()]
                        if soc_nodes:
                            parts.append(f"  System Organ Class (SOC): {soc_nodes[0].get('title', soc_nodes[0].get('id', ''))}")
                        if hlt_nodes:
                            parts.append(f"  High Level Term (HLT): {hlt_nodes[0].get('title', hlt_nodes[0].get('id', ''))}")
                        if edges:
                            parts.append(f"  Related terms ({len(edges)} connections):")
                            for edge in edges[:5]:
                                parts.append(f"    - {edge.get('source', '')} → {edge.get('relation', '')} → {edge.get('target', '')}")
                except Exception:
                    pass
    else:
        # Fallback: just show what we found in KG
        if entities:
            parts.append(f"MedDRA lookup for '{term}' (approximate):")
            for e in entities[:3]:
                parts.append(f"  - {e.get('node_name', e.get('entity_id', ''))}: {e.get('entity_type', '')}")
        else:
            parts.append(f"(No MedDRA coding found for '{term}'. Term may need different phrasing.)")

    return "\n".join(parts) if parts else f"(No MedDRA data for '{term}')"


def main(serve: bool = True):
    """Build the retriever and (optionally) start the server.

    serve=False is used by the uvicorn multi-worker startup hook: forked workers import this
    module but never execute __main__, so they must re-run the SAME initialisation to populate
    the module-global _retriever. Without it every worker answered 503 "Retriever not
    initialized" — which is why UVICORN_WORKERS>1 never worked in this project.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    global _retriever, _concurrent_semaphore
    parser = argparse.ArgumentParser(description="PVAtlas Query Server")
    parser.add_argument("--index_dir", type=str, default=os.getenv("INDEX_DIR", ""),
                        help="PVAtlas index directory (e.g. .../PVAtlas)")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8010")))
    parser.add_argument("--host", type=str, default=os.getenv("HOST", "0.0.0.0"))
    parser.add_argument("--workers", type=int, default=int(os.getenv("UVICORN_WORKERS", "1")),
                        help="Uvicorn workers. More than one raises throughput, at one copy of every index per process")
    parser.add_argument("--max_concurrent", type=int, default=int(os.getenv("MAX_CONCURRENT_RETRIEVALS", "32")),
                        help="Max concurrent retrieval requests (semaphore). Default 32")
    parser.add_argument("--cache_path", type=str, default=os.getenv("CACHE_PATH", ""),
                        help="Optional embedding cache pkl")
    # default to MedCPT-Query-Encoder (768-d) to match the FAISS
    # indices in INDEX_DIR. The v4 default `all-MiniLM-L6-v2` was 384-d and
    # mismatched the 768-d section/guideline/entity indices.
    parser.add_argument("--embedding_model", type=str,
                        default=os.getenv("EMBEDDING_MODEL", "ncbi/MedCPT-Query-Encoder"))
    parser.add_argument("--kg_path", type=str, default=os.getenv("KG_PATH", ""),
                        help="Optional path to KG gpickle for subgraph API (default: index_dir/kg_with_guidelines.gpickle)")
    parser.add_argument("--faiss_gpu", action="store_true", default=True,
                        help="Load FAISS index on GPU for faster search (default: True; requires faiss-gpu)")
    parser.add_argument("--no_faiss_gpu", action="store_false", dest="faiss_gpu",
                        help="Disable FAISS GPU (use CPU)")
    parser.add_argument("--embedding_gpu", action="store_true", default=True,
                        help="Run embedding and cross-encoder on GPU when CUDA available (default: True)")
    parser.add_argument("--no_embedding_gpu", action="store_false", dest="embedding_gpu",
                        help="Force embedding/cross-encoder on CPU")
    parser.add_argument("--no_kg", action="store_true",
                        help="Do not load kg_with_guidelines.gpickle (faster startup; subgraph and graph_coherence APIs will return empty/error)")
    parser.add_argument("--umls_api_key", type=str, default=os.getenv("UMLS_API_KEY", ""),
                        help="UMLS API key for term->CUI resolution (or set UMLS_API_KEY); omit to use KG-based term->CUI")
    parser.add_argument("--umls_base_url", type=str, default=os.getenv("UMLS_BASE_URL", ""),
                        help="UMLS search API base URL (default: uts-ws.nlm.nih.gov/rest/search/current)")
    parser.add_argument("--no_scispacy", action="store_true",
                        help="Disable scispaCy for term->CUI (use UMLS API or KG only)")
    parser.add_argument("--scispacy_model", type=str, default=os.getenv("SCISPACY_MODEL", "en_core_sci_sm"),
                        help="scispaCy model for EntityLinker (default: en_core_sci_sm)")
    parser.add_argument("--neo4j_uri", type=str, default=os.getenv("NEO4J_URI", ""),
                        help="Neo4j URI for subgraph (e.g. bolt://localhost:7687); if set, KG is not loaded and subgraph uses Neo4j")
    parser.add_argument("--neo4j_user", type=str, default=os.getenv("NEO4J_USER", "neo4j"))
    parser.add_argument("--neo4j_password", type=str, default=os.getenv("NEO4J_PASSWORD", ""))
    parser.add_argument("--no_hybrid_section", action="store_true",
                        help="Disable hybrid section retrieval (default: hybrid on = BM25+FAISS+cross-encoder rerank). Or set USE_HYBRID_SECTION=0")
    parser.add_argument("--cross_encoder_model", type=str, default=os.getenv("CROSS_ENCODER_MODEL", "ncbi/MedCPT-Cross-Encoder"),
                        help="Cross-encoder model for rerank (default: ncbi/MedCPT-Cross-Encoder). Empty to disable rerank.")
    args = parser.parse_args()

    if not args.index_dir or not Path(args.index_dir).exists():
        print(f"[ERROR] index_dir must exist: {args.index_dir}")
        sys.exit(1)

    cache_path = args.cache_path or str(Path(args.index_dir) / "embedding_cache.pkl")
    if not Path(cache_path).exists():
        cache_path = None

    kg_path = args.kg_path or str(Path(args.index_dir) / "kg_with_guidelines.gpickle")

    global _concurrent_limit, _retriever
    _concurrent_limit = args.max_concurrent

    _retriever = PVAtlasRetriever(
        index_dir=args.index_dir,
        embedding_model=args.embedding_model,
        cache_path=cache_path,
        kg_path=kg_path,
        use_faiss_gpu=args.faiss_gpu,
        load_kg=not args.no_kg,
        umls_api_key=args.umls_api_key or None,
        umls_base_url=args.umls_base_url or None,
        use_scispacy=not getattr(args, "no_scispacy", False),
        scispacy_model=args.scispacy_model or None,
        neo4j_uri=args.neo4j_uri or None,
        neo4j_user=args.neo4j_user or None,
        neo4j_password=args.neo4j_password or None,
        use_hybrid_section=not getattr(args, "no_hybrid_section", False),
        cross_encoder_model=getattr(args, "cross_encoder_model", None) or None,
    )
    print(f"[INFO] PVAtlas retriever loaded: {_retriever.status()}")

    # ── Load precision indexes (optional — enhances /match_guidelines) ──
    _idx_dir = Path(args.index_dir)
    _precision_loaded = []

    # Guideline description FAISS
    _gl_faiss_path = _idx_dir / "guideline_description_faiss.index"
    _gl_faiss_map_path = _idx_dir / "guideline_description_faiss_id_map.pkl"
    if _gl_faiss_path.exists() and _gl_faiss_map_path.exists():
        try:
            import faiss as _faiss
            _retriever._gl_desc_faiss = _faiss.read_index(str(_gl_faiss_path))
            with open(_gl_faiss_map_path, "rb") as _f:
                _retriever._gl_desc_faiss_id_map = pickle.load(_f)
            _precision_loaded.append(f"guideline_description_faiss ({_retriever._gl_desc_faiss.ntotal} guidelines)")
        except Exception as _e:
            print(f"[WARN] Failed to load guideline_description_faiss: {_e}")

    # PV keyword index
    _pv_kw_path = _idx_dir / "pv_keyword_index.pkl"
    if _pv_kw_path.exists():
        try:
            with open(_pv_kw_path, "rb") as _f:
                _retriever._pv_keyword_index = pickle.load(_f)
            _n_kw = _retriever._pv_keyword_index.get("num_keywords", 0)
            _precision_loaded.append(f"pv_keyword_index ({_n_kw} keywords)")
        except Exception as _e:
            print(f"[WARN] Failed to load pv_keyword_index: {_e}")

    # Section title BM25
    _title_bm25_path = _idx_dir / "section_title_bm25.pkl"
    if _title_bm25_path.exists():
        try:
            with open(_title_bm25_path, "rb") as _f:
                _retriever._section_title_bm25 = pickle.load(_f)
            _n_titles = len(_retriever._section_title_bm25.get("section_ids", []))
            _precision_loaded.append(f"section_title_bm25 ({_n_titles} titles)")
        except Exception as _e:
            print(f"[WARN] Failed to load section_title_bm25: {_e}")

    # Guideline task relevance
    _task_rel_path = _idx_dir / "guideline_task_relevance.pkl"
    if _task_rel_path.exists():
        try:
            with open(_task_rel_path, "rb") as _f:
                _retriever._guideline_task_relevance = pickle.load(_f)
            _n_tasks = len(_retriever._guideline_task_relevance)
            _precision_loaded.append(f"guideline_task_relevance ({_n_tasks} tasks)")
        except Exception as _e:
            print(f"[WARN] Failed to load guideline_task_relevance: {_e}")

    # Drug mention index
    _drug_mention_path = _idx_dir / "drug_mention_index.pkl"
    if _drug_mention_path.exists():
        try:
            with open(_drug_mention_path, "rb") as _f:
                _retriever._drug_mention_index = pickle.load(_f)
            _n_drugs = _retriever._drug_mention_index.get("num_drugs_found", 0)
            _precision_loaded.append(f"drug_mention_index ({_n_drugs} drugs)")
        except Exception as _e:
            print(f"[WARN] Failed to load drug_mention_index: {_e}")

    if _precision_loaded:
        print(f"[INFO] precision indexes loaded: {', '.join(_precision_loaded)}")
    else:
        print(f"[INFO] No precision indexes found in {_idx_dir}. Run the guideline build to build them.")

    if _retriever.use_hybrid_section:
        rerank_note = f", cross-encoder rerank ({_retriever.cross_encoder_model_name})" if _retriever.cross_encoder_model_name else ", score fusion 0.6*dense+0.4*bm25"
        print(f"[INFO] Section retrieval: hybrid (BM25 + FAISS dual recall{rerank_note})")
    if _retriever._neo4j_driver is not None:
        print(f"[INFO] Subgraph: Neo4j (KG not loaded in memory, no torch)")
    if _retriever._use_scispacy:
        print(f"[INFO] Term->CUI: scispaCy (local, model={_retriever._scispacy_model}); fallback: UMLS API")
    elif _retriever._umls_api_key:
        print(f"[INFO] Term->CUI: UMLS API ({_retriever._umls_base_url})")
    else:
        print(f"[INFO] Term->CUI: scispaCy or UMLS_API_KEY required (KG fallback disabled); install scispaCy or set UMLS_API_KEY")
    if args.no_kg:
        print(f"[INFO] KG not loaded (--no_kg); subgraph / graph_coherence will be unavailable.")
    print(f"[INFO] Max concurrent: {args.max_concurrent}, Workers: {args.workers}")

    # Pre-load ALL lazy components so first request isn't slow
    import time as _time
    _t0 = _time.perf_counter()
    print("[INFO] Pre-loading embedding model...")
    _retriever._get_query_embedding("warmup query")
    print(f"[INFO] Embedding model loaded in {_time.perf_counter() - _t0:.1f}s")

    _t1 = _time.perf_counter()
    print("[INFO] Pre-loading cross-encoder...")
    _retriever._get_cross_encoder()
    print(f"[INFO] Cross-encoder loaded in {_time.perf_counter() - _t1:.1f}s")

    _t2 = _time.perf_counter()
    print("[INFO] Pre-building BM25 index (374k sections)...")
    _retriever._build_bm25_index()
    print(f"[INFO] BM25 index built in {_time.perf_counter() - _t2:.1f}s")

    # eagerly spin up the request-coalescing batchers so first
    # concurrent request doesn't pay the worker-thread spawn cost mid-flight.
    _t_b = _time.perf_counter()
    try:
        _retriever._get_query_encoder_batcher()
        _retriever._get_rerank_batcher()
        _retriever._get_section_faiss_batcher()
        _retriever._get_entity_faiss_batcher()
        _retriever._get_gl_desc_faiss_batcher()
        print(f"[INFO] batchers spun up in {_time.perf_counter() - _t_b:.2f}s")
    except Exception as _e:
        print(f"[WARN] batcher spin-up failed: {_e!r}")

    # Do one real retrieval to warm up everything end-to-end
    _t3 = _time.perf_counter()
    print("[INFO] Warmup retrieval...")
    _retriever.retrieve_sections("seriousness criteria", top_k=3)
    print(f"[INFO] Warmup retrieval done in {_time.perf_counter() - _t3:.1f}s")
    print(f"[INFO] Total pre-load time: {_time.perf_counter() - _t0:.1f}s")

    # also install a SIGTERM/atexit hook so cache persistence
    # runs even when the FastAPI shutdown event isn't reached (e.g. SIGKILL is
    # NOT survivable; SIGTERM via slurm `scancel` IS).
    import atexit
    import signal as _signal

    def _persist_caches_once():
        if getattr(_persist_caches_once, "_done", False):
            return
        _persist_caches_once._done = True
        try:
            _retriever.save_embedding_cache_pickle()
        except Exception as _e:
            print(f"[atexit] embedding cache persist failed: {_e!r}")
        try:
            _retriever.shutdown_batchers()
        except Exception as _e:
            print(f"[atexit] batcher shutdown failed: {_e!r}")

    atexit.register(_persist_caches_once)

    def _sig_handler(_signum, _frame):
        print(f"[PVAtlas] got signal {_signum}; persisting caches and exiting")
        _persist_caches_once()
        # Re-raise default behaviour
        sys.exit(0)

    try:
        _signal.signal(_signal.SIGTERM, _sig_handler)
        _signal.signal(_signal.SIGINT, _sig_handler)
    except Exception:
        pass

    if not serve:
        # Called from the worker startup hook: initialisation is done, don't start a server.
        return

    print(f"[INFO] Starting server on {args.host}:{args.port}")
    if args.workers <= 1:
        uvicorn.run(app, host=args.host, port=args.port)
    else:
        # Two bugs used to make more than one worker unusable:
        #  1) the import string named a different module than the one running,
        #     so the workers loaded the wrong app or failed outright;
        #  2) _retriever is built in main(), and a forked worker only imports
        #     the module, so every worker had _retriever=None and answered 503.
        # Hence the module path below, and the argv handed to the worker
        # through the environment so the startup hook can build the retriever
        # in process.
        os.environ["PVATLAS_WORKER_ARGV"] = " ".join(shlex.quote(a) for a in sys.argv[1:])
        app_import = "pvatlas.server:app"
        uvicorn.run(app_import, host=args.host, port=args.port, workers=args.workers)


if __name__ == "__main__":
    main()
