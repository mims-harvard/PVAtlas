"""The retriever: two-stage guideline search, entity resolution and subgraphs.

Guideline search runs in two stages, so that a passage is always read inside
the guideline it belongs to. Stage one matches the query against a description
of each guideline and keeps the ten best, scoring the description, a keyword
match and the title. Stage two searches the sections of those ten and returns
the three best.

Stage two fuses two legs. BM25 runs over the section text, with PV synonyms
added to the query and stopwords removed, which applies to BM25 only. The
other leg embeds the query with MedCPT and scores each section against the
FAISS index of section vectors. The two scores are summed with weights, the
candidates are reranked by the MedCPT cross encoder, and the final score gives
the cross encoder the largest weight. A strong match in words or in meaning
can therefore bring a section into the candidates, and the cross encoder
decides the order.

Entity resolution goes term -> CUI -> node id, always through the concept, so
that a name, a node and a subgraph cannot disagree about which entity they
mean.

Four properties worth knowing:

  * The query encoder must match the index. The encoder dimension is asserted
    against index.d at load time, because a mismatch otherwise degrades
    silently into nonsense rankings.
  * Pre-rerank fusion is 0.7 dense and 0.3 BM25; the final fusion is 0.8 cross
    encoder, 0.15 dense, 0.05 BM25.
  * Candidates are over-fetched at three times top_k, then filtered by
    usefulness, then deduplicated, then truncated. Doing it in the other order
    returns short without saying so.
  * The region of the case filters stage one, and the date of the case bounds
    what any dated record may return.
"""

from __future__ import annotations

import hashlib
import json
import os
import pickle
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

try:
    from rank_bm25 import BM25Okapi

    BM25_AVAILABLE = True
except ImportError:
    BM25Okapi = None
    BM25_AVAILABLE = False

# request-coalescing batchers for rerank / query encoder / FAISS.
# Import is unconditional (no heavy deps); the batchers only spin up workers
# when the underlying model handles are present.
try:
    from .batching import (
        BlockingBatcher,
        build_faiss_batcher,
        build_query_encoder_batcher,
        build_rerank_batcher,
    )
    _BATCHED_RUNTIME_AVAILABLE = True
except Exception:  # pragma: no cover — defensive
    BlockingBatcher = None  # type: ignore
    build_faiss_batcher = build_query_encoder_batcher = build_rerank_batcher = None  # type: ignore
    _BATCHED_RUNTIME_AVAILABLE = False

try:
    from sentence_transformers import CrossEncoder, SentenceTransformer

    CROSS_ENCODER_AVAILABLE = True
except ImportError:
    SentenceTransformer = None
    CrossEncoder = None
    CROSS_ENCODER_AVAILABLE = False

try:
    import faiss

    FAISS_AVAILABLE = True
except ImportError:
    faiss = None
    FAISS_AVAILABLE = False

try:
    import spacy
    from scispacy.linking import EntityLinker

    _SCISPACY_AVAILABLE = True
except ImportError:
    spacy = None
    EntityLinker = None
    _SCISPACY_AVAILABLE = False

try:
    import neo4j

    NEO4J_AVAILABLE = True
except ImportError:
    neo4j = None
    NEO4J_AVAILABLE = False


DEFAULT_DRUG_SAFETY_RELATION_TYPES = [
    "has_section",
    "contains_guideline",
    "guideline_disease",
    "guideline_drug",
    "guideline_symptom",
    "contraindicates",
    "contraindication",
    "causes",
    "cause",
    "adverse_effect",
    "adverse_event",
    "adverse_reaction",
    "treats",
    "treat",
    "interacts_with",
    "interaction",
    "indicates",
    "indication",
    "may_cause",
    "side_effect",
    "associated_with",
    "related_to",
    "drug_disease",
    "disease_drug",
    "drug_phenotype",
    "phenotype_drug",
    "drug_symptom",
    "symptom_drug",
    "has_phenotype",
    "has_symptom",
    "symptom_of",
    "phenotype_of",
    "predisposes",
    "predisposition",
    "increases_risk_of",
    "risk_factor",
    "mechanism",
    "targets",
    "target",
    "metabolized_by",
    "metabolism",
    "pharmacokinetics",
    "pharmacodynamics",
    # Drug-drug interaction edges — the dominant relation for drug nodes in this KG
    # ("synergistic interaction", 273k edges). Was MISSING → the safety re-filter
    # dropped exactly the edges drug_interaction_assessment needs.
    "synergistic interaction",
    "synergistic_interaction",
    "synergistic",
    "antagonistic interaction",
    "antagonistic_interaction",
]

UMLS_SEARCH_BASE_URL = "https://uts-ws.nlm.nih.gov/rest/search/current"


def _json_serializable(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, (str, int, float, bool)):
        return True
    if isinstance(v, (list, tuple)):
        return all(_json_serializable(x) for x in v)
    if isinstance(v, dict):
        return all(_json_serializable(x) for x in v.values())
    return False


def _enrich_subgraph_node_names(subgraph: Dict[str, Any], entity_indexes: Dict[str, Any]) -> None:
    nodes = subgraph.get("nodes", [])
    if not nodes or not entity_indexes:
        return

    id_to_name: Dict[str, str] = {}
    for idx in entity_indexes.values():
        by_id = idx.get("by_id", {})
        for nid, info in by_id.items():
            if nid and nid not in id_to_name:
                name = info.get("node_name") or info.get("name") or info.get("label")
                if name:
                    id_to_name[nid] = str(name)

    for node in nodes:
        nid = node.get("id")
        if not nid:
            continue
        title = node.get("title") or node.get("node_name")
        if not title or str(title).strip() == str(nid).strip():
            real_name = id_to_name.get(nid)
            if real_name:
                node["title"] = real_name
                node["node_name"] = real_name



# Env-gated retrieval changes, all off by default: with nothing set, the
# behaviour is byte-identical to the default path.
#   PV_USEFUL_HARD=0    is_useful becomes a score penalty instead of a hard skip (D0).
#                       51% of sections (and 39.8% of our own gold sections) are is_useful=False
#                       and can never be returned today.
#   PV_USEFUL_PENALTY   size of that penalty on the fused score (default 0.05).
#   PV_SECTION_MINLEN   still hard-skip sections shorter than this (default 50) — the one rule
#                       the May-2026 judge was mechanically reliable on.
import os as _os_pv

_PV_USEFUL_HARD = _os_pv.getenv("PVATLAS_USEFUL_HARD", "1") == "1"
_PV_USEFUL_PENALTY = float(_os_pv.getenv("PVATLAS_USEFUL_PENALTY", "0.05"))
_PV_SECTION_MINLEN = int(_os_pv.getenv("PVATLAS_SECTION_MINLEN", "50"))


def _pv_skip_section(sec) -> bool:
    """True = drop this section outright."""
    if len((sec.get("text") or "")) < _PV_SECTION_MINLEN:
        return True
    if _PV_USEFUL_HARD and not sec.get("is_useful", True):
        return True
    return False


def _pv_useful_penalty(sec) -> float:
    """Score penalty applied when the hard gate is off and the judge flagged the section."""
    if _PV_USEFUL_HARD:
        return 0.0
    return 0.0 if sec.get("is_useful", True) else _PV_USEFUL_PENALTY


class PVAtlasRetriever:
    MAX_TERMS_TO_CUIS = 12
    MAX_CUIS_PER_TERM = 5
    MAX_TOTAL_CUIS = 24
    MAX_TOTAL_SEEDS = 12
    CACHE_MAX_TERMS_TO_CUIS = 50000
    CACHE_MAX_CUIS_TO_NODES = 50000
    CACHE_MAX_SUBGRAPH = 20000
    CACHE_MAX_SECTIONS = 20000
    # stage-1 LRU cap. KB doesn't churn during a server
    # lifetime so no TTL needed.
    CACHE_MAX_STAGE1 = 10000
    TERM_PREFIX_JOINERS = ("post", "pre", "non", "anti", "co")

    def __init__(
        self,
        index_dir: str,
        # default to MedCPT query encoder (768-d). All shipped PVAtlas
        # FAISS indices (section, guideline_description, entity) are 768-d, so the
        # old `all-MiniLM-L6-v2` (384-d) default produced a silent dim mismatch:
        # `index.search` would either ValueError or, worse, return junk. We also
        # assert dim parity after loading the section index (see _load_indices).
        embedding_model: str = "ncbi/MedCPT-Query-Encoder",
        cache_path: Optional[str] = None,
        use_faiss: bool = True,
        faiss_type: str = "Flat",
        kg_path: Optional[str] = None,
        use_faiss_gpu: bool = False,
        load_kg: bool = True,
        umls_api_key: Optional[str] = None,
        umls_base_url: Optional[str] = None,
        use_scispacy: bool = True,
        scispacy_model: Optional[str] = None,
        neo4j_uri: Optional[str] = None,
        neo4j_user: Optional[str] = None,
        neo4j_password: Optional[str] = None,
        use_hybrid_section: bool = True,
        cross_encoder_model: Optional[str] = "ncbi/MedCPT-Cross-Encoder",
    ):
        self.index_dir = Path(index_dir)
        hybrid_env = os.environ.get("USE_HYBRID_SECTION", "").strip().lower()
        if hybrid_env in ("1", "true", "yes"):
            self.use_hybrid_section = True
        elif hybrid_env in ("0", "false", "no"):
            self.use_hybrid_section = False
        else:
            self.use_hybrid_section = use_hybrid_section
        self.cross_encoder_model_name = (
            (cross_encoder_model or os.environ.get("CROSS_ENCODER_MODEL", "") or "").strip() or None
        )
        self.embedding_model_name = embedding_model
        self.cache_path = cache_path
        self.use_faiss = use_faiss and FAISS_AVAILABLE
        self.faiss_type = faiss_type
        self.kg_path = Path(kg_path) if kg_path else (self.index_dir / "kg_with_guidelines.gpickle")
        self.use_faiss_gpu = bool(use_faiss_gpu)

        uri = (neo4j_uri or os.environ.get("NEO4J_URI") or "").strip()
        self._neo4j_driver: Any = None
        if uri and NEO4J_AVAILABLE and neo4j is not None:
            try:
                user = (neo4j_user or os.environ.get("NEO4J_USER") or "neo4j").strip()
                password = (neo4j_password or os.environ.get("NEO4J_PASSWORD") or "").strip()
                self._neo4j_driver = neo4j.GraphDatabase.driver(uri, auth=(user, password))
            except Exception:
                self._neo4j_driver = None

        self.load_kg = bool(load_kg) and (self._neo4j_driver is None)
        self._umls_api_key = (umls_api_key or os.environ.get("UMLS_API_KEY") or "").strip()
        self._umls_base_url = (umls_base_url or os.environ.get("UMLS_BASE_URL") or UMLS_SEARCH_BASE_URL).rstrip("/")
        self._use_scispacy = bool(use_scispacy) and _SCISPACY_AVAILABLE
        self._scispacy_model = (scispacy_model or os.environ.get("SCISPACY_MODEL") or "en_core_sci_sm").strip()
        self._nlp_scispacy: Any = None
        self._scispacy_load_failed = False

        self.guideline_index: Dict[str, Any] = {}
        self.guideline_type_index: Dict[str, List[str]] = {}
        self.section_index: Dict[str, Any] = {}
        self.hierarchy_index: Dict[str, Any] = {}
        self.metadata_index: Dict[str, Any] = {}
        self.section_faiss_index = None
        self.section_faiss_id_map: Optional[Dict[str, Any]] = None
        self.embedding_model = None
        self.embedding_cache: Dict[str, np.ndarray] = {}
        self.entity_indexes: Dict[str, Dict[str, Any]] = {}
        self.entity_faiss_index = None
        self.entity_faiss_id_map: Optional[Dict[str, Any]] = None
        self._embed_lock = threading.Lock()
        self._bm25_index: Any = None
        self._bm25_section_id_to_idx: Dict[str, int] = {}
        self._bm25_section_ids_order: List[str] = []
        self._bm25_lock = threading.Lock()
        self._cross_encoder: Any = None
        self._cross_encoder_lock = threading.Lock()
        self._rerank_lock = threading.Lock()
        # request-coalescing batchers. Lazily built on first use.
        # When unavailable (import failed or model not yet loaded) the original
        # serial path is taken — never a hard dependency.
        self._rerank_batcher: Any = None
        self._rerank_batcher_lock = threading.Lock()
        self._qenc_batcher: Any = None
        self._qenc_batcher_lock = threading.Lock()
        self._section_faiss_batcher: Any = None
        self._section_faiss_batcher_lock = threading.Lock()
        self._entity_faiss_batcher: Any = None
        self._entity_faiss_batcher_lock = threading.Lock()
        self._gl_desc_faiss_batcher: Any = None
        self._gl_desc_faiss_batcher_lock = threading.Lock()
        # stage-1 (match_guidelines) LRU cache.
        # key = sha256((query, region_canon, guideline_type, organization))
        # val = list of guideline-match dicts (already deduped) ready to return.
        self._stage1_cache: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()
        self._stage1_cache_lock = threading.Lock()
        self._stage1_cache_hits = 0
        self._stage1_cache_misses = 0
        self._startup_warnings: List[str] = []
        self._cache_lock = threading.Lock()
        self._terms_to_cuis_cache: "OrderedDict[str, List[str]]" = OrderedDict()
        self._cuis_to_node_ids_cache: "OrderedDict[str, Tuple[List[str], List[Dict[str, Any]]]]" = OrderedDict()
        self._subgraph_cache: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self._section_cache: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()

        # Persistent disk cache for UMLS term→CUI lookups.
        # Required because: (1) UMLS REST API has ~20 req/s throttle, and
        # (2) each training / eval job restarts the server with empty
        # in-memory cache, causing thousands of duplicate API calls for the
        # same common drug/AE terms. Cache is content-addressed by sha256(term)
        # and safe to share across processes (each file is written atomically).
        self._umls_disk_cache_dir = os.environ.get(
            "UMLS_CACHE_DIR",
            str(Path(self.index_dir) / ".umls_cache"),
        )
        self._umls_disk_cache_enabled = True
        try:
            os.makedirs(self._umls_disk_cache_dir, exist_ok=True)
        except Exception:
            self._umls_disk_cache_enabled = False

        self._load_indices()
        self._validate_runtime_backends()

    def _umls_disk_key(self, term: str) -> str:
        norm = (term or "").strip().lower()
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]

    def _umls_disk_get(self, term: str) -> Optional[List[str]]:
        if not self._umls_disk_cache_enabled:
            return None
        path = os.path.join(self._umls_disk_cache_dir, f"{self._umls_disk_key(term)}.json")
        if not os.path.exists(path):
            return None
        try:
            with open(path) as f:
                d = json.load(f)
            # Only trust POSITIVE cache entries (list with ≥1 CUI). Negatives
            # are cheap to re-fetch and avoid poisoning from transient failures.
            cuis = d.get("cuis") or []
            if isinstance(cuis, list) and cuis:
                return cuis
        except Exception:
            pass
        return None

    def _umls_disk_set(self, term: str, cuis: List[str]) -> None:
        if not self._umls_disk_cache_enabled or not cuis:
            return  # Never persist empty results
        path = os.path.join(self._umls_disk_cache_dir, f"{self._umls_disk_key(term)}.json")
        tmp = path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump({"term": term, "cuis": cuis}, f)
            os.replace(tmp, path)  # atomic rename
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass

    def _cache_get(self, cache: "OrderedDict[str, Any]", key: str) -> Any:
        with self._cache_lock:
            if key not in cache:
                return None
            value = cache.pop(key)
            cache[key] = value
            return value

    def _cache_set(self, cache: "OrderedDict[str, Any]", key: str, value: Any, max_size: int) -> None:
        with self._cache_lock:
            if key in cache:
                cache.pop(key)
            cache[key] = value
            while len(cache) > max_size:
                cache.popitem(last=False)

    # ------------------------------------------------------------------ #
    # stage-1 LRU cache                                #
    # ------------------------------------------------------------------ #
    # Two-stage funnel's stage-1 is a guideline_description FAISS top-N
    # over a relatively small KB (~6.2k guidelines). Across an eval / RL
    # epoch the *same* (query, region, type, org) tuple recurs many times
    # (the model retries the same action with the same args several times
    # while reasoning). This cache turns recurrent stage-1 calls into a
    # dict lookup — typical 50-150 ms saved per repeat.
    def _stage1_cache_key(
        self,
        query: str,
        guideline_type: Optional[str],
        region: Any,
        organization: Optional[str],
    ) -> str:
        try:
            region_canon = self._canonicalize_region(region) if region else []
        except Exception:
            region_canon = []
        region_tag = ",".join(sorted(set(region_canon)))
        org_tag = (organization or "").strip().lower()
        gt_tag = (guideline_type or "").strip().lower()
        q_tag = (query or "").strip().lower()
        return self._stable_key("stage1", q_tag, gt_tag, region_tag, org_tag)

    def stage1_cache_lookup(
        self,
        query: str,
        guideline_type: Optional[str],
        region: Any,
        organization: Optional[str],
        top_n: int,
    ) -> Optional[List[Dict[str, Any]]]:
        key = self._stage1_cache_key(query, guideline_type, region, organization)
        with self._stage1_cache_lock:
            if key not in self._stage1_cache:
                self._stage1_cache_misses += 1
                return None
            v = self._stage1_cache[key]
            # Only treat as hit when the cached list is at least as long as
            # the caller asks for. A smaller cached list may have been truncated
            # by an earlier (lower top_n) call; re-running the impl yields a
            # potentially longer list at the same prefix.
            if len(v) < top_n:
                self._stage1_cache_misses += 1
                return None
            self._stage1_cache.pop(key)
            self._stage1_cache[key] = v  # move to end (LRU)
            self._stage1_cache_hits += 1
            return [dict(x) for x in v[:top_n]]

    def stage1_cache_store(
        self,
        query: str,
        guideline_type: Optional[str],
        region: Any,
        organization: Optional[str],
        results: List[Dict[str, Any]],
    ) -> None:
        if not results:
            return
        key = self._stage1_cache_key(query, guideline_type, region, organization)
        with self._stage1_cache_lock:
            # Keep the LONGER of (existing, new) so a later top_n=5 store
            # doesn't shrink a previous top_n=20 entry.
            existing = self._stage1_cache.get(key)
            if existing is not None and len(existing) >= len(results):
                # refresh LRU position only
                self._stage1_cache.pop(key)
                self._stage1_cache[key] = existing
                return
            if key in self._stage1_cache:
                self._stage1_cache.pop(key)
            self._stage1_cache[key] = [dict(x) for x in results]
            while len(self._stage1_cache) > self.CACHE_MAX_STAGE1:
                self._stage1_cache.popitem(last=False)

    def stage1_cache_stats(self) -> Dict[str, Any]:
        with self._stage1_cache_lock:
            total = self._stage1_cache_hits + self._stage1_cache_misses
            return {
                "size": len(self._stage1_cache),
                "hits": self._stage1_cache_hits,
                "misses": self._stage1_cache_misses,
                "hit_rate": (self._stage1_cache_hits / total) if total else 0.0,
            }

    @staticmethod
    def _stable_key(prefix: str, *parts: Any) -> str:
        raw = prefix + "\t" + "\t".join(json.dumps(p, sort_keys=True, ensure_ascii=False) for p in parts)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _load_pkl(self, name: str) -> Any:
        p = self.index_dir / name
        if not p.exists():
            return None
        with open(p, "rb") as f:
            return pickle.load(f)

    def _load_indices(self):
        self.guideline_index = self._load_pkl("guideline_index.pkl") or {}
        self.guideline_type_index = self._load_pkl("guideline_type_index.pkl") or {}
        self.section_index = self._load_pkl("section_index.pkl") or {}
        self.hierarchy_index = self._load_pkl("hierarchy_index.pkl") or {}
        self.metadata_index = self._load_pkl("metadata_index.pkl") or {}
        # Task → relevant-guideline score map (added 20260718). This asset shipped in
        # INDEX_DIR but was NEVER wired into retrieval — the model was semantic-searching
        # for compliance answers that live in a SPECIFIC guideline (e.g. case_validity →
        # the ICH/EMA "minimum ICSR criteria" guides, score 302). We load it as
        # {task_key: {guideline_id: raw_score}} and apply _task_boost() during section
        # scoring so the right guideline's sections float up. Confidence is encoded in the
        # raw score (case_validity ~300 = strong, expedited ~33 = weak → tiny boost), so
        # noisy low-score tasks fall back to plain semantic search automatically.
        self.task_guideline_scores: Dict[str, Dict[str, float]] = {}
        _tr = self._load_pkl("guideline_task_relevance.pkl") or {}
        if isinstance(_tr, dict):
            for _task_key, _entries in _tr.items():
                _d: Dict[str, float] = {}
                for _e in (_entries or []):
                    if not isinstance(_e, dict):
                        continue
                    _gid = _e.get("guideline_id")
                    _sc = _e.get("score")
                    if _gid and _sc is not None:
                        try:
                            _d[str(_gid)] = float(_sc)
                        except (TypeError, ValueError):
                            continue
                if _d:
                    self.task_guideline_scores[str(_task_key).strip().lower()] = _d
        if not isinstance(self.metadata_index, dict):
            self.metadata_index = {}

        self._build_metadata_region_scope_if_missing()
        self._build_guideline_type_index_if_missing()

        if self.cache_path and os.path.exists(self.cache_path):
            try:
                with open(self.cache_path, "rb") as f:
                    self.embedding_cache = pickle.load(f)
            except Exception:
                self.embedding_cache = {}

        # additionally warm from per-deployment cache pickle
        # at INDEX_DIR/_cache/embedding_cache.pkl. Does not overwrite entries
        # already loaded from `cache_path`. Survives server restart.
        self._load_embedding_cache_pickle()

        faiss_path = self.index_dir / f"section_embeddings_{self.faiss_type}.index"
        faiss_map_path = self.index_dir / f"section_embeddings_{self.faiss_type}_id_map.pkl"
        if self.use_faiss and faiss_path.exists() and faiss_map_path.exists() and faiss is not None:
            self.section_faiss_index = faiss.read_index(str(faiss_path))
            with open(faiss_map_path, "rb") as f:
                self.section_faiss_id_map = pickle.load(f)
            if self.use_faiss_gpu:
                self.section_faiss_index = self._faiss_cpu_to_gpu(self.section_faiss_index, "section")

        for name in [
            "drug_index",
            "disease_index",
            "symptom_index",
            "phenotype_index",
            "adverse_event_index",
            "lab_abnormality_index",
            "anatomy_index",
            "symptom_aggregated_index",
        ]:
            idx = self._load_pkl(f"{name}.pkl")
            if idx:
                self.entity_indexes[name] = idx

        ef_path = self.index_dir / "entity_faiss.index"
        ef_map_path = self.index_dir / "entity_faiss_id_map.pkl"
        if ef_path.exists() and ef_map_path.exists() and faiss is not None:
            self.entity_faiss_index = faiss.read_index(str(ef_path))
            with open(ef_map_path, "rb") as f:
                self.entity_faiss_id_map = pickle.load(f)
            if self.use_faiss_gpu:
                self.entity_faiss_index = self._faiss_cpu_to_gpu(self.entity_faiss_index, "entity")

    def _validate_runtime_backends(self) -> None:
        if not self.guideline_type_index:
            self._startup_warnings.append("guideline_type_index is empty; PV/clinical retrieval will use inferred fallback only.")
        if self._neo4j_driver is None:
            self._startup_warnings.append(
                "Neo4j is not configured; subgraph retrieval will return explicit errors instead of silent empty graphs."
            )

    # ------------------------------------------------------------------ #
    # embedding cache persistence                     #
    # ------------------------------------------------------------------ #
    # In-memory `embedding_cache` (sha256(query) -> 768-dim vector) used
    # to be cold after every restart. RL training (50k+ retriever calls
    # per run) and eval (~10k calls / 1550q sweep) overlap heavily on
    # common drug/AE phrasings, so a warm cache cuts the SentenceTransformer
    # encode cost on repeats from ~10ms to a dict lookup.
    _EMB_CACHE_PICKLE_NAME = "embedding_cache.pkl"
    _EMB_CACHE_MAX_ENTRIES = 50000

    def _embedding_cache_path(self) -> Optional[Path]:
        cache_dir = self._cache_dir()
        if cache_dir is None:
            return None
        return cache_dir / self._EMB_CACHE_PICKLE_NAME

    def _load_embedding_cache_pickle(self) -> None:
        p = self._embedding_cache_path()
        if p is None or not p.exists():
            return
        try:
            with open(p, "rb") as f:
                cached = pickle.load(f)
        except Exception as e:
            print(f"[PVAtlas][emb_cache] pickle load failed: {e!r}")
            return
        if not isinstance(cached, dict):
            return
        warmed = 0
        for h, vec in cached.items():
            if h in self.embedding_cache:
                continue
            try:
                self.embedding_cache[h] = np.asarray(vec, dtype=np.float32)
                warmed += 1
            except Exception:
                continue
        print(f"[PVAtlas][emb_cache] warmed {warmed} entries from {p}")

    def save_embedding_cache_pickle(self) -> None:
        """Persist (a capped LRU slice of) embedding_cache to disk.

        Intended to be called at server shutdown. Errors are swallowed —
        cache persistence is best-effort, not load-bearing for correctness.
        """
        p = self._embedding_cache_path()
        if p is None:
            return
        try:
            items = list(self.embedding_cache.items())
            if len(items) > self._EMB_CACHE_MAX_ENTRIES:
                items = items[-self._EMB_CACHE_MAX_ENTRIES:]  # keep most recent inserts
            payload = {h: np.asarray(v, dtype=np.float32) for h, v in items}
            tmp = str(p) + ".tmp"
            with open(tmp, "wb") as f:
                pickle.dump(payload, f, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(tmp, p)
            print(f"[PVAtlas][emb_cache] persisted {len(payload)} entries to {p}")
        except Exception as e:
            print(f"[PVAtlas][emb_cache] persist failed: {e!r}")

    # Organizations whose guidelines are disease-management / clinical only.
    # These are NEVER classified as PV regardless of their text content.
    _CLINICAL_ONLY_ORGS = frozenset({
        "nice", "nccn", "esmo", "uspstf", "aafp", "kdigo", "apa",
        "american academy of family physicians", "american psychological association",
    })

    # Strict PV keyword set.  A guideline must contain ≥1 of these in its
    # title+description to be classified as PV.  Terms are deliberately specific
    # to avoid pulling in disease management guidelines that merely mention
    # "adverse event" in passing.
    # Note: entries prefixed with r"\b" are compiled as regex word-boundary patterns
    # (see _classify_guideline_as_pv); others are matched as literal substrings.
    _PV_STRICT_KEYWORDS = (
        "pharmacovigilance",
        "gvp",
        "individual case safety report",
        "icsr",
        "ich e2a", "ich e2b", "ich e2c", "ich e2d", "ich e2e", "ich e2f",
        # bare E2x only for ICH org (handled below); avoid false hits on "e2b" in chemistry
        "expedited report",
        "periodic benefit-risk evaluation",
        "periodic safety update",
        "post-approval safety data management",
        "post-marketing safety",
        "post-market surveillance",
        "postmarketing safety",
        "signal detection in pharmacovigilance",
        "safety signal",
        "disproportionality",
        "adverse event reporting",
        "adverse drug reaction reporting",
        "reporting adverse drug reaction",
        "international reporting of adverse",
        "safety update report",
        "risk management plan",
        "psur",
        "pbrer",
        r"\bdsur\b",
        "susar",
        "medwatch",
        "vigibase",
        "vaccine safety surveillance",
        "vaccine pharmacovigilance",
        "standardised meddra queries",
        r"\bsmq\b",
        "meddra",
        "benefit-risk balance for marketed",
        "benefit-risk balance for medicinal",
        "monitoring and assessment of adverse drug",
        "management of safety information from clinical trials",
        "artificial intelligence in pharmacovigilance",
        "practical aspects of signal detection",
        "drug-induced liver injury",
        r"\bdili\b",
        "causality assessment",
        r"\brucam\b",
        r"\bnaranjo\b",
        "expectedness",
        "listedness",
        "seriousness criteria",
        "narrative writing",
        "cumulative glossary",
        "core clinical-safety information",
        "risk minimis",
        "vaccine safety communication",
        "electronic transmission of individual case",
        "harmonization of data fields for electronic transmission",
    )

    # For ICH guidelines specifically, also accept bare E2x codes in the title
    # (e.g. "E2A", "E2B(R3)") — these are unambiguously PV.
    _ICH_PV_TITLE_PATTERN = re.compile(
        r'\bE2[A-F]\b', re.IGNORECASE
    )

    # Pre-compiled regex patterns for _PV_STRICT_KEYWORDS entries that start with \b
    _PV_KEYWORD_PATTERNS: list = []  # populated lazily in _classify_guideline_as_pv

    @classmethod
    def _get_pv_patterns(cls) -> list:
        if not cls._PV_KEYWORD_PATTERNS:
            for kw in cls._PV_STRICT_KEYWORDS:
                if kw.startswith(r"\b"):
                    cls._PV_KEYWORD_PATTERNS.append(("re", re.compile(kw, re.IGNORECASE)))
                else:
                    cls._PV_KEYWORD_PATTERNS.append(("lit", kw))
        return cls._PV_KEYWORD_PATTERNS

    @classmethod
    def _classify_guideline_as_pv(cls, gid: str, meta: dict) -> bool:
        """
        Return True if a guideline should be classified as PV (pharmacovigilance).

        Rules (in order):
        1. If org is in CLINICAL_ONLY_ORGS → always clinical.
        2. Build search text from title + description + topic.
        3. If any PV_STRICT_KEYWORDS appears (literal or word-boundary regex) → PV.
        4. For ICH org: if title matches E2x pattern → PV.
        5. Otherwise → clinical.
        """
        org = (meta.get("organization") or "").strip().lower()
        if org in cls._CLINICAL_ONLY_ORGS:
            return False

        search_text = " ".join(
            str(meta.get(k, "") or "")
            for k in ("title", "description", "topic")
        ).lower()

        for kind, pat in cls._get_pv_patterns():
            if kind == "lit":
                if pat in search_text:
                    return True
            else:
                if pat.search(search_text):
                    return True

        # ICH org: also check for bare E2x codes in the original (cased) title
        if org == "ich":
            title_raw = str(meta.get("title", "") or "")
            if cls._ICH_PV_TITLE_PATTERN.search(title_raw):
                return True

        return False

    def _build_guideline_type_index_if_missing(self) -> None:
        pv_ids = self.guideline_type_index.get("pv_guideline_ids")
        clinical_ids = self.guideline_type_index.get("clinical_guideline_ids")
        if pv_ids and clinical_ids:
            return

        inferred_pv: List[str] = []
        inferred_clinical: List[str] = []

        for gid, meta in self.guideline_index.items():
            if self._classify_guideline_as_pv(gid, meta):
                inferred_pv.append(gid)
            else:
                inferred_clinical.append(gid)

        if not pv_ids:
            self.guideline_type_index["pv_guideline_ids"] = inferred_pv
        if not clinical_ids:
            self.guideline_type_index["clinical_guideline_ids"] = inferred_clinical
        print(f"[PVAtlasRetriever] guideline_type_index built: "
              f"{len(self.guideline_type_index.get('pv_guideline_ids',[]))} PV, "
              f"{len(self.guideline_type_index.get('clinical_guideline_ids',[]))} clinical")

    def _build_metadata_region_scope_if_missing(self) -> None:
        if not self.guideline_index:
            return
        by_region = self.metadata_index.get("by_region") if isinstance(self.metadata_index, dict) else None
        by_scope = self.metadata_index.get("by_scope") if isinstance(self.metadata_index, dict) else None
        need_region = not by_region or (isinstance(by_region, dict) and len(by_region) == 0)
        need_scope = not by_scope or (isinstance(by_scope, dict) and len(by_scope) == 0)
        if not need_region and not need_scope:
            return

        from collections import defaultdict

        if need_region:
            region_map = defaultdict(list)
            for gid, gl in self.guideline_index.items():
                region = (gl.get("region") or "").strip()
                if region:
                    region_map[region].append(gid)
            self.metadata_index["by_region"] = dict(region_map)

        if need_scope:
            scope_map = defaultdict(list)
            for gid, gl in self.guideline_index.items():
                scope = (gl.get("scope") or "").strip().lower()
                if scope:
                    scope_map[scope].append(gid)
            self.metadata_index["by_scope"] = dict(scope_map)

        pkl_path = self.index_dir / "metadata_index.pkl"
        try:
            with open(pkl_path, "wb") as f:
                pickle.dump(self.metadata_index, f)
        except OSError:
            pass

    def _faiss_cpu_to_gpu(self, index_cpu: Any, label: str = "index") -> Any:
        if faiss is None:
            return index_cpu
        try:
            num_gpus = getattr(faiss, "get_num_gpus", lambda: 0)()
            if num_gpus <= 0:
                return index_cpu
            res = faiss.StandardGpuResources()
            return faiss.index_cpu_to_gpu(res, 0, index_cpu)
        except Exception:
            return index_cpu

    # Common English stopwords that add noise to BM25 medical term matching.
    _BM25_STOPWORDS = frozenset({
        "a", "an", "the", "and", "or", "of", "in", "to", "for", "on", "at",
        "by", "with", "as", "is", "are", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "will", "would", "could",
        "should", "may", "might", "shall", "can", "that", "this", "these",
        "those", "which", "who", "what", "when", "where", "how", "not", "no",
        "from", "into", "through", "during", "whether", "if", "then", "than",
        "also", "its", "it", "they", "their", "there", "he", "she", "we",
        "you", "i", "my", "your", "our", "any", "all", "each", "both", "more",
        "such", "per", "up", "about", "after", "before", "between", "other",
    })

    @staticmethod
    def _bm25_tokenize(text: str) -> List[str]:
        if not text:
            return []
        tokens = re.findall(r"[a-zA-Z0-9]+", text.lower())
        # Remove stopwords; keep short tokens that are likely acronyms (e.g. "ich", "fda", "ema")
        # but skip single-character tokens.
        return [t for t in tokens if len(t) > 1 and t not in PVAtlasRetriever._BM25_STOPWORDS]

    # ------------------------------------------------------------------ #
    # PV query expansion                                                   #
    # Maps detected PV concept phrases (lowercase) → extra BM25 tokens.   #
    # Applied only to BM25 query; FAISS/cross-encoder use original query.  #
    # ------------------------------------------------------------------ #
    _PV_QUERY_EXPANSION_MAP: Dict[str, str] = {
        "serious adverse event": "SAE life-threatening hospitalization death disability congenital anomaly medically significant",
        "serious adverse drug reaction": "serious ADR fatal life-threatening hospitalization disability",
        "adverse event": "adverse drug reaction ADR undesirable effect side effect unwanted effect",
        "adverse drug reaction": "ADR adverse event undesirable effect side effect",
        "reporting timeline": "15-day 7-day expedited report initial submission clock start deadline",
        "expedited report": "15-day 7-day IND safety report SUSAR initial follow-up submission",
        "expectedness": "unexpected unlabeled not listed reference safety information SmPC IB RSI",
        "unexpected": "unlabeled not listed RSI IB SmPC reference safety information new finding",
        "causality": "causal assessment attribution probability WHO Naranjo RUCAM certain probable possible unlikely",
        "signal detection": "disproportionality PRR ROR EBGM MGPS statistical signal validated",
        "signal": "safety signal disproportionality PRR case series cluster reporting",
        "risk management": "RMP risk minimization minimisation additional risk minimization measure REMS",
        "psur": "periodic safety update report PBRER benefit-risk evaluation accumulative data",
        "pbrer": "periodic benefit-risk evaluation PSUR safety update review",
        "aggregate report": "PSUR PBRER DSUR aggregate safety data analysis cumulative review",
        "benefit risk": "benefit-risk PBRER aggregate assessment evaluation favourable unfavourable",
        "seriousness": "serious criteria life-threatening fatal hospitalization disability SAE",
        "susar": "suspected unexpected serious adverse reaction IND safety clinical trial",
        "icsr": "individual case safety report adverse event report MedWatch CIOMS I E2B",
        "medwatch": "FDA safety report 3500A ICSR adverse event spontaneous",
        "pharmacovigilance system": "PSMF GVP master file quality system EU",
        "gvp": "good pharmacovigilance practice EMA module guideline obligation",
        "meddra": "medical dictionary regulatory activities PT preferred term HLT LLT SMQ",
        "ich e2a": "expedited reporting clinical trial individual case safety report timeline",
        "ich e2b": "electronic transmission adverse event ICSR format R3",
        "ich e2c": "periodic benefit-risk evaluation aggregate safety PBRER",
        "ich e2d": "post-approval safety reporting definitions terminology",
        "ich e2e": "pharmacovigilance planning pre-approval development safety",
        "ich e2f": "development safety update report DSUR annual",
        "post-marketing": "post-approval spontaneous report pharmacovigilance surveillance spontaneous",
        "post marketing": "post-approval spontaneous reporting pharmacovigilance surveillance",
        "contraindication": "contraindicated absolute do not use forbidden prohibited",
        "drug interaction": "pharmacokinetic DDI CYP450 inhibitor inducer substrate interaction",
        "hepatotoxicity": "drug-induced liver injury DILI liver toxicity hepatic RUCAM",
        "dili": "drug-induced liver injury hepatotoxicity RUCAM causality liver",
        "label": "prescribing information SmPC IB reference safety information product insert",
        "labeling": "prescribing information SmPC IB reference safety information product label",
        "imputability": "causality attribution probability imputability assessment",
        "listedness": "listed unlisted reference safety information expectedness SmPC IB",
        "reference safety information": "RSI IB SmPC expectedness listed unlisted",
        "risk minimization": "RMP additional measure tool patient card educational material",
        "pharmacokinetics": "absorption distribution metabolism elimination half-life CYP",
        "renal impairment": "kidney function creatinine clearance GFR dose adjustment",
        "hepatic impairment": "liver function Child-Pugh dose adjustment hepatic",
        "pregnancy": "teratogenicity embryotoxicity fetal exposure pregnancy category",
        "off-label": "unapproved use indication not approved unauthorised",
        "clinical trial": "IND investigational new drug protocol safety monitoring SUSAR",
        "randomized controlled": "RCT placebo blinded controlled intervention efficacy",
        # --- eponym / named-framework bridging (surface terms absent from the
        # source text, so dense embeddings cannot map the eponym to the content).
        # These are applied to BOTH BM25 and the dense query (see _expand_pv_query
        # / _search_sections_hybrid). Keys are lowercase substring triggers. ---
        "rawlins": "classification adverse drug reaction type A type B type C type D type E "
                   "augmented dose-related bizarre idiosyncratic immunologic delayed chronic "
                   "end-of-use withdrawal failure of therapy",
        "thompson": "classification adverse drug reaction type A type B augmented bizarre idiosyncratic",
        "classification of adverse": "type A type B type C type D type E augmented dose-related "
                                     "bizarre idiosyncratic immunologic delayed chronic withdrawal",
        "type a reaction": "augmented dose-related predictable pharmacological exaggerated",
        "type b reaction": "bizarre idiosyncratic immunologic hypersensitivity unpredictable not dose-related",
        "adr type": "classification type A type B augmented bizarre idiosyncratic dose-related",
        "reaction type": "classification type A type B augmented bizarre idiosyncratic dose-related",
        "naranjo": "causality assessment algorithm probability score definite probable possible doubtful adverse drug reaction",
        "rucam": "roussel uclaf causality assessment method drug-induced liver injury DILI score",
        "who-umc": "world health organization causality categories certain probable possible unlikely conditional",
        "who umc": "world health organization causality categories certain probable possible unlikely conditional",
        "hartwig": "severity assessment scale adverse drug reaction mild moderate severe",
        "schumock": "preventability adverse drug reaction preventable not preventable criteria",
        "dechallenge": "drug withdrawal discontinuation reaction abates causality",
        "rechallenge": "drug reintroduction reaction recurs positive causality",
        "cioms": "council international organizations medical sciences case report form working group",
    }

    def _expand_pv_query(self, query: str) -> str:
        """
        Expand BM25 query with PV-specific synonyms.
        Only applied to BM25 (not FAISS/cross-encoder) to boost recall of
        relevant guideline sections that use different but equivalent terminology.
        """
        q_lower = query.lower()
        extra_tokens: List[str] = []
        for concept, expansion in self._PV_QUERY_EXPANSION_MAP.items():
            if concept in q_lower:
                extra_tokens.append(expansion)
        if not extra_tokens:
            return query
        return query + " " + " ".join(extra_tokens)

    # Eponym / named-framework triggers whose surface terms are ABSENT from the
    # source text (e.g. "Rawlins-Thompson" never appears in the section that
    # defines type A/B reactions). Dense (MedCPT) embeddings cannot bridge these,
    # so — unlike the general synonym map, which stays BM25-only to avoid diluting
    # well-matched dense queries — these expansions are also injected into the
    # dense query. Verified: doing so lifts gold-section dense recall on adr_type
    # from 0% to ~40% (alias_expand_experiment.py).
    _EPONYM_DENSE_KEYS: frozenset = frozenset({
        "rawlins", "thompson", "classification of adverse", "type a reaction",
        "type b reaction", "adr type", "reaction type", "naranjo", "rucam",
        "who-umc", "who umc", "hartwig", "schumock", "dechallenge", "rechallenge",
        "cioms", "meddra",
    })

    # Boilerplate/navigation section titles that carry no clinical/PV content.
    # Hard-skipped at output time (in addition to the is_useful soft flag, which
    # occasionally misses these) — fixes "boilerplate evidence" trace failures.
    import re as _re_mod
    _BOILERPLATE_TITLE_RE = _re_mod.compile(
        r"^\s*(table of contents|list of (participants|contributors|tables|figures)"
        r"|contributors?|acknowledge?ments?|preamble|references?|bibliography"
        r"|index|glossary|appendix\s*$|abbreviations|foreword|preface"
        r"|author information|conflicts? of interest|funding)\s*$", _re_mod.I)

    def _expand_query_for_dense(self, query: str) -> str:
        """Expand ONLY eponym/named-framework triggers into the dense query.
        No-op (returns query unchanged) when no eponym trigger is present, so
        ordinary semantic queries are unaffected."""
        q_lower = query.lower()
        extra = [self._PV_QUERY_EXPANSION_MAP[k]
                 for k in self._EPONYM_DENSE_KEYS if k in q_lower]
        if not extra:
            return query
        return query + " " + " ".join(extra)

    def _extract_key_sentences(
        self,
        text: str,
        query_emb: Optional[np.ndarray],
        n: int = 2,
    ) -> List[str]:
        """
        Extract top-n most relevant sentences from section text by cosine
        similarity to the query embedding. Falls back to first n sentences
        when embedding model is unavailable.
        """
        if not text:
            return []
        # Split into sentences (punctuation-aware)
        raw = re.split(r"(?<=[.!?])\s+|\n{2,}", text.strip())
        sentences = [s.strip() for s in raw if len(s.strip()) >= 25]
        if not sentences:
            return []
        if len(sentences) <= n or query_emb is None:
            return sentences[:n]
        try:
            with self._embed_lock:
                if self.embedding_model is None and SentenceTransformer is not None:
                    self.embedding_model = SentenceTransformer(self.embedding_model_name)
            if self.embedding_model is None:
                return sentences[:n]
            sent_embs = self.embedding_model.encode(
                sentences, normalize_embeddings=True, show_progress_bar=False
            )
        except Exception:
            return sentences[:n]
        q = query_emb / (np.linalg.norm(query_emb) + 1e-8)
        scores = np.dot(sent_embs, q.astype(np.float32))
        top_idx = sorted(np.argsort(-scores)[:n].tolist())
        return [sentences[i] for i in top_idx]

    def _deduplicate_sections(
        self,
        sections: List[Dict[str, Any]],
        jaccard_thresh: float = 0.62,
    ) -> List[Dict[str, Any]]:
        """
        Remove near-duplicate sections based on word-level Jaccard similarity.
        Keeps the highest-scoring version when duplicates are detected.
        """
        out: List[Dict[str, Any]] = []
        seen_word_sets: List[set] = []
        for sec in sections:
            text = (sec.get("text") or "").lower()
            words = set(re.findall(r"[a-z]{3,}", text))
            if len(words) < 8:
                out.append(sec)
                seen_word_sets.append(words)
                continue
            is_dup = any(
                len(words & ws) / max(len(words | ws), 1) >= jaccard_thresh
                for ws in seen_word_sets
                if ws
            )
            if not is_dup:
                out.append(sec)
                seen_word_sets.append(words)
        return out

    def _enforce_guideline_diversity(
        self,
        sections: List[Dict[str, Any]],
        max_per_guideline: int = 4,
        min_results: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        Cap sections per guideline so results span multiple guidelines.
        If capping leaves fewer than min_results, allow overflow to pad.
        """
        counts: Dict[str, int] = {}
        out: List[Dict[str, Any]] = []
        overflow: List[Dict[str, Any]] = []
        for sec in sections:
            gid = sec.get("guideline_id") or sec.get("guideline_node_id") or "__unknown__"
            cnt = counts.get(gid, 0)
            if cnt < max_per_guideline:
                out.append(sec)
                counts[gid] = cnt + 1
            else:
                overflow.append(sec)
        if len(out) < min_results:
            out.extend(overflow[: min_results - len(out)])
        return out

    # ------------------------------------------------------------------ #
    # persistent BM25 state                            #
    # ------------------------------------------------------------------ #
    # `BM25Okapi(tokenized_corpus)` on the 374k-section corpus runs in
    # ~30-60s (tokenisation dominates). It used to be rebuilt
    # lazily on first BM25-using request which forced the first eval call
    # (or the first RL training step) to absorb that latency. We now cache
    # both the tokenised corpus and the fitted BM25 state to disk under
    # `INDEX_DIR/_cache/` keyed by a stable hash of the section index
    # contents (section_id list + tokeniser version). On a corpus-identical
    # restart we skip tokenisation + BM25 fit entirely and load in ~1s.
    _BM25_PICKLE_NAME = "bm25_state.pkl"
    # Bump when tokeniser logic or BM25Okapi semantics change.
    _BM25_PICKLE_VERSION = 1

    def _cache_dir(self) -> Optional[Path]:
        """Return a writable cache dir under INDEX_DIR (or env-overridden)."""
        env = os.environ.get("PVATLAS_CACHE_DIR", "").strip()
        if env:
            p = Path(env)
        else:
            p = Path(self.index_dir) / "_cache"
        try:
            p.mkdir(parents=True, exist_ok=True)
            return p
        except Exception:
            return None

    def _bm25_corpus_signature(self) -> str:
        """Stable hash of (section_id list, BM25 logic version, stopwords).

        The hash MUST change if any of these change:
          - section_index keys (order matters for index positions)
          - tokeniser stopword set
          - pickle layout version
        It does NOT depend on the section *contents* — for that we'd have to
        scan the whole corpus, which defeats the purpose. The keyset hash
        catches add/remove of sections; if a section's text mutates without
        the keyset changing, the cached BM25 will be slightly stale but
        still valid — a deliberate trade-off for fast startup.
        """
        h = hashlib.sha256()
        h.update(f"v{self._BM25_PICKLE_VERSION}\n".encode())
        # Stopword set may change; bind it into the signature.
        sw = "\n".join(sorted(self._BM25_STOPWORDS)).encode()
        h.update(hashlib.sha256(sw).digest())
        # Section id list — order is the BM25 index position, so it matters.
        for sid in self.section_index.keys():
            h.update(sid.encode("utf-8"))
            h.update(b"\n")
        return h.hexdigest()[:24]

    def _build_bm25_index(self) -> bool:
        with self._bm25_lock:
            if self._bm25_index is not None:
                return True
            if not BM25_AVAILABLE or not self.section_index:
                return False

            t0 = time.perf_counter()
            cache_dir = self._cache_dir()
            sig = self._bm25_corpus_signature()
            pkl_path = (cache_dir / self._BM25_PICKLE_NAME) if cache_dir else None

            # Try to load
            if pkl_path is not None and pkl_path.exists():
                try:
                    with open(pkl_path, "rb") as f:
                        cached = pickle.load(f)
                    if (
                        isinstance(cached, dict)
                        and cached.get("signature") == sig
                        and cached.get("version") == self._BM25_PICKLE_VERSION
                        and isinstance(cached.get("section_ids_order"), list)
                        and cached.get("bm25") is not None
                    ):
                        self._bm25_index = cached["bm25"]
                        self._bm25_section_ids_order = cached["section_ids_order"]
                        self._bm25_section_id_to_idx = {
                            sid: i for i, sid in enumerate(self._bm25_section_ids_order)
                        }
                        elapsed = time.perf_counter() - t0
                        print(f"[PVAtlas][BM25] loaded from pickle in {elapsed:.2f}s "
                              f"(sig={sig}, n={len(self._bm25_section_ids_order)})")
                        return True
                    else:
                        print(f"[PVAtlas][BM25] pickle present but signature mismatch — rebuilding "
                              f"(have={cached.get('signature') if isinstance(cached, dict) else 'invalid'}, want={sig})")
                except Exception as e:
                    print(f"[PVAtlas][BM25] pickle load failed ({e!r}); rebuilding")

            # Build from scratch
            section_ids_order = list(self.section_index.keys())
            tokenized_corpus = []
            for sid in section_ids_order:
                sec = self.section_index.get(sid, {})
                raw = (sec.get("text", "") or "") + " " + (sec.get("title", "") or "")
                tokenized_corpus.append(self._bm25_tokenize(raw))
            self._bm25_index = BM25Okapi(tokenized_corpus)
            self._bm25_section_ids_order = section_ids_order
            self._bm25_section_id_to_idx = {sid: i for i, sid in enumerate(section_ids_order)}
            build_elapsed = time.perf_counter() - t0

            # Persist
            if pkl_path is not None:
                try:
                    tmp = str(pkl_path) + ".tmp"
                    with open(tmp, "wb") as f:
                        pickle.dump({
                            "version": self._BM25_PICKLE_VERSION,
                            "signature": sig,
                            "section_ids_order": section_ids_order,
                            "bm25": self._bm25_index,
                        }, f, protocol=pickle.HIGHEST_PROTOCOL)
                    os.replace(tmp, pkl_path)
                    print(f"[PVAtlas][BM25] built in {build_elapsed:.1f}s, persisted to {pkl_path}")
                except Exception as e:
                    print(f"[PVAtlas][BM25] built in {build_elapsed:.1f}s but pickle persist failed: {e!r}")
            else:
                print(f"[PVAtlas][BM25] built in {build_elapsed:.1f}s (no cache dir; not persisted)")
            return True

    def _get_cross_encoder(self) -> Any:
        if self.cross_encoder_model_name is None:
            return None
        with self._cross_encoder_lock:
            if self._cross_encoder is not None:
                return self._cross_encoder
            if not CROSS_ENCODER_AVAILABLE or CrossEncoder is None:
                return None
            try:
                self._cross_encoder = CrossEncoder(self.cross_encoder_model_name)
                return self._cross_encoder
            except Exception:
                self.cross_encoder_model_name = None
                return None

    # ------------------------------------------------------------------ #
    # lazy batcher constructors                              #
    # ------------------------------------------------------------------ #
    # Disabled when PVATLAS_NO_BATCH=1 (escape hatch for debugging).
    def _batched_enabled(self) -> bool:
        if not _BATCHED_RUNTIME_AVAILABLE:
            return False
        flag = os.environ.get("PVATLAS_NO_BATCH", "").strip().lower()
        if flag in ("1", "true", "yes"):
            return False
        return True

    def _get_rerank_batcher(self) -> Any:
        """Lazily build the request-coalescing rerank batcher.

        Returns None if the cross-encoder isn't loadable or batching is
        disabled. Existing call sites fall back to direct `ce.predict(...)`.
        """
        if not self._batched_enabled():
            return None
        if self._rerank_batcher is not None:
            return self._rerank_batcher
        ce = self._get_cross_encoder()
        if ce is None:
            return None
        with self._rerank_batcher_lock:
            if self._rerank_batcher is None:
                try:
                    wait_ms = int(os.environ.get("PVATLAS_RERANK_WAIT_MS", "12"))
                    max_b = int(os.environ.get("PVATLAS_RERANK_MAX_BATCH", "64"))
                    self._rerank_batcher = build_rerank_batcher(
                        ce, max_wait_ms=wait_ms, max_batch=max_b
                    )
                    print(f"[PVAtlas][batched] rerank batcher started (wait={wait_ms}ms, max={max_b})")
                except Exception as e:
                    print(f"[PVAtlas][batched] rerank batcher init failed: {e!r}")
                    self._rerank_batcher = None
            return self._rerank_batcher

    def _get_query_encoder_batcher(self) -> Any:
        if not self._batched_enabled():
            return None
        if self._qenc_batcher is not None:
            return self._qenc_batcher
        if self.embedding_model is None or SentenceTransformer is None:
            return None
        with self._qenc_batcher_lock:
            if self._qenc_batcher is None:
                try:
                    wait_ms = int(os.environ.get("PVATLAS_QENC_WAIT_MS", "10"))
                    max_b = int(os.environ.get("PVATLAS_QENC_MAX_BATCH", "64"))
                    self._qenc_batcher = build_query_encoder_batcher(
                        self.embedding_model, max_wait_ms=wait_ms, max_batch=max_b
                    )
                    print(f"[PVAtlas][batched] query-encoder batcher started (wait={wait_ms}ms, max={max_b})")
                except Exception as e:
                    print(f"[PVAtlas][batched] query-encoder batcher init failed: {e!r}")
                    self._qenc_batcher = None
            return self._qenc_batcher

    def _get_section_faiss_batcher(self) -> Any:
        if not self._batched_enabled():
            return None
        if self._section_faiss_batcher is not None:
            return self._section_faiss_batcher
        if self.section_faiss_index is None:
            return None
        with self._section_faiss_batcher_lock:
            if self._section_faiss_batcher is None:
                try:
                    wait_ms = int(os.environ.get("PVATLAS_FAISS_WAIT_MS", "10"))
                    max_b = int(os.environ.get("PVATLAS_FAISS_MAX_BATCH", "32"))
                    self._section_faiss_batcher = build_faiss_batcher(
                        self.section_faiss_index, default_k=64,
                        max_wait_ms=wait_ms, max_batch=max_b,
                    )
                    print(f"[PVAtlas][batched] section-faiss batcher started (wait={wait_ms}ms, max={max_b})")
                except Exception as e:
                    print(f"[PVAtlas][batched] section-faiss batcher init failed: {e!r}")
                    self._section_faiss_batcher = None
            return self._section_faiss_batcher

    def _get_entity_faiss_batcher(self) -> Any:
        if not self._batched_enabled():
            return None
        if self._entity_faiss_batcher is not None:
            return self._entity_faiss_batcher
        if self.entity_faiss_index is None:
            return None
        with self._entity_faiss_batcher_lock:
            if self._entity_faiss_batcher is None:
                try:
                    wait_ms = int(os.environ.get("PVATLAS_FAISS_WAIT_MS", "10"))
                    max_b = int(os.environ.get("PVATLAS_FAISS_MAX_BATCH", "32"))
                    self._entity_faiss_batcher = build_faiss_batcher(
                        self.entity_faiss_index, default_k=32,
                        max_wait_ms=wait_ms, max_batch=max_b,
                    )
                    print(f"[PVAtlas][batched] entity-faiss batcher started (wait={wait_ms}ms, max={max_b})")
                except Exception as e:
                    print(f"[PVAtlas][batched] entity-faiss batcher init failed: {e!r}")
                    self._entity_faiss_batcher = None
            return self._entity_faiss_batcher

    def _get_gl_desc_faiss_batcher(self) -> Any:
        """Optional: batcher around the stage-1 guideline-description FAISS,
        which is attached externally by server.py as `_gl_desc_faiss`. Used by
        Phase 2 FIX 4 to coalesce stage-1 queries across concurrent requests.
        """
        if not self._batched_enabled():
            return None
        if self._gl_desc_faiss_batcher is not None:
            return self._gl_desc_faiss_batcher
        idx = getattr(self, "_gl_desc_faiss", None)
        if idx is None:
            return None
        with self._gl_desc_faiss_batcher_lock:
            if self._gl_desc_faiss_batcher is None:
                try:
                    wait_ms = int(os.environ.get("PVATLAS_FAISS_WAIT_MS", "10"))
                    max_b = int(os.environ.get("PVATLAS_FAISS_MAX_BATCH", "32"))
                    self._gl_desc_faiss_batcher = build_faiss_batcher(
                        idx, default_k=80,
                        max_wait_ms=wait_ms, max_batch=max_b,
                    )
                    print(f"[PVAtlas][batched] guideline-desc-faiss batcher started (wait={wait_ms}ms, max={max_b})")
                except Exception as e:
                    print(f"[PVAtlas][batched] guideline-desc-faiss batcher init failed: {e!r}")
                    self._gl_desc_faiss_batcher = None
            return self._gl_desc_faiss_batcher

    def shutdown_batchers(self) -> None:
        for attr in (
            "_rerank_batcher",
            "_qenc_batcher",
            "_section_faiss_batcher",
            "_entity_faiss_batcher",
            "_gl_desc_faiss_batcher",
        ):
            b = getattr(self, attr, None)
            if b is not None:
                try:
                    b.shutdown()
                except Exception:
                    pass

    def _get_query_embedding(self, query: str) -> Optional[np.ndarray]:
        h = hashlib.sha256(query.encode("utf-8")).hexdigest()
        if h in self.embedding_cache:
            return np.array(self.embedding_cache[h], dtype=np.float32)
        if SentenceTransformer is None:
            return None
        # Ensure encoder is loaded (with dim-parity check). We never run the
        # actual encode under `_embed_lock` because we may delegate to the
        # batched runtime, which itself serialises via its worker thread.
        if self.embedding_model is None:
            with self._embed_lock:
                if self.embedding_model is None:
                    self.embedding_model = SentenceTransformer(self.embedding_model_name)
                    # Assert encoder dim matches FAISS index dim. We can
                    # only do this after the encoder lazily loads, so we check here
                    # exactly once (`_encoder_dim_checked`). Mismatch is fatal — the
                    # whole retrieval would silently return garbage if we let it
                    # proceed.
                    if not getattr(self, "_encoder_dim_checked", False):
                        try:
                            sample_emb = self.embedding_model.encode(
                                ["__dim_probe__"], convert_to_numpy=True
                            )[0]
                            enc_dim = int(sample_emb.shape[-1])
                            idx_dim = None
                            if self.section_faiss_index is not None:
                                idx_dim = int(self.section_faiss_index.d)
                            if idx_dim is not None and idx_dim != enc_dim:
                                msg = (
                                    f"[PVAtlas] FATAL: encoder dim ({enc_dim}) "
                                    f"!= section FAISS dim ({idx_dim}); model="
                                    f"{self.embedding_model_name}. Use a model whose "
                                    f"output dim matches your index (e.g. "
                                    f"ncbi/MedCPT-Query-Encoder → 768)."
                                )
                                self._startup_warnings.append(msg)
                                raise RuntimeError(msg)
                        finally:
                            self._encoder_dim_checked = True

        # Cache double-check (another thread may have populated it while we
        # were loading the encoder).
        if h in self.embedding_cache:
            return np.array(self.embedding_cache[h], dtype=np.float32)

        # prefer the request-coalescing batcher when up.
        batcher = self._get_query_encoder_batcher()
        emb: Optional[np.ndarray] = None
        if batcher is not None:
            try:
                emb = batcher.submit(query, n_rows=1, timeout=60.0)
                if emb is not None:
                    emb = np.asarray(emb, dtype=np.float32).reshape(-1)
            except Exception as e:
                print(f"[PVAtlas][batched] qenc submit fallback ({e!r})")
                emb = None
        if emb is None:
            # Fallback: serial encode under _embed_lock (the unbatched path).
            with self._embed_lock:
                if h in self.embedding_cache:
                    return np.array(self.embedding_cache[h], dtype=np.float32)
                emb = self.embedding_model.encode([query], convert_to_numpy=True)[0]
                emb = np.asarray(emb, dtype=np.float32)
        # Populate the cache (dicts are thread-safe for single-key set in CPython
        # GIL semantics; we accept rare double-writes for the same key).
        self.embedding_cache[h] = emb
        return np.array(emb, dtype=np.float32)

    # ------------------------------------------------------------------ #
    # batched FAISS helpers                            #
    # ------------------------------------------------------------------ #
    # These wrap the index.search(D, k) calls so concurrent retrieval
    # requests coalesce their queries into one stacked search. Fall back
    # to direct search when batcher is unavailable or fails — the call
    # site format (scores, indices) is identical to faiss.Index.search.
    def _faiss_section_search(self, q_emb_1d, k):
        b = self._get_section_faiss_batcher()
        q_emb_1d = np.ascontiguousarray(q_emb_1d, dtype=np.float32)
        if b is not None:
            try:
                return b.submit((q_emb_1d, int(k)), n_rows=1, timeout=60.0)
            except Exception as e:
                print(f"[PVAtlas][batched] section-faiss fallback ({e!r})")
        D = q_emb_1d.reshape(1, -1)
        return self.section_faiss_index.search(D, int(k))

    def _faiss_entity_search(self, q_emb_1d, k):
        b = self._get_entity_faiss_batcher()
        q_emb_1d = np.ascontiguousarray(q_emb_1d, dtype=np.float32)
        if b is not None:
            try:
                return b.submit((q_emb_1d, int(k)), n_rows=1, timeout=60.0)
            except Exception as e:
                print(f"[PVAtlas][batched] entity-faiss fallback ({e!r})")
        D = q_emb_1d.reshape(1, -1)
        return self.entity_faiss_index.search(D, int(k))

    def _faiss_gl_desc_search(self, q_emb_1d, k):
        b = self._get_gl_desc_faiss_batcher()
        q_emb_1d = np.ascontiguousarray(q_emb_1d, dtype=np.float32)
        if b is not None:
            try:
                return b.submit((q_emb_1d, int(k)), n_rows=1, timeout=60.0)
            except Exception as e:
                print(f"[PVAtlas][batched] guideline-desc-faiss fallback ({e!r})")
        idx = getattr(self, "_gl_desc_faiss", None)
        if idx is None:
            return None, None
        D = q_emb_1d.reshape(1, -1)
        return idx.search(D, int(k))

    def _search_sections(self, query: str, guideline_ids: List[str], top_k: int) -> List[Dict[str, Any]]:
        if not guideline_ids or not self.hierarchy_index:
            return []
        g2s = self.hierarchy_index.get("guideline_to_sections", {})
        candidate_section_ids = []
        for gid in guideline_ids:
            candidate_section_ids.extend(g2s.get(gid, []))
        if not candidate_section_ids:
            return []

        section_to_guideline = {}
        for gid in guideline_ids:
            for sid in g2s.get(gid, []):
                section_to_guideline[sid] = gid

        if self.section_faiss_index is not None and self.section_faiss_id_map is not None:
            q_emb = self._get_query_embedding(query)
            if q_emb is None:
                return self._fallback_section_search(candidate_section_ids, section_to_guideline, query, top_k)
            q_emb = q_emb / (np.linalg.norm(q_emb) + 1e-8)
            q_emb = q_emb.reshape(1, -1).astype(np.float32)
            sid_to_idx = self.section_faiss_id_map.get("section_id_to_index", {})
            idx_to_sid = self.section_faiss_id_map.get("section_index_to_id", [])
            candidate_idx = [sid_to_idx[sid] for sid in candidate_section_ids if sid in sid_to_idx]
            if not candidate_idx:
                return self._fallback_section_search(candidate_section_ids, section_to_guideline, query, top_k)
            k = min(top_k * 3, self.section_faiss_index.ntotal)
            # route through coalescing FAISS batcher.
            scores, indices = self._faiss_section_search(q_emb.reshape(-1), k)
            scores, indices = scores[0], indices[0]
            candidate_set = set(candidate_idx)
            idx_to_sid_map = {i: idx_to_sid[i] for i in range(len(idx_to_sid))}
            out = []
            for sc, idx in zip(scores, indices):
                if idx not in candidate_set:
                    continue
                sid = idx_to_sid_map.get(idx)
                if sid and sid in self.section_index:
                    gid = section_to_guideline.get(sid)
                    sec = self.section_index[sid]
                    # Soft-filter: skip sections judged not-useful by LLM judge.
                    # (an index without the is_useful field defaults to True)
                    if _pv_skip_section(sec):
                        continue
                    gl = self.guideline_index.get(gid, {})
                    out.append(self._section_result_item(sid, gid, sec, gl, float(sc)))
                    if len(out) >= top_k:
                        break
            return out
        return self._fallback_section_search(candidate_section_ids, section_to_guideline, query, top_k)

    # ----------------------------------------------------------------- #
    # by_organization weighted scoring             #
    # ----------------------------------------------------------------- #
    # For guideline-style actions we boost authoritative issuers in the
    # final fusion. Per-action rubric:
    #
    #   "clinical": NICE / USPSTF / AHA-tier > random PDFs
    #   "pv":       WHO / ICH / CIOMS > FDA/EMA > random
    #
    # Boost is a small additive term (+0.10 max for top tier, +0.05 for
    # 2nd tier). Default = 0 if issuer unknown. The score is normalized
    # so it sums on top of the rerank/dense/bm25 fusion (which is already
    # ~[0, 1.05]).
    # All 19 orgs present in the KB (verified by metadata_index `by_organization`):
    #   NICE(2219), WHO(1162), ICH(124), ESMO(100), NCCN(91), CIOMS(63), EMA(62),
    #   USPSTF(47), NIH(37), JCQHC(34), FDA(28), AAFP(25), TGA(21), KDIGO(16),
    #   MHRA(16), APA(11), NMPA(11), PPB_KE(8), PMDA(3)
    # Boosts split by action kind: clinical-guideline actions prefer professional
    # societies, PV actions prefer regulators + global PV standards.
    _ORG_BOOST_CLINICAL = {
        # Tier S — flagship clinical guideline societies (US/UK/EU)
        "nice": 0.10, "uspstf": 0.10, "nccn": 0.10, "esmo": 0.10,
        "kdigo": 0.08, "nih": 0.08,           # NIH NIH-issued clinical syntheses
        # Tier A — specialty societies + national bodies
        "aafp": 0.05, "apa": 0.05, "jcqhc": 0.05,
        # Forward-compatibility: common clinical societies that may appear
        # if KB is extended. Same tier-S treatment as their peers.
        "aha": 0.10, "acc": 0.10, "ada": 0.10, "atsdr": 0.06, "rcp": 0.08,
        "rcog": 0.08, "nhs": 0.06,
    }
    _ORG_BOOST_PV = {
        # Tier S — global PV standards
        "who": 0.10, "ich": 0.10, "cioms": 0.10,
        # Tier S — major national regulators (US/EU/UK/Japan/China/Australia/Canada)
        "ema": 0.08, "fda": 0.08, "mhra": 0.08, "tga": 0.07,
        "pmda": 0.07, "nmpa": 0.06,
        # Tier A — other national PV agencies / authorities
        "ppb_ke": 0.05,                       # Pharmacy and Poisons Board, Kenya
        "ppb": 0.05,                          # PPB short form (catch alt naming)
        # NIH appears in PV via NIDA / NIAAA syntheses
        "nih": 0.05,
        # Forward-compatibility: common PV agencies not yet in KB but may appear
        "anvisa": 0.06, "ansm": 0.06, "aifa": 0.06, "bfarm": 0.06,
        "aemps": 0.06, "swissmedic": 0.06, "health canada": 0.06, "hsa": 0.05,
        "cdsco": 0.05, "kfda": 0.05, "mfds": 0.05,
    }

    # ----------------------------------------------------------------- #
    # Sibling guideline retrieval                  #
    # ----------------------------------------------------------------- #
    # After the 2-stage funnel returns top-K sections (each anchored to
    # some guideline G), find up to 3 OTHER guidelines that share G's
    # disease (via `metadata_index["by_disease"]`) and append the top-1
    # section from each. Siblings are marked `_sibling=True` so the
    # downstream formatter can render them as
    #     [G2] (guideline, sibling) ...
    # without changing the [Gi] citation prefix grammar.
    SIBLING_MAX_PARENTS = 2     # only expand from top-2 parents (cheap)
    SIBLING_PER_PARENT = 2      # ≤2 siblings per parent
    SIBLING_MAX_TOTAL = 3       # ≤3 sibling sections per call (cost cap)

    def _siblings_for_guideline(self, gid: str, k: int = 3) -> List[str]:
        """Find up to k OTHER guideline ids sharing disease/topic tags
        with `gid`. Excludes `gid` itself.
        """
        if not gid or not isinstance(self.metadata_index, dict):
            return []
        gl = self.guideline_index.get(gid) or {}
        # Source signals: disease (single str), topic (single str)
        candidates: "OrderedDict[str, None]" = OrderedDict()
        by_disease = self.metadata_index.get("by_disease") or {}
        by_topic = self.metadata_index.get("by_topic") or {}

        def _add_from(key_to_ids: Dict[str, Any], key: Any) -> None:
            if not key:
                return
            if isinstance(key, (list, tuple, set)):
                for x in key:
                    _add_from(key_to_ids, x)
                return
            k_str = str(key).strip()
            if not k_str:
                return
            for sib in key_to_ids.get(k_str, []) or []:
                if sib != gid and sib not in candidates:
                    candidates[sib] = None
                    if len(candidates) >= k:
                        return

        _add_from(by_disease, gl.get("disease"))
        if len(candidates) < k:
            _add_from(by_topic, gl.get("topic"))
        return list(candidates.keys())[:k]

    def _append_sibling_sections(
        self,
        query: str,
        top_sections: List[Dict[str, Any]],
        top_k: int,
    ) -> List[Dict[str, Any]]:
        """For each of the top-N anchor sections, find up to
        SIBLING_PER_PARENT sibling guidelines on the same disease/topic
        and pull top-1 section from each. Returns the input list plus
        appended sibling sections, dedup'd by section id.

        Cost: ≤ SIBLING_MAX_PARENTS × SIBLING_PER_PARENT FAISS queries.
        """
        if not top_sections:
            return top_sections
        existing_sids = {s.get("section_id") for s in top_sections}
        existing_gids = {s.get("guideline_id") for s in top_sections}

        added: List[Dict[str, Any]] = []
        for parent in top_sections[: self.SIBLING_MAX_PARENTS]:
            if len(added) >= self.SIBLING_MAX_TOTAL:
                break
            parent_gid = parent.get("guideline_id")
            sib_gids = self._siblings_for_guideline(parent_gid, k=self.SIBLING_PER_PARENT * 2)
            # Skip siblings already present in the result.
            sib_gids = [g for g in sib_gids if g not in existing_gids]
            sib_gids = sib_gids[: self.SIBLING_PER_PARENT]
            for sib_gid in sib_gids:
                if len(added) >= self.SIBLING_MAX_TOTAL:
                    break
                # Cheap: 1 hybrid section query restricted to this single
                # sibling guideline, take top-1.
                try:
                    if self.use_hybrid_section:
                        sibling_secs = self._search_sections_hybrid(query, [sib_gid], top_k=1)
                    else:
                        sibling_secs = self._search_sections(query, [sib_gid], top_k=1)
                except Exception:
                    sibling_secs = []
                for s in sibling_secs[:1]:
                    sid = s.get("section_id")
                    if not sid or sid in existing_sids:
                        continue
                    existing_sids.add(sid)
                    existing_gids.add(sib_gid)
                    s["_sibling"] = True
                    s["_sibling_parent_guideline_id"] = parent_gid
                    added.append(s)
        return list(top_sections) + added

    def _org_boost(self, guideline_id: str, kind: Optional[str]) -> float:
        """Return additive score boost for `guideline_id` under action `kind`
        ("clinical" | "pv" | None). Returns 0.0 if no boost applies.
        """
        if not kind or not guideline_id:
            return 0.0
        gl = self.guideline_index.get(guideline_id) or {}
        org = (gl.get("organization") or "").strip().lower()
        if not org:
            return 0.0
        rubric = self._ORG_BOOST_CLINICAL if kind == "clinical" else (
            self._ORG_BOOST_PV if kind == "pv" else None
        )
        if rubric is None:
            return 0.0
        return float(rubric.get(org, 0.0))

    # Task-relevance boost (added 20260718). Additive to the [0,1]-ish fused section
    # score, same magnitude family as _org_boost (0.06-0.10) but a bit stronger since a
    # task→guideline hit is more specific than an org tier. Scaled by raw relevance score
    # so high-confidence tasks (case_validity ~302) boost hard and noisy ones (expedited
    # ~33) barely nudge.
    TASK_BOOST_WEIGHT = 0.15
    TASK_SCORE_NORM = 150.0

    def _resolve_task_key(self, task: Optional[str]) -> Optional[str]:
        """Map a benchmark task_id (e.g. 'pregnancy_safety', 'signal_detection') to a
        task_guideline_scores key (e.g. 'pregnancy', 'signal'). Exact match first, then
        substring either direction. None if no confident match."""
        if not task:
            return None
        t = str(task).strip().lower()
        keys = self.task_guideline_scores
        if not keys:
            return None
        if t in keys:
            return t
        # longest key that is a substring of the task id (or vice versa) wins, so
        # 'signal_detection' -> 'signal', 'case_validity' -> 'case_validity'.
        best = None
        for k in keys:
            if k in t or t in k:
                if best is None or len(k) > len(best):
                    best = k
        return best

    def _task_boost(self, guideline_id: Optional[str], task: Optional[str]) -> float:
        """Additive boost for `guideline_id` given the current `task`. 0.0 if the task is
        unknown / not in the map / this guideline isn't task-relevant."""
        if not task or not guideline_id or not self.task_guideline_scores:
            return 0.0
        tk = self._resolve_task_key(task)
        if not tk:
            return 0.0
        sc = self.task_guideline_scores.get(tk, {}).get(str(guideline_id))
        if not sc:
            return 0.0
        return self.TASK_BOOST_WEIGHT * min(1.0, float(sc) / self.TASK_SCORE_NORM)

    def _search_sections_hybrid(
        self,
        query: str,
        guideline_ids: List[str],
        top_k: int,
        bm25_top: int = 50,
        faiss_top: int = 50,
        rerank_weight: float = 0.8,
        dense_weight: float = 0.15,
        bm25_weight: float = 0.05,
        rerank_max_chars: int = 4000,
        bm25_query: Optional[str] = None,
        org_boost_kind: Optional[str] = None,
        task: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        if not guideline_ids or not self.hierarchy_index:
            return []
        g2s = self.hierarchy_index.get("guideline_to_sections", {})
        candidate_section_ids = []
        for gid in guideline_ids:
            candidate_section_ids.extend(g2s.get(gid, []))
        if not candidate_section_ids:
            return []

        section_to_guideline = {}
        for gid in guideline_ids:
            for sid in g2s.get(gid, []):
                section_to_guideline[sid] = gid

        bm25_scores_map: Dict[str, float] = {}
        _bm25_q = bm25_query if bm25_query else query
        if BM25_AVAILABLE and self._build_bm25_index():
            query_tokens = self._bm25_tokenize(_bm25_q)
            if query_tokens:
                # Map candidate section IDs to BM25 index positions
                candidate_indices = []
                candidate_sids = []
                for sid in candidate_section_ids:
                    idx = self._bm25_section_id_to_idx.get(sid)
                    if idx is not None:
                        candidate_indices.append(idx)
                        candidate_sids.append(sid)

                if candidate_indices:
                    # Use get_batch_scores to score ONLY candidates (not all 374K)
                    batch_scores = self._bm25_index.get_batch_scores(query_tokens, candidate_indices)
                    candidate_with_scores = [
                        (sid, float(sc))
                        for sid, sc in zip(candidate_sids, batch_scores)
                        if sc > 0
                    ]
                    candidate_with_scores.sort(key=lambda x: -x[1])
                    for sid, sc in candidate_with_scores[:bm25_top]:
                        bm25_scores_map[sid] = sc

        dense_scores_map: Dict[str, float] = {}
        if self.section_faiss_index is not None and self.section_faiss_id_map is not None:
            # eponym-bridged dense query (no-op unless an eponym trigger is present)
            q_emb = self._get_query_embedding(self._expand_query_for_dense(query))
            if q_emb is not None:
                q_emb = q_emb / (np.linalg.norm(q_emb) + 1e-8)
                sid_to_idx = self.section_faiss_id_map.get("section_id_to_index", {})
                # Only score candidate sections — reconstruct embeddings, no full FAISS search
                for sid in candidate_section_ids:
                    if sid in sid_to_idx:
                        try:
                            sec_emb = self.section_faiss_index.reconstruct(sid_to_idx[sid])
                            sec_emb = sec_emb / (np.linalg.norm(sec_emb) + 1e-8)
                            dense_scores_map[sid] = float(np.dot(q_emb, sec_emb))
                        except Exception:
                            pass

        merged_sids = list(set(bm25_scores_map.keys()) | set(dense_scores_map.keys()))
        if not merged_sids:
            return self._search_sections(query, guideline_ids, top_k)

        max_dense = max(dense_scores_map.values()) if dense_scores_map else 1.0
        max_bm25 = max(bm25_scores_map.values()) if bm25_scores_map else 1.0
        if max_dense <= 0:
            max_dense = 1.0
        if max_bm25 <= 0:
            max_bm25 = 1.0

        # pre-rerank fusion now 0.7 dense / 0.3 BM25 (was 0.5/0.5).
        # MedCPT dense already does decent semantic match for biomedical text,
        # so weighting it higher pulls more relevant candidates into the top-20
        # window before the (expensive) cross-encoder pass. Final fusion below
        # remains 0.8 rerank / 0.15 dense / 0.05 bm25.
        pre_scored = []
        for sid in merged_sids:
            d = dense_scores_map.get(sid, 0.0) / max_dense
            b = bm25_scores_map.get(sid, 0.0) / max_bm25
            pre_scored.append((sid, 0.7 * d + 0.3 * b))
        pre_scored.sort(key=lambda x: -x[1])
        # widen rerank pool 20->30 so semantically
        # relevant sections ranked just outside the old window still reach the
        # cross-encoder instead of being silently cut before reranking.
        rerank_sids = [sid for sid, _ in pre_scored[:30]]

        rerank_scores_map: Dict[str, float] = {}
        ce = self._get_cross_encoder()
        if ce is not None and rerank_sids:
            # The cross-encoder dominates the final score (weight 0.8). It must see the
            # SAME eponym-expanded query as dense recall — otherwise it re-scores against
            # the bare eponym (e.g. "Rawlins-Thompson") whose surface terms are absent
            # from the gold section text, and demotes the section back down (the bug that
            # made the earlier dense-only expansion a no-op end-to-end).
            ce_query = self._expand_query_for_dense(query)
            pairs = []
            for sid in rerank_sids:
                sec = self.section_index.get(sid, {})
                text = (sec.get("title", "") or "") + " " + (sec.get("text", "") or "")
                if len(text) > rerank_max_chars:
                    text = text[:rerank_max_chars] + "..."
                pairs.append((ce_query, text or " "))
            try:
                # route through coalescing batcher when up.
                # Falls back to direct CE call under _rerank_lock otherwise.
                rerank_batcher = self._get_rerank_batcher()
                if rerank_batcher is not None:
                    rerank_raw = rerank_batcher.submit(pairs, n_rows=len(pairs), timeout=60.0)
                else:
                    with self._rerank_lock:
                        rerank_raw = ce.predict(pairs)
                    if hasattr(rerank_raw, "tolist"):
                        rerank_raw = rerank_raw.tolist()
                for i, sid in enumerate(rerank_sids):
                    if i < len(rerank_raw):
                        rerank_scores_map[sid] = float(rerank_raw[i])
            except Exception:
                pass

        use_rerank = bool(rerank_scores_map)
        if use_rerank:
            max_rerank = max(rerank_scores_map.values()) if rerank_scores_map else 1.0
            min_rerank = min(rerank_scores_map.values()) if rerank_scores_map else 0.0
            if max_rerank <= min_rerank:
                max_rerank = min_rerank + 1.0
        else:
            rerank_weight, dense_weight, bm25_weight = 0.0, 0.6, 0.4

        fused = []
        for sid in rerank_sids:
            d = dense_scores_map.get(sid, 0.0) / max_dense
            b = bm25_scores_map.get(sid, 0.0) / max_bm25
            if use_rerank:
                r = (rerank_scores_map.get(sid, min_rerank) - min_rerank) / (max_rerank - min_rerank)
                final_score = rerank_weight * r + dense_weight * d + bm25_weight * b
            else:
                final_score = dense_weight * d + bm25_weight * b
            # additive org-boost (0.0 if no kind passed)
            gid_for_boost = section_to_guideline.get(sid) if (org_boost_kind or task) else None
            if org_boost_kind:
                final_score += self._org_boost(gid_for_boost, org_boost_kind)
            # 20260718: additive task-relevance boost (0.0 if task unknown / not relevant).
            # Floats up sections from the guideline(s) this task's answer actually lives in.
            if task:
                final_score += self._task_boost(gid_for_boost, task)
            fused.append((sid, final_score))
        fused.sort(key=lambda x: -x[1])

        out = []
        if not _PV_USEFUL_HARD:
            # D0: demote instead of dropping, then re-sort, so a flagged section can still win
            fused = sorted(((sid, sc - _pv_useful_penalty(self.section_index.get(sid, {})))
                            for sid, sc in fused), key=lambda x: -x[1])
        for sid, score in fused:  # iterate all; cap at top_k AFTER is_useful filter
            sec = self.section_index.get(sid, {})
            # Soft-filter: skip not-useful sections (absent in an older index)
            if _pv_skip_section(sec):
                continue
            # Hard-filter boilerplate/navigation titles the is_useful judge missed
            if self._BOILERPLATE_TITLE_RE.match((sec.get("title", "") or "").strip()):
                continue
            gid = section_to_guideline.get(sid)
            gl = self.guideline_index.get(gid, {})
            out.append(self._section_result_item(sid, gid, sec, gl, float(score)))
            if len(out) >= top_k:
                break
        # Attach top-2 key sentences per section for more informative evidence display
        q_emb_for_sents = self._get_query_embedding(query)
        for item in out:
            item["key_sentences"] = self._extract_key_sentences(
                item.get("text", ""), q_emb_for_sents, n=2
            )
        return out

    def _fallback_section_search(
        self,
        candidate_section_ids: List[str],
        section_to_guideline: Dict[str, str],
        query: str,
        top_k: int,
    ) -> List[Dict[str, Any]]:
        q_emb = self._get_query_embedding(query)
        if q_emb is None:
            return []
        q_emb = q_emb / (np.linalg.norm(q_emb) + 1e-8)
        scored = []
        for sid in candidate_section_ids:
            sec = self.section_index.get(sid, {})
            # Soft-filter: skip not-useful sections (absent in an older index)
            if _pv_skip_section(sec):
                continue
            emb = sec.get("embedding")
            if emb is None:
                continue
            emb = np.asarray(emb, dtype=np.float32)
            emb = emb / (np.linalg.norm(emb) + 1e-8)
            sc = np.dot(q_emb, emb)
            scored.append((sid, float(sc)))
        scored.sort(key=lambda x: -x[1])
        out = []
        for sid, sc in scored[:top_k]:
            gid = section_to_guideline.get(sid)
            sec = self.section_index.get(sid, {})
            gl = self.guideline_index.get(gid, {})
            out.append(self._section_result_item(sid, gid, sec, gl, sc))
        return out

    def _section_result_item(
        self,
        section_id: str,
        guideline_id: str,
        sec: Dict[str, Any],
        gl: Dict[str, Any],
        score: float,
    ) -> Dict[str, Any]:
        return {
            "section_id": section_id,
            "section_node_id": section_id,
            "guideline_id": guideline_id,
            "guideline_node_id": guideline_id,
            "text": sec.get("text", ""),
            "title": sec.get("title", ""),
            "section_path": sec.get("section_path", ""),
            "level": sec.get("level", 0),
            "pdf_url": sec.get("pdf_url", ""),
            "guideline_name": gl.get("title", guideline_id),
            "organization": gl.get("organization", ""),
            "description": gl.get("description", ""),
            "disease": gl.get("disease", ""),
            "topic": gl.get("topic", ""),
            "year": gl.get("year", ""),
            "keywords": gl.get("keywords", []) or [],
            "guideline_type": gl.get("guideline_type", ""),
            "region": gl.get("region", ""),
            "scope": gl.get("scope", ""),
            "score": score,
        }

    @staticmethod
    def _guideline_seed_ids_from_sections(
        sections: List[Dict[str, Any]],
        max_guidelines: int = 5,
        max_sections: int = 5,
    ) -> List[str]:
        seed_ids: List[str] = []
        seen: set = set()
        for sec in sections[:max_guidelines]:
            gid = str(sec.get("guideline_node_id") or sec.get("guideline_id") or "").strip()
            if gid and gid not in seen:
                seen.add(gid)
                seed_ids.append(gid)
        for sec in sections[:max_sections]:
            sid = str(sec.get("section_node_id") or sec.get("section_id") or "").strip()
            if sid and sid not in seen:
                seen.add(sid)
                seed_ids.append(sid)
        return seed_ids

    def _merge_multimodal_seed_ids(
        self,
        entity_seed_ids: List[str],
        sections: List[Dict[str, Any]],
        limit: Optional[int] = None,
    ) -> List[str]:
        limit = limit or self.MAX_TOTAL_SEEDS
        merged: List[str] = []
        seen: set = set()
        for nid in entity_seed_ids:
            nid = str(nid).strip()
            if nid and nid not in seen:
                seen.add(nid)
                merged.append(nid)
            if len(merged) >= limit:
                return merged
        for nid in self._guideline_seed_ids_from_sections(sections):
            if nid and nid not in seen:
                seen.add(nid)
                merged.append(nid)
            if len(merged) >= limit:
                break
        return merged

    def retrieve_pv_sections(self, query: str, top_k: int = 20) -> List[Dict[str, Any]]:
        pv_ids = self.guideline_type_index.get("pv_guideline_ids", [])
        if not pv_ids:
            return []
        if self.use_hybrid_section:
            return self._search_sections_hybrid(query, pv_ids, top_k)
        return self._search_sections(query, pv_ids, top_k)

    def retrieve_clinical_sections(self, query: str, top_k: int = 20) -> List[Dict[str, Any]]:
        clinical_ids = self.guideline_type_index.get("clinical_guideline_ids", [])
        if not clinical_ids:
            return []
        if self.use_hybrid_section:
            return self._search_sections_hybrid(query, clinical_ids, top_k)
        return self._search_sections(query, clinical_ids, top_k)

    # Minimum number of guideline IDs that must survive a metadata filter.
    # If the filter yields fewer than this, fall back to the unfiltered list so
    # we don't silently return empty results when region/scope metadata is sparse.
    _MIN_FILTER_IDS = 5

    # ----------------------------------------------------------------- #
    # Geographic normalization                     #
    # ----------------------------------------------------------------- #
    # The KB stores `region` in ≥12 different surface forms for the same
    # concept (e.g. for "European Region": EU, EU/EEA, European Region,
    # European Union, EEA, "{'origin': 'European Region', 'scope':
    # 'global'}", etc.). an earlier version matched a single literal — so
    # `region="EU"` missed the other 11 variants.
    #
    # We canonicalize every observed surface form (the raw key from
    # metadata_index["by_region"] and the caller-supplied region arg)
    # to a small set of tokens: {US, EU, UK, JAPAN, AUSTRALIA, CHINA,
    # AFRICA, WHO_AFRO, WHO_AMRO, WHO_EMRO, WHO_SEARO, WHO_WPRO, GLOBAL,
    # UNKNOWN}. WHO_* tokens are surfaced separately so a caller can
    # target specific WHO regions if desired; for the common case where
    # a guideline is tagged with multiple WHO regions, those still match
    # GLOBAL (see `_region_token_matches`).
    #
    # Acceptance:
    #   - `region="EU"` returns guidelines tagged under any of the
    #     EU-equivalent surface forms (EU, EU/EEA, "European Region",
    #     "European Union", "European Economic Area (EEA)",
    #     "{'origin': 'European Region', 'scope': 'global'}", etc.)
    #   - `region="US"` does NOT return a guideline tagged
    #     "{'origin': 'European Region', 'scope': 'global'}".
    # Two-tier matching strategy:
    #   Tier 1 (_REGION_CANON_PHRASES): multi-word phrase substring match
    #     — used first so e.g. "europe(an) region" wins over a stray "eu".
    #   Tier 2 (_REGION_CANON_WORDS): word-boundary regex match of short
    #     tokens like "eu", "us", "uk" — prevents false hits inside
    #     "Australia" → "US", "Europe" → "EU", etc.
    #
    # Ordering inside each tuple is checked in order; we stop at the
    # FIRST canonical token matched per input candidate.
    _REGION_CANON_PHRASES = (
        ("EU", (
            "european union / european economic area",
            "european union (eu/eea)",
            "european union (eu)",
            "european economic area (eea)",
            "european union",
            "european region",
            "eu/eea",
        )),
        ("UK", (
            "united kingdom",
            "great britain",
        )),
        ("US", (
            "united states of america",
            "united states",
            "north america region",
            "region of americas",
        )),
        ("JAPAN", ("japan",)),
        ("CHINA", ("china", "people's republic of china", "prc")),
        ("AUSTRALIA", ("australia",)),
        ("WHO_AFRO", (
            "africa region",
            "african region",
            "eastern africa region",
            "east africa region",
            "sub-saharan africa",
        )),
        ("WHO_AMRO", (
            "latin america region",
            "central america",
            "south america",
        )),
        ("WHO_EMRO", (
            "eastern mediterranean region",
            "middle east",
        )),
        ("WHO_SEARO", (
            "south-east asia region",
            "south east asia region",
            "southeast asia region",
            "asia-pacific region",
            "asian region",
        )),
        ("WHO_WPRO", (
            "western pacific region",
        )),
        # Individual countries — KB has these as `origin` values, OR a query may
        # specify them and we want robust matching even if KB doesn't yet have
        # a guideline tagged with that country.
        ("KENYA", ("kenya",)),
        ("CANADA", ("canada",)),
        ("INDIA", ("india", "bharat")),                      # SEARO sibling
        ("BRAZIL", ("brazil", "brasil")),                    # AMRO
        ("MEXICO", ("mexico", "méxico")),                    # AMRO
        ("ARGENTINA", ("argentina",)),                       # AMRO
        ("KOREA", ("south korea", "republic of korea", "korea")),  # WPRO
        ("SINGAPORE", ("singapore",)),                       # WPRO
        ("MALAYSIA", ("malaysia",)),                         # WPRO
        ("VIETNAM", ("vietnam", "viet nam")),                # WPRO
        ("THAILAND", ("thailand",)),                         # SEARO
        ("INDONESIA", ("indonesia",)),                       # SEARO
        ("PHILIPPINES", ("philippines",)),                   # WPRO
        ("GERMANY", ("germany", "deutschland")),             # EU member
        ("FRANCE", ("france",)),                             # EU member
        ("ITALY", ("italy", "italia")),                      # EU member
        ("SPAIN", ("spain", "españa")),                      # EU member
        ("NETHERLANDS", ("netherlands", "holland")),         # EU member
        ("SWEDEN", ("sweden", "sverige")),                   # EU member
        ("SWITZERLAND", ("switzerland", "swiss")),           # non-EU European
        ("NORWAY", ("norway",)),                             # EEA
        ("RUSSIA", ("russia", "russian federation")),        # EURO
        ("SOUTH_AFRICA", ("south africa",)),                 # AFRO
        ("NIGERIA", ("nigeria",)),                           # AFRO
        ("EGYPT", ("egypt",)),                               # EMRO
        ("SAUDI_ARABIA", ("saudi arabia",)),                 # EMRO
        ("ISRAEL", ("israel",)),                             # EMRO
        ("NEW_ZEALAND", ("new zealand", "aotearoa")),        # WPRO
        ("TAIWAN", ("taiwan", "republic of china (taiwan)")),
    )

    # Short tokens that need word-boundary matching to avoid false hits
    # inside larger words (e.g. "us" inside "australia"). Each entry is a
    # tuple of (canonical_token, regex). The regex is compiled lazily.
    _REGION_CANON_WORDS: tuple = (
        ("EU", re.compile(r"\b(?:eu|eea)\b", re.IGNORECASE)),
        ("UK", re.compile(r"\b(?:uk|gb)\b", re.IGNORECASE)),
        ("US", re.compile(r"\b(?:us|usa|americas?)\b", re.IGNORECASE)),
        ("GLOBAL", re.compile(r"\b(?:global|all|world|international|worldwide)\b", re.IGNORECASE)),
    )

    @classmethod
    def _canonicalize_region(cls, raw: Any) -> List[str]:
        """Map any region surface form to a list of canonical tokens.

        Accepts:
          * a plain string ("EU", "European Region", "United States")
          * a stringified dict ("{'origin': 'US', 'scope': 'local'}")
          * a real dict ({"origin": "US", "scope": "local"})
          * a dict with list origin ({"origin": ["US", "Canada"], ...})

        Returns a list of canonical tokens. Empty list = UNKNOWN/no
        constraint. WHO_* tokens are surfaced separately when a guideline
        is tagged under a specific WHO region; multi-region origins (e.g.
        ALL 6 WHO regions) ALSO canonicalize to GLOBAL.
        """
        if raw is None:
            return []
        # Unwrap real dicts and stringified dicts.
        candidates: List[str] = []
        if isinstance(raw, dict):
            origin = raw.get("origin")
            scope = raw.get("scope")
            if isinstance(origin, list):
                candidates.extend(str(x) for x in origin if x)
            elif origin is not None:
                candidates.append(str(origin))
            if isinstance(scope, str) and scope.strip().lower() == "global":
                candidates.append("GLOBAL")
        else:
            s = str(raw).strip()
            if not s:
                return []
            # Heuristic for stringified dict.
            if s.startswith("{") and s.endswith("}"):
                try:
                    import ast as _ast
                    parsed = _ast.literal_eval(s)
                    return cls._canonicalize_region(parsed)
                except Exception:
                    # Fall through to substring match on the raw string.
                    pass
            # Split commas / slashes for multi-region surface strings
            # like "European Region, North America Region".
            for piece in re.split(r"[,/]| and ", s):
                piece = piece.strip()
                if piece:
                    candidates.append(piece)

        out: List[str] = []
        seen: set = set()
        for cand in candidates:
            cand_l = cand.lower().strip()
            if not cand_l:
                continue
            matched = False
            # Tier 1: multi-word phrase substring match
            for token, subs in cls._REGION_CANON_PHRASES:
                for sub in subs:
                    if sub in cand_l:
                        if token not in seen:
                            seen.add(token)
                            out.append(token)
                        matched = True
                        break
                if matched:
                    break
            if matched:
                continue
            # Tier 2: word-boundary short-token match
            for token, pat in cls._REGION_CANON_WORDS:
                if pat.search(cand_l):
                    if token not in seen:
                        seen.add(token)
                        out.append(token)
                    break
        return out

    def _build_region_canonical_map(self) -> Dict[str, List[str]]:
        """Lazily build {canonical_token -> [guideline_ids]} from by_region.

        Cached on `self._region_canon_cache`. Rebuild only if the
        underlying by_region dict changes (size check).
        """
        by_region = self.metadata_index.get("by_region") if isinstance(self.metadata_index, dict) else {}
        cached = getattr(self, "_region_canon_cache", None)
        cached_size = getattr(self, "_region_canon_cache_size", -1)
        if cached is not None and cached_size == len(by_region or {}):
            return cached
        out: Dict[str, List[str]] = {}
        if not by_region:
            self._region_canon_cache = out
            self._region_canon_cache_size = 0
            return out
        for raw_key, gids in by_region.items():
            tokens = self._canonicalize_region(raw_key)
            if not tokens:
                tokens = ["UNKNOWN"]
            if not isinstance(gids, (list, set, tuple)):
                continue
            for token in tokens:
                out.setdefault(token, []).extend(list(gids))
        # Dedup per token
        for token in list(out.keys()):
            out[token] = list(dict.fromkeys(out[token]))
        self._region_canon_cache = out
        self._region_canon_cache_size = len(by_region)
        return out

    @staticmethod
    def _region_token_matches(query_token: str, gid_tokens: List[str]) -> bool:
        """Does a guideline (with canonical tokens `gid_tokens`) satisfy
        a query for `query_token`? Rules:

          * GLOBAL/ALL/UNKNOWN query → always matches.
          * GLOBAL guideline → matches any query (it's region-agnostic).
          * Exact token match.
        """
        if not query_token or query_token in ("GLOBAL", "ALL", "UNKNOWN"):
            return True
        if "GLOBAL" in gid_tokens:
            return True
        return query_token in gid_tokens

    def _guideline_ids_by_region(self, guideline_ids: List[str], region: Optional[str]) -> List[str]:
        # Empty / "ALL" / "GLOBAL" → no constraint
        if not region:
            return guideline_ids
        if isinstance(region, str) and region.strip().upper() in ("", "ALL", "GLOBAL"):
            return guideline_ids

        # Canonicalize the user's region arg.
        query_tokens = self._canonicalize_region(region)
        if not query_tokens or all(t in ("GLOBAL", "ALL", "UNKNOWN") for t in query_tokens):
            return guideline_ids

        by_region = self.metadata_index.get("by_region") if isinstance(self.metadata_index, dict) else {}
        if not by_region:
            return guideline_ids

        canon_map = self._build_region_canonical_map()

        # Build the allowed set: union of all GIDs that share any canonical
        # token with the user's region (including GLOBAL guidelines).
        allowed: set = set()
        for token in query_tokens:
            for gid in canon_map.get(token, []):
                allowed.add(gid)
        # Always include GLOBAL guidelines — they're region-agnostic.
        for gid in canon_map.get("GLOBAL", []):
            allowed.add(gid)

        if not allowed:
            return guideline_ids
        filtered = [gid for gid in guideline_ids if gid in allowed]
        if len(filtered) < self._MIN_FILTER_IDS:
            return guideline_ids
        return filtered

    def _guideline_ids_by_scope(self, guideline_ids: List[str], scope: Optional[str]) -> List[str]:
        if not scope or (isinstance(scope, str) and scope.strip().upper() in ("", "ALL")):
            return guideline_ids
        scope_key = str(scope).strip().lower()
        by_scope = self.metadata_index.get("by_scope") if isinstance(self.metadata_index, dict) else {}
        filtered: Optional[List[str]] = None
        if by_scope:
            for k, gids in by_scope.items():
                if (k or "").strip().lower() == scope_key:
                    allowed = set(gids)
                    filtered = [gid for gid in guideline_ids if gid in allowed]
                    break
        if filtered is None:
            allowed = {
                gid for gid, gl in self.guideline_index.items() if (gl.get("scope") or "").strip().lower() == scope_key
            }
            filtered = [gid for gid in guideline_ids if gid in allowed]
        # Fallback: if filter leaves too few guidelines (sparse scope metadata),
        # ignore the scope constraint so retrieval stays meaningful.
        if len(filtered) < self._MIN_FILTER_IDS:
            return guideline_ids
        return filtered

    def retrieve_sections(
        self,
        query: str,
        top_k: int = 20,
        guideline_type: Optional[str] = None,
        region: Optional[str] = None,
        scope: Optional[str] = None,
        task: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        cache_key = self._stable_key("sections", query, top_k, guideline_type, region, scope, self.use_hybrid_section, task)
        cached = self._cache_get(self._section_cache, cache_key)
        if cached is not None:
            return list(cached[:top_k])
        if guideline_type == "pv":
            ids = self.guideline_type_index.get("pv_guideline_ids", [])
        elif guideline_type == "clinical":
            ids = self.guideline_type_index.get("clinical_guideline_ids", [])
        else:
            ids = list(self.guideline_index.keys())
        ids = self._guideline_ids_by_region(ids, region)
        ids = self._guideline_ids_by_scope(ids, scope)
        if not ids:
            return []
        # over-fetch top_k * 3 candidates so that after we run
        # is_useful filtering (inside _search_sections{,_hybrid}), dedup, and
        # per-guideline diversity capping, we still have at least top_k items
        # to return. over-fetching only top_k * 2 and silently shortfalled
        # when many candidates were filtered.
        bm25_q = self._expand_pv_query(query)
        over_fetch_k = max(top_k * 3, top_k + 10)
        # org-boost is on when the caller filters to a
        # specific guideline kind (PV or clinical). For an untyped search
        # we leave it off so non-guideline actions aren't affected.
        org_boost_kind = guideline_type if guideline_type in ("pv", "clinical") else None
        if self.use_hybrid_section:
            out = self._search_sections_hybrid(
                query, ids, over_fetch_k,
                bm25_query=bm25_q,
                org_boost_kind=org_boost_kind,
                task=task,
            )
        else:
            out = self._search_sections(query, ids, over_fetch_k)
        out = self._deduplicate_sections(out, jaccard_thresh=0.62)
        out = self._enforce_guideline_diversity(out, max_per_guideline=4, min_results=min(5, top_k))
        # Trim ANCHOR sections to top_k BEFORE sibling expansion so the
        # caller always gets `top_k` non-sibling sections plus a small
        # bounded number of sibling extras tagged via `_sibling=True`.
        anchors = out[:top_k]
        # Precision: trim the low-relevance anchor tail so the evidence pool isn't diluted with
        # near-miss sections (addresses "fixed top_k, no relevance floor"). Relative to the top anchor's
        # fused score; always keeps >= PV_SECTION_MIN_KEEP. Env-gated (default off → no behavior change).
        _ratio = float(os.getenv("PVATLAS_SECTION_SCORE_RATIO", "0.0") or 0.0)
        if _ratio > 0.0 and len(anchors) > 1:
            _min_keep = int(os.getenv("PVATLAS_SECTION_MIN_KEEP", "3") or 3)
            _top_sc = anchors[0].get("score", 0.0) or 0.0
            if _top_sc > 0:
                anchors = [s for _i, s in enumerate(anchors)
                           if _i < _min_keep or (s.get("score", 0.0) or 0.0) >= _ratio * _top_sc]
        # append sibling-guideline sections (1-hop tree
        # expansion via by_disease / by_topic). Sibling sections are
        # tagged with `_sibling=True` so downstream formatting can mark
        # them as "[Gi] (guideline, sibling) ...". Capped at
        # SIBLING_MAX_TOTAL (default 3) to bound cost.
        if guideline_type in ("pv", "clinical"):
            out = self._append_sibling_sections(query, anchors, top_k=top_k)
        else:
            out = anchors
        self._cache_set(self._section_cache, cache_key, list(out), self.CACHE_MAX_SECTIONS)
        return out

    def retrieve_entity_by_cui(self, cui: str, entity_type: str = "drug") -> List[Dict[str, Any]]:
        idx_name = f"{entity_type}_index"
        if idx_name not in self.entity_indexes:
            if entity_type == "symptom" and "symptom_aggregated_index" in self.entity_indexes:
                idx_name = "symptom_aggregated_index"
            else:
                return self._resolve_cuis_to_entities_by_type([str(cui).strip()], entity_type)
        idx = self.entity_indexes[idx_name]
        by_cui = idx.get("by_cui", {})
        node_ids = by_cui.get(str(cui).strip(), [])
        if not node_ids:
            return self._resolve_cuis_to_entities_by_type([str(cui).strip()], entity_type)
        by_id = idx.get("by_id", {})
        etype = idx_name.replace("_index", "").replace("symptom_aggregated", "symptom")
        out = []
        for nid in node_ids:
            info = by_id.get(nid, {})
            node_name = info.get("node_name") or info.get("name") or info.get("label") or nid
            ent = {"node_id": nid, "entity_id": nid, "entity_type": etype, "node_name": str(node_name)}
            if info.get("cuis"):
                ent["cuis"] = info["cuis"]
            out.append(ent)
        return out

    def _resolve_cuis_to_entities_by_type(self, cuis: List[str], entity_type: str) -> List[Dict[str, Any]]:
        type_order = [
            "drug_index",
            "disease_index",
            "symptom_index",
            "phenotype_index",
            "adverse_event_index",
            "lab_abnormality_index",
            "anatomy_index",
            "symptom_aggregated_index",
        ]
        etype_norm = entity_type.lower().strip()
        out: List[Dict[str, Any]] = []
        seen: set = set()
        for cui in cuis:
            cui = str(cui).strip()
            if not cui:
                continue
            for idx_name in type_order:
                if idx_name not in self.entity_indexes:
                    continue
                idx = self.entity_indexes[idx_name]
                etype = idx_name.replace("_index", "").replace("symptom_aggregated", "symptom")
                if etype.lower() != etype_norm:
                    continue
                by_cui = idx.get("by_cui", {})
                node_ids = by_cui.get(cui, [])
                by_id = idx.get("by_id", {})
                for nid in node_ids:
                    if nid in seen:
                        continue
                    seen.add(nid)
                    info = by_id.get(nid, {})
                    node_name = info.get("node_name") or info.get("name") or info.get("label") or nid
                    ent = {
                        "cui": cui,
                        "entity_id": nid,
                        "entity_type": etype,
                        "node_id": nid,
                        "node_name": str(node_name),
                    }
                    if info.get("cuis"):
                        ent["cuis"] = info["cuis"]
                    out.append(ent)
        return out

    def _load_nlp_scispacy(self) -> bool:
        if self._nlp_scispacy is not None:
            return True
        if self._scispacy_load_failed or not _SCISPACY_AVAILABLE or not self._use_scispacy:
            return False
        try:
            nlp = spacy.load(self._scispacy_model)
            nlp.add_pipe(
                "scispacy_linker",
                config={"linker_name": "umls", "resolve_abbreviations": True, "max_entities_per_mention": 5},
            )
            self._nlp_scispacy = nlp
            return True
        except Exception:
            self._scispacy_load_failed = True
            return False

    def _resolve_term_to_cuis_scispacy(self, term: str) -> List[str]:
        if not self._load_nlp_scispacy() or self._nlp_scispacy is None:
            return []
        term = str(term).strip()
        if not term or len(term) < 2:
            return []
        cuis: List[str] = []
        try:
            doc = self._nlp_scispacy(term)
            for ent in doc.ents:
                kb_ents = getattr(ent._, "kb_ents", None) or []
                for item in kb_ents:
                    c = str(item[0]).strip() if isinstance(item, (list, tuple)) and len(item) >= 1 else str(item).strip()
                    if c and c not in cuis:
                        cuis.append(c)
            if not cuis and doc:
                span = doc[0 : len(doc)]
                if hasattr(span, "_") and hasattr(span._, "kb_ents"):
                    for item in getattr(span._, "kb_ents") or []:
                        c = str(item[0]).strip() if isinstance(item, (list, tuple)) and item else str(item).strip()
                        if c and c not in cuis:
                            cuis.append(c)
        except Exception:
            pass
        return cuis

    def _resolve_term_to_cuis_umls(self, term: str, timeout: float = 10.0) -> List[str]:
        if not self._umls_api_key:
            return []
        term = str(term).strip()
        if not term or len(term) < 2:
            return []

        # Check persistent disk cache first (across process restarts).
        disk_hit = self._umls_disk_get(term)
        if disk_hit is not None:
            return disk_hit

        qs = urllib.parse.urlencode(
            {"string": term, "apiKey": self._umls_api_key, "returnIdType": "concept", "pageSize": 50}
        )
        url = f"{self._umls_base_url}?{qs}"
        cuis: List[str] = []
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw = (data or {}).get("result")
            if isinstance(raw, list):
                results = raw
            elif isinstance(raw, dict):
                results = raw.get("results") or []
            else:
                results = (data or {}).get("results") or []
            seen: set = set()
            for r in results:
                ui = (r or {}).get("ui")
                if ui:
                    c = str(ui).strip()
                    if c and c not in seen:
                        seen.add(c)
                        cuis.append(c)
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError):
            pass

        # Persist positive results to disk (never persist empty/failed lookups).
        if cuis:
            self._umls_disk_set(term, cuis)
        return cuis

    @staticmethod
    def _normalize_term_surface(term: str) -> str:
        term = str(term or "").strip().lower()
        if not term:
            return ""
        term = re.sub(r"[_/]+", " ", term)
        term = re.sub(r"\s*-\s*", "-", term)
        term = re.sub(r"[^\w\s-]", " ", term)
        term = re.sub(r"\s+", " ", term).strip(" -")
        return term

    # British ↔ American spelling pairs for medical terms
    _BRIT_AMER_PAIRS = [
        ("oedema", "edema"),
        ("anaemia", "anemia"),
        ("haemorrhage", "hemorrhage"),
        ("haemolytic", "hemolytic"),
        ("haematoma", "hematoma"),
        ("haemoglobin", "hemoglobin"),
        ("haematological", "hematological"),
        ("haematopoietic", "hematopoietic"),
        ("leukaemia", "leukemia"),
        ("leucopenia", "leukopenia"),
        ("lymphopaenia", "lymphopenia"),
        ("thrombocytopaenia", "thrombocytopenia"),
        ("pancytopaenia", "pancytopenia"),
        ("neutropaenia", "neutropenia"),
        ("hypoglycaemia", "hypoglycemia"),
        ("hyperglycaemia", "hyperglycemia"),
        ("dyspnoea", "dyspnea"),
        ("apnoea", "apnea"),
        ("diarrhoea", "diarrhea"),
        ("gonorrhoea", "gonorrhea"),
        ("oesophageal", "esophageal"),
        ("oesophagitis", "esophagitis"),
        ("oestrogen", "estrogen"),
        ("paediatric", "pediatric"),
        ("foetus", "fetus"),
        ("foetal", "fetal"),
        ("gynaecological", "gynecological"),
        ("tumour", "tumor"),
        ("colour", "color"),
        ("behaviour", "behavior"),
        ("favour", "favor"),
        ("honour", "honor"),
        ("labelling", "labeling"),
        ("modelling", "modeling"),
        ("counselling", "counseling"),
        ("licence", "license"),
        ("defence", "defense"),
        ("offence", "offense"),
        ("analyse", "analyze"),
        ("paralyse", "paralyze"),
        ("catalyse", "catalyze"),
        ("sulphate", "sulfate"),
        ("sulphide", "sulfide"),
        ("aluminium", "aluminum"),
        ("caesarean", "cesarean"),
        ("manoeuvre", "maneuver"),
        ("fibre", "fiber"),
        ("centre", "center"),
        ("litre", "liter"),
        ("metre", "meter"),
    ]

    @classmethod
    def _apply_spelling_variants(cls, text: str) -> List[str]:
        """Generate British ↔ American spelling variants."""
        results = []
        lower = text.lower()
        for brit, amer in cls._BRIT_AMER_PAIRS:
            if brit in lower:
                results.append(text.lower().replace(brit, amer))
            elif amer in lower:
                results.append(text.lower().replace(amer, brit))
        return results

    @classmethod
    def _generate_term_variants(cls, term: str) -> List[str]:
        base = cls._normalize_term_surface(term)
        if not base:
            return []

        variants: List[str] = []
        seen: set = set()

        def add(candidate: str) -> None:
            candidate = cls._normalize_term_surface(candidate)
            if candidate and candidate not in seen:
                seen.add(candidate)
                variants.append(candidate)

        add(base)
        add(base.replace("-", " "))
        add(base.replace("-", ""))

        # British ↔ American spelling variants
        for spelling_variant in cls._apply_spelling_variants(base):
            add(spelling_variant)
            add(spelling_variant.replace("-", " "))

        tokens = base.replace("-", " ").split()
        if len(tokens) >= 2 and tokens[0] in cls.TERM_PREFIX_JOINERS:
            joined = tokens[0] + tokens[1]
            add(" ".join([joined] + tokens[2:]))
            add("-".join([joined] + tokens[2:]) if len(tokens) > 2 else joined)
            add(" ".join(tokens[1:]))

        if "-" in base:
            hyphen_tokens = [tok for tok in base.split("-") if tok]
            if len(hyphen_tokens) >= 2 and hyphen_tokens[0] in cls.TERM_PREFIX_JOINERS:
                joined = hyphen_tokens[0] + hyphen_tokens[1]
                add(" ".join([joined] + hyphen_tokens[2:]))

        return variants

    def _resolve_single_term_to_cuis(self, term: str, type_order: List[str], max_contains_per_index: int) -> List[str]:
        term = str(term).strip()
        if len(term) < 2:
            return []

        for candidate in self._generate_term_variants(term):
            term_cuis: List[str] = []
            if self._use_scispacy:
                term_cuis.extend(self._resolve_term_to_cuis_scispacy(candidate))
            if not term_cuis and self._umls_api_key:
                term_cuis.extend(self._resolve_term_to_cuis_umls(candidate))

            if not term_cuis:
                key = candidate.lower()
                for idx_name in type_order:
                    if idx_name not in self.entity_indexes:
                        continue
                    idx = self.entity_indexes[idx_name]
                    by_name = idx.get("by_name", {})
                    node_ids = list(by_name.get(key, []))
                    if not node_ids:
                        for k, nids in by_name.items():
                            if k == key or k.startswith(key + " "):
                                node_ids.extend(nids)
                        node_ids = list(dict.fromkeys(node_ids))
                    if not node_ids and len(key) >= 3:
                        seen_nid: set = set()
                        for k, nids in by_name.items():
                            if key not in k:
                                continue
                            for nid in nids:
                                if nid in seen_nid:
                                    continue
                                seen_nid.add(nid)
                                node_ids.append(nid)
                                if len(seen_nid) >= max_contains_per_index:
                                    break
                            if len(seen_nid) >= max_contains_per_index:
                                break
                    by_id = idx.get("by_id", {})
                    for nid in node_ids:
                        info = by_id.get(nid, {})
                        cui = info.get("cui")
                        if cui:
                            term_cuis.append(cui)
                        for c in info.get("cuis") or []:
                            if c:
                                term_cuis.append(c)

            deduped_term_cuis: List[str] = []
            seen_term: set = set()
            for c in term_cuis:
                if c and c not in seen_term:
                    seen_term.add(c)
                    deduped_term_cuis.append(c)
                if len(deduped_term_cuis) >= self.MAX_CUIS_PER_TERM:
                    break
            if deduped_term_cuis:
                return deduped_term_cuis
        return []

    def _resolve_terms_to_cuis(self, terms: List[str]) -> List[str]:
        normalized_terms = []
        for term in terms[: self.MAX_TERMS_TO_CUIS]:
            t = str(term).strip()
            if t:
                normalized_terms.append(t)
        cache_key = self._stable_key("terms_to_cuis", normalized_terms)
        cached = self._cache_get(self._terms_to_cuis_cache, cache_key)
        if cached is not None:
            return list(cached)

        seen: set = set()
        cuis_out: List[str] = []
        type_order = [
            "drug_index",
            "disease_index",
            "symptom_index",
            "phenotype_index",
            "adverse_event_index",
            "lab_abnormality_index",
            "anatomy_index",
            "symptom_aggregated_index",
        ]
        max_contains_per_index = 80

        for term in normalized_terms:
            deduped_term_cuis = self._resolve_single_term_to_cuis(term, type_order, max_contains_per_index)

            for c in deduped_term_cuis:
                if c and c not in seen:
                    seen.add(c)
                    cuis_out.append(c)
                    if len(cuis_out) >= self.MAX_TOTAL_CUIS:
                        self._cache_set(self._terms_to_cuis_cache, cache_key, list(cuis_out), self.CACHE_MAX_TERMS_TO_CUIS)
                        return cuis_out
        self._cache_set(self._terms_to_cuis_cache, cache_key, list(cuis_out), self.CACHE_MAX_TERMS_TO_CUIS)
        return cuis_out

    def _resolve_cuis_to_node_ids(self, cuis: List[str]) -> Tuple[List[str], List[Dict[str, Any]]]:
        normalized_cuis = [str(c).strip() for c in cuis if str(c).strip()]
        cache_key = self._stable_key("cuis_to_nodes", normalized_cuis)
        cached = self._cache_get(self._cuis_to_node_ids_cache, cache_key)
        if cached is not None:
            seed_ids, entities = cached
            return list(seed_ids), [dict(e) for e in entities]

        seen_nids: set = set()
        entities_out: List[Dict[str, Any]] = []
        type_order = [
            "drug_index",
            "adverse_event_index",
            "disease_index",
            "symptom_index",
            "phenotype_index",
            "lab_abnormality_index",
            "anatomy_index",
        ]
        for cui in normalized_cuis:
            cui = str(cui).strip()
            if not cui:
                continue
            for idx_name in type_order:
                if idx_name not in self.entity_indexes:
                    continue
                idx = self.entity_indexes[idx_name]
                by_cui = idx.get("by_cui", {})
                node_ids = by_cui.get(cui, [])
                by_id = idx.get("by_id", {})
                etype = idx_name.replace("_index", "")
                for nid in node_ids:
                    if nid in seen_nids:
                        continue
                    seen_nids.add(nid)
                    info = by_id.get(nid, {})
                    node_name = info.get("node_name") or info.get("name") or info.get("label") or nid
                    ent = {
                        "cui": cui,
                        "entity_id": nid,
                        "entity_type": etype,
                        "node_id": nid,
                        "node_name": str(node_name) if node_name else nid,
                    }
                    if info.get("cuis"):
                        ent["cuis"] = info["cuis"]
                    entities_out.append(ent)
        entity_type_rank = {
            "drug": 0,
            "adverse_event": 1,
            "disease": 2,
            "symptom": 3,
            "phenotype": 4,
            "lab_abnormality": 5,
            "anatomy": 6,
        }
        entities_out.sort(key=lambda e: (entity_type_rank.get(str(e.get("entity_type", "")), 99), str(e.get("node_name", ""))))
        if len(entities_out) > self.MAX_TOTAL_SEEDS:
            entities_out = entities_out[: self.MAX_TOTAL_SEEDS]
        seed_ids = list(dict.fromkeys(e["entity_id"] for e in entities_out))
        self._cache_set(
            self._cuis_to_node_ids_cache,
            cache_key,
            (list(seed_ids), [dict(e) for e in entities_out]),
            self.CACHE_MAX_CUIS_TO_NODES,
        )
        return seed_ids, entities_out

    def _extract_terms_from_text(self, text: str, max_terms: int = 12) -> List[str]:
        """
        Extract short medical entity spans from free text for use as CUI-resolution terms.

        Priority order:
          1. scispaCy NER spans (most precise).
          2. Capitalized multi-word phrases (drug names, acronyms) if scispaCy unavailable.
          3. Returns empty list if nothing extracted (caller should fall back to full text).
        """
        if not text or not text.strip():
            return []

        # 1) Try scispaCy NER
        if self._use_scispacy and self._load_nlp_scispacy() and self._nlp_scispacy is not None:
            try:
                doc = self._nlp_scispacy(text[:2000])  # cap to avoid slow processing
                spans = [ent.text.strip() for ent in doc.ents if len(ent.text.strip()) >= 2]
                if spans:
                    seen: set = set()
                    out: List[str] = []
                    for s in spans:
                        if s not in seen:
                            seen.add(s)
                            out.append(s)
                        if len(out) >= max_terms:
                            break
                    return out
            except Exception:
                pass

        # 2) Fallback: extract capitalized tokens / short noun phrases (≤4 words)
        # Matches things like "warfarin", "Stevens-Johnson syndrome", "ICH E2A"
        candidates = re.findall(r'\b[A-Z][a-zA-Z0-9\-]{1,}(?:\s+[A-Z][a-zA-Z0-9\-]+){0,3}\b', text)
        # Also grab lowercase medical-looking tokens (drug/ae names often lowercased in questions)
        lower_candidates = re.findall(r'\b[a-z][a-z0-9\-]{3,}\b', text)
        all_candidates = candidates + lower_candidates
        seen2: set = set()
        out2: List[str] = []
        for c in all_candidates:
            c = c.strip()
            if c and len(c) >= 3 and c not in seen2:
                seen2.add(c)
                out2.append(c)
            if len(out2) >= max_terms:
                break
        return out2

    def get_node_ids_by_terms(self, terms: List[str]) -> Tuple[List[str], List[Dict[str, Any]]]:
        """Resolve terms to node_ids. Strategy:
        1. CUI-first: term → CUI → node_ids (exact match via entity indexes)
        2. Semantic fallback: for terms with no CUI match, use FAISS entity embedding
           to find the closest node by semantic similarity (score >= 0.85)
        """
        terms = [str(t).strip() for t in terms if str(t).strip()]
        if not terms:
            return [], []

        # Stage 1: CUI-based resolution
        cuis = self._resolve_terms_to_cuis(terms)
        node_ids, entities = self._resolve_cuis_to_node_ids(cuis)

        # Stage 2: For terms that didn't resolve, try semantic fallback
        resolved_node_ids = set(node_ids)
        if self.entity_faiss_index is not None and self.entity_faiss_id_map is not None:
            # Find which terms didn't get any CUI
            resolved_cuis = set(cuis)
            for term in terms:
                term_cuis = self._resolve_terms_to_cuis([term])
                if term_cuis:
                    continue  # already resolved
                # Semantic fallback: find closest entity by embedding
                sem_results = self.retrieve_entity_by_query(term, entity_type=None, top_k=3)
                for r in sem_results:
                    score = r.get("score", 0)
                    if score < 0.85:
                        continue
                    eid = r.get("entity_id", "")
                    if eid and eid not in resolved_node_ids:
                        resolved_node_ids.add(eid)
                        node_ids.append(eid)
                        entities.append({
                            "cui": "",
                            "entity_id": eid,
                            "entity_type": r.get("entity_type", ""),
                            "node_id": eid,
                            "node_name": r.get("node_name", eid),
                            "match_method": "semantic_fallback",
                            "score": score,
                        })
                        break  # take top-1 match per term

        return node_ids, entities

    def debug_terms_to_cuis_and_nodes(self, terms: List[str]) -> List[Dict[str, Any]]:
        """For each term, resolve to CUIs and then to node_ids/entities. Use for debugging why subgraph is irrelevant."""
        out = []
        for t in terms:
            t = str(t).strip()
            if not t or len(t) < 2:
                out.append({"term": t or "", "cuis": [], "seed_node_ids": [], "entities": []})
                continue
            cuis = self._resolve_terms_to_cuis([t])
            seed_ids, entities = self._resolve_cuis_to_node_ids(cuis)
            out.append({
                "term": t,
                "cuis": list(cuis),
                "seed_node_ids": list(seed_ids),
                "entities": [{"entity_id": e.get("entity_id"), "node_name": e.get("node_name"), "entity_type": e.get("entity_type")} for e in entities],
            })
        return out

    def retrieve_entity_by_query(
        self,
        query: str,
        entity_type: Optional[str] = None,
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        if self.entity_faiss_index is None or self.entity_faiss_id_map is None:
            return []
        q_emb = self._get_query_embedding(query)
        if q_emb is None:
            return []
        q_emb = q_emb / (np.linalg.norm(q_emb) + 1e-8)
        k = min(top_k, self.entity_faiss_index.ntotal)
        # batched entity FAISS search.
        scores, indices = self._faiss_entity_search(q_emb.reshape(-1), k)
        scores, indices = scores[0], indices[0]
        index_to_id = self.entity_faiss_id_map.get("entity_index_to_id", [])
        index_to_type = self.entity_faiss_id_map.get("entity_index_to_type", [])
        out = []
        for sc, idx in zip(scores, indices):
            if idx < 0 or idx >= len(index_to_id):
                continue
            eid = index_to_id[idx]
            etype = index_to_type[idx] if idx < len(index_to_type) else ""
            if entity_type and etype != entity_type:
                continue
            out.append({"entity_id": eid, "entity_type": etype, "score": float(sc)})
        return out

    NEO4J_NODE_LABEL = "Node"
    NEO4J_REL_TYPE = "REL"

    def _subgraph_backend_error(self) -> str:
        return (
            "Subgraph retrieval backend is unavailable: Neo4j is not configured. "
            "Set NEO4J_URI/NEO4J_USER/NEO4J_PASSWORD or pass neo4j_* args."
        )

    # Mechanistic relation whitelist for drug-drug interaction PATH queries.
    # (Added 20260718.) When two drugs have NO direct interaction edge, a shortest
    # path constrained to these relations surfaces a MECHANISM (shared enzyme /
    # target / transporter) instead of returning nothing. Deliberately EXCLUDES the
    # generic noise relations that dominate the KG — "associated with" (7.6M edges),
    # "expression present/absent" (5.6M), is_a / indication / guideline_* / parent —
    # so a path means something ("both act on CYP2C9"), not "both linked to aspirin".
    MECHANISTIC_REL = frozenset(
        r.lower() for r in (
            # direct DDI edges (preferred if present)
            "synergistic interaction", "interacts with",
            # shared-mechanism bridges (drug -> protein/enzyme/transporter <- drug)
            "target", "enzyme", "transporter", "carrier",
            # drug -> target pharmacological action verbs
            "inhibitor", "agonist", "antagonist", "blocker", "substrate",
            "modulator", "positive allosteric modulator",
            "negative allosteric modulator", "partial agonist", "inverse agonist",
            "activator", "degrader", "stabiliser", "opener", "binding agent",
            "releasing agent", "allosteric antagonist", "positive modulator",
            "negative modulator",
        )
    )

    def get_mechanistic_path_between(
        self,
        terms_a: List[str],
        terms_b: List[str],
        max_hops: int = 4,
        k: int = 3,
        allowed_rels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Shortest mechanistic path(s) between two drug entity sets.

        Returns {"found": bool, "paths": [{"names": [...], "rels": [...]}], ...}.
        Paths only traverse MECHANISTIC_REL edges, so a returned path is an
        interpretable interaction mechanism (shared enzyme/target/transporter),
        NOT a spurious generic link. Never raises — degrades to found=False.
        """
        out: Dict[str, Any] = {"found": False, "paths": [], "a_terms": terms_a, "b_terms": terms_b}
        if self._neo4j_driver is None:
            out["error"] = "neo4j unavailable"
            return out
        try:
            a_ids, _ = self.get_node_ids_by_terms(list(terms_a or []))
            b_ids, _ = self.get_node_ids_by_terms(list(terms_b or []))
        except Exception as e:  # noqa: BLE001
            out["error"] = "resolve failed: " + str(e)[:120]
            return out
        a_ids = [str(x) for x in a_ids if x]
        b_ids = [str(x) for x in b_ids if x]
        if not a_ids or not b_ids:
            out["error"] = "unresolved entities"
            return out
        hops = max(1, min(int(max_hops), 5))
        # Default = mechanistic whitelist. allowed_rels lets callers A/B-test other
        # relation sets (e.g. adding "associated with" to see if it helps or just
        # produces spurious hub paths). Values are lower-cased to match r.relation.
        allowed = ([str(x).lower() for x in allowed_rels if str(x).strip()]
                   if allowed_rels else list(self.MECHANISTIC_REL))
        q = (
            "MATCH (a:" + self.NEO4J_NODE_LABEL + ") WHERE a.id IN $a_ids "
            "MATCH (b:" + self.NEO4J_NODE_LABEL + ") WHERE b.id IN $b_ids AND a <> b "
            "MATCH p = allShortestPaths((a)-[:" + self.NEO4J_REL_TYPE + "*1.." + str(hops) + "]-(b)) "
            "WHERE ALL(r IN relationships(p) WHERE toLower(r.relation) IN $allowed) "
            "RETURN [n IN nodes(p) | coalesce(n.node_name, n.name, n.id)] AS names, "
            "[n IN nodes(p) | n.id] AS node_ids, "
            "[r IN relationships(p) | r.relation] AS rels "
            "LIMIT $k"
        )
        try:
            with self._neo4j_driver.session() as session:
                res = session.run(q, a_ids=a_ids, b_ids=b_ids, allowed=allowed, k=int(k))
                seen = set()
                for rec in res:
                    names = [str(x) for x in (rec["names"] or [])]
                    node_ids = [str(x) for x in (rec["node_ids"] or [])]
                    rels = [str(x) for x in (rec["rels"] or [])]
                    if len(names) < 2:
                        continue
                    key = tuple(names) + ("|",) + tuple(rels)
                    if key in seen:
                        continue
                    seen.add(key)
                    # node_ids returned alongside names for graph_alignment / visualization
                    out["paths"].append({"names": names, "node_ids": node_ids, "rels": rels})
        except Exception as e:  # noqa: BLE001
            out["error"] = "cypher failed: " + str(e)[:160]
            return out
        out["found"] = bool(out["paths"])
        return out

    def _get_subgraph_neo4j(
        self,
        seed_node_ids: List[str],
        radius: int,
        max_nodes: int,
        max_edges: int,
        simplify: bool,
        relation_types: Optional[List[str]],
    ) -> Optional[Dict[str, Any]]:
        if self._neo4j_driver is None:
            return None
        seeds = [str(s).strip() for s in seed_node_ids if str(s).strip()]
        if not seeds:
            return {"nodes": [], "edges": []}

        user_specified_relation_types = False
        if relation_types is not None and len(relation_types) == 1:
            r0 = str(relation_types[0]).strip().lower()
            if r0 not in ("*", "all", ""):
                user_specified_relation_types = True
        elif relation_types:
            user_specified_relation_types = True

        allowed = None
        if user_specified_relation_types:
            if relation_types and len(relation_types) == 1:
                allowed = [str(relation_types[0]).strip().lower()]
            else:
                allowed = [str(r).strip().lower() for r in (relation_types or []) if r]

        nodes_out: List[Dict[str, Any]] = []
        edges_out: List[Dict[str, Any]] = []
        try:
            with self._neo4j_driver.session() as session:
                rad = max(1, radius)
                q_nodes = (
                    "MATCH (s:" + self.NEO4J_NODE_LABEL + ") WHERE s.id IN $seeds "
                    "WITH s MATCH path = (s)-[:REL*1.." + str(rad) + "]-(n:" + self.NEO4J_NODE_LABEL + ") "
                    "WITH distinct n LIMIT $max_nodes RETURN n"
                )
                r_nodes = session.run(q_nodes, seeds=seeds, max_nodes=max_nodes)
                node_ids = []
                for rec in r_nodes:
                    n = rec["n"]
                    if n is None:
                        continue
                    nid = str(n.get("id") or n.id)
                    node_ids.append(nid)
                    if simplify:
                        display_name = n.get("node_name") or n.get("name") or n.get("label") or n.get("title") or nid
                        node = {
                            "id": nid,
                            "node_type": str(n.get("node_type") or n.get("type") or ""),
                            "title": str(display_name) if display_name else nid,
                            "node_name": str(display_name) if display_name else nid,
                        }
                        for k in ("source", "node_source", "cui", "cuis", "label", "name", "description"):
                            v = n.get(k) if hasattr(n, "get") else None
                            if v is not None and k not in node and _json_serializable(v):
                                node[k] = v
                    else:
                        node = {"id": nid, **dict(n)}
                    nodes_out.append(node)

                node_ids_set = set(node_ids)
                seeds_missing = [s for s in seeds if s not in node_ids_set]
                if seeds_missing:
                    q_seeds = "MATCH (s:" + self.NEO4J_NODE_LABEL + ") WHERE s.id IN $seeds RETURN s"
                    r_seeds = session.run(q_seeds, seeds=seeds_missing)
                    for rec in r_seeds:
                        n = rec["s"]
                        if n is None:
                            continue
                        nid = str(n.get("id") or n.id)
                        node_ids.append(nid)
                        node_ids_set.add(nid)
                        if simplify:
                            display_name = (
                                n.get("node_name") or n.get("name") or n.get("label") or n.get("title") or nid
                            )
                            node = {
                                "id": nid,
                                "node_type": str(n.get("node_type") or n.get("type") or ""),
                                "title": str(display_name) if display_name else nid,
                                "node_name": str(display_name) if display_name else nid,
                            }
                            for k in ("source", "node_source", "cui", "cuis", "label", "name", "description"):
                                v = n.get(k) if hasattr(n, "get") else None
                                if v is not None and k not in node and _json_serializable(v):
                                    node[k] = v
                        else:
                            node = {"id": nid, **dict(n)}
                        nodes_out.append(node)

                def run_edge_query(rel_allowed: Optional[List[str]]) -> List[Dict[str, Any]]:
                    rel_filter = " AND toLower(r.relation) IN $allowed" if rel_allowed else ""
                    q = (
                        "MATCH (a:" + self.NEO4J_NODE_LABEL + ")-[r:" + self.NEO4J_REL_TYPE + "]-(b:"
                        + self.NEO4J_NODE_LABEL + ") "
                        "WHERE a.id IN $node_ids AND b.id IN $node_ids" + rel_filter + " "
                        "RETURN a.id AS src, r.relation AS rel, b.id AS tgt LIMIT $max_edges"
                    )
                    params: Dict[str, Any] = {"node_ids": node_ids, "max_edges": max_edges}
                    if rel_allowed:
                        params["allowed"] = rel_allowed
                    rows = session.run(q, **params)
                    seen_edges: set = set()
                    out: List[Dict[str, Any]] = []
                    for rec in rows:
                        src = str(rec["src"])
                        tgt = str(rec["tgt"])
                        rel = str(rec.get("rel") or "").strip()
                        key = (min(src, tgt), max(src, tgt), rel)
                        if key in seen_edges:
                            continue
                        seen_edges.add(key)
                        out.append({"source": src, "target": tgt, "relation": rel})
                    return out

                edges_out = run_edge_query(allowed)
                if not user_specified_relation_types and len(edges_out) >= max_edges:
                    filtered = run_edge_query([r.lower() for r in DEFAULT_DRUG_SAFETY_RELATION_TYPES])
                    if filtered:
                        edges_out = filtered
        except Exception:
            return None

        keep_ids = set(seeds) | {e["source"] for e in edges_out} | {e["target"] for e in edges_out}
        nodes_final = [n for n in nodes_out if n.get("id") in keep_ids]
        return {"nodes": nodes_final, "edges": edges_out}

    def get_subgraph(
        self,
        seed_node_ids: List[str],
        radius: int = 1,
        max_nodes: int = 100,
        max_edges: int = 200,
        simplify: bool = False,
        relation_types: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        normalized_seed_ids = [str(s).strip() for s in seed_node_ids if str(s).strip()]
        cache_key = self._stable_key(
            "subgraph",
            sorted(normalized_seed_ids),
            radius,
            max_nodes,
            max_edges,
            simplify,
            sorted([str(r).strip().lower() for r in (relation_types or []) if str(r).strip()]),
        )
        cached = self._cache_get(self._subgraph_cache, cache_key)
        if cached is not None:
            return dict(cached)
        if self._neo4j_driver is None:
            return {"nodes": [], "edges": [], "error": self._subgraph_backend_error()}
        out = self._get_subgraph_neo4j(normalized_seed_ids, radius, max_nodes, max_edges, simplify, relation_types)
        if out is None:
            return {"nodes": [], "edges": [], "error": "Neo4j subgraph query failed."}
        self._cache_set(self._subgraph_cache, cache_key, dict(out), self.CACHE_MAX_SUBGRAPH)
        return out

    def retrieve_question_context(
        self,
        question: str,
        top_k_sections: int = 20,
        top_k_entities: int = 5,
        guideline_type: Optional[str] = None,
        region: Optional[str] = None,
        scope: Optional[str] = None,
        subgraph_radius: int = 1,
        max_subgraph_nodes: int = 100,
        simplify_subgraph: bool = True,
        relation_types: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        sections = self.retrieve_sections(
            question, top_k=top_k_sections, guideline_type=guideline_type, region=region, scope=scope
        )
        # Extract medical entity spans from the question via scispaCy/NER rather
        # than passing the full question string as a single term, which produces
        # zero CUI hits because CUI resolution is designed for short entity names.
        question_terms = self._extract_terms_from_text(question)
        seed_ids_cui, entities_cui = self.get_node_ids_by_terms(question_terms if question_terms else [question.strip()])
        entities_query = self.retrieve_entity_by_query(question, entity_type=None, top_k=top_k_entities)
        seed_ids_query = [e.get("entity_id") for e in entities_query if e.get("entity_id")]
        entity_seed_ids = list(dict.fromkeys(seed_ids_cui + seed_ids_query))[: min(self.MAX_TOTAL_SEEDS, max(top_k_entities * 2, 20))]
        seed_ids = self._merge_multimodal_seed_ids(entity_seed_ids, sections, limit=self.MAX_TOTAL_SEEDS)
        cui_entity_ids = {x.get("entity_id") for x in entities_cui}
        entities = entities_cui + [e for e in entities_query if e.get("entity_id") not in cui_entity_ids]
        subgraph = {"nodes": [], "edges": []}
        if seed_ids:
            subgraph = self.get_subgraph(
                seed_ids,
                radius=subgraph_radius,
                max_nodes=max_subgraph_nodes,
                simplify=simplify_subgraph,
                relation_types=relation_types,
            )
        return {"sections": sections, "entities": entities, "subgraph": subgraph}

    def retrieve_guideline_only(
        self,
        question: str,
        guideline_type: Optional[str] = None,
        top_k: int = 20,
        region: Optional[str] = None,
        scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        sections = self.retrieve_sections(
            question, top_k=top_k, guideline_type=guideline_type, region=region, scope=scope
        )
        return {"sections": sections}

    def retrieve_sections_multi_query(
        self,
        queries: List[str],
        top_k: int = 20,
        guideline_type: Optional[str] = None,
        region: Optional[str] = None,
        scope: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Run multiple focused queries and merge results by best score.
        Useful when the question has multiple aspects (drug, AE, regulatory task).
        Results are deduplicated and diversity-enforced across all queries.
        """
        best_score: Dict[str, float] = {}
        best_result: Dict[str, Dict[str, Any]] = {}
        for q in queries:
            q = (q or "").strip()
            if not q:
                continue
            results = self.retrieve_sections(
                q, top_k=top_k, guideline_type=guideline_type, region=region, scope=scope
            )
            for r in results:
                sid = r.get("section_id") or r.get("section_node_id") or ""
                if not sid:
                    continue
                score = float(r.get("score", 0.0))
                if sid not in best_score or score > best_score[sid]:
                    best_score[sid] = score
                    best_result[sid] = r
        merged = sorted(best_result.values(), key=lambda x: -float(x.get("score", 0.0)))
        merged = self._deduplicate_sections(merged, jaccard_thresh=0.62)
        merged = self._enforce_guideline_diversity(merged, max_per_guideline=4, min_results=min(5, top_k))
        return merged[:top_k]

    def retrieve_guideline_multi_query(
        self,
        queries: List[str],
        guideline_type: Optional[str] = None,
        top_k: int = 20,
        region: Optional[str] = None,
        scope: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Guideline-only multi-query: merges results from multiple focused queries."""
        sections = self.retrieve_sections_multi_query(
            queries, top_k=top_k, guideline_type=guideline_type, region=region, scope=scope
        )
        return {"sections": sections}

    def retrieve_subgraph_by_terms_only(
        self,
        terms: List[str],
        subgraph_radius: int = 1,
        max_subgraph_nodes: int = 100,
        max_subgraph_edges: int = 100,
        simplify_subgraph: bool = True,
        relation_types: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        cuis = self._resolve_terms_to_cuis(terms)
        seed_ids, entities = self._resolve_cuis_to_node_ids(cuis)
        seed_ids = seed_ids[: self.MAX_TOTAL_SEEDS]
        subgraph: Dict[str, Any] = {"nodes": [], "edges": []}
        if seed_ids:
            subgraph = self.get_subgraph(
                seed_ids,
                radius=subgraph_radius,
                max_nodes=max_subgraph_nodes,
                max_edges=max_subgraph_edges,
                simplify=simplify_subgraph,
                relation_types=relation_types,
            )
        _enrich_subgraph_node_names(subgraph, self.entity_indexes)
        if entities and not subgraph.get("nodes"):
            seen_nid: set = set()
            entity_nodes = []
            for e in entities:
                nid = str(e.get("entity_id") or e.get("node_id") or "")
                if nid and nid not in seen_nid:
                    seen_nid.add(nid)
                    display_name = e.get("node_name") or e.get("name") or e.get("label") or nid
                    ent_node = {
                        "id": nid,
                        "node_type": str(e.get("entity_type", "")),
                        "title": str(display_name),
                        "node_name": str(display_name),
                    }
                    if e.get("cui"):
                        ent_node["cui"] = e["cui"]
                    if e.get("cuis"):
                        ent_node["cuis"] = e["cuis"]
                    entity_nodes.append(ent_node)
            if entity_nodes:
                subgraph = {
                    "nodes": entity_nodes,
                    "edges": subgraph.get("edges", []),
                    **({"error": subgraph.get("error")} if subgraph.get("error") else {}),
                }
        return {"entities": entities, "subgraph": subgraph, "neo4j_used": self._neo4j_driver is not None}

    def retrieve_context_by_terms(
        self,
        terms: List[str],
        question: Optional[str] = None,
        guideline_type: Optional[str] = None,
        region: Optional[str] = None,
        scope: Optional[str] = None,
        top_k_sections: int = 20,
        subgraph_radius: int = 1,
        max_subgraph_nodes: int = 100,
        simplify_subgraph: bool = True,
        relation_types: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        cuis = self._resolve_terms_to_cuis(terms)
        return self.retrieve_context_by_cuis(
            cuis=cuis,
            question=question,
            guideline_type=guideline_type,
            region=region,
            scope=scope,
            top_k_sections=top_k_sections,
            subgraph_radius=subgraph_radius,
            max_subgraph_nodes=max_subgraph_nodes,
            simplify_subgraph=simplify_subgraph,
            relation_types=relation_types,
        )

    def retrieve_context_by_cuis(
        self,
        cuis: List[str],
        question: Optional[str] = None,
        guideline_type: Optional[str] = None,
        region: Optional[str] = None,
        scope: Optional[str] = None,
        top_k_sections: int = 20,
        subgraph_radius: int = 1,
        max_subgraph_nodes: int = 100,
        simplify_subgraph: bool = True,
        relation_types: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        seed_ids, entities = self._resolve_cuis_to_node_ids(cuis)
        seed_ids = seed_ids[: self.MAX_TOTAL_SEEDS]
        sections = []
        if question:
            sections = self.retrieve_sections(
                question, top_k=top_k_sections, guideline_type=guideline_type, region=region, scope=scope
            )
        seed_ids = self._merge_multimodal_seed_ids(seed_ids, sections, limit=self.MAX_TOTAL_SEEDS)
        subgraph = {"nodes": [], "edges": []}
        if seed_ids:
            subgraph = self.get_subgraph(
                seed_ids,
                radius=subgraph_radius,
                max_nodes=max_subgraph_nodes,
                simplify=simplify_subgraph,
                relation_types=relation_types,
            )
        _enrich_subgraph_node_names(subgraph, self.entity_indexes)
        if entities and not subgraph.get("nodes"):
            seen_nid: set = set()
            entity_nodes = []
            for e in entities:
                nid = str(e.get("entity_id") or e.get("node_id") or "")
                if nid and nid not in seen_nid:
                    seen_nid.add(nid)
                    display_name = e.get("node_name") or e.get("name") or e.get("label") or nid
                    ent_node = {
                        "id": nid,
                        "node_type": str(e.get("entity_type", "")),
                        "title": str(display_name),
                        "node_name": str(display_name),
                    }
                    if e.get("cui"):
                        ent_node["cui"] = e["cui"]
                    if e.get("cuis"):
                        ent_node["cuis"] = e["cuis"]
                    entity_nodes.append(ent_node)
            if entity_nodes:
                subgraph = {
                    "nodes": entity_nodes,
                    "edges": subgraph.get("edges", []),
                    **({"error": subgraph.get("error")} if subgraph.get("error") else {}),
                }
        return {"sections": sections, "entities": entities, "subgraph": subgraph}

    def retrieve_entity_subgraph(
        self,
        cui: Optional[str] = None,
        query: Optional[str] = None,
        entity_type: str = "drug",
        radius: int = 2,
        max_nodes: int = 100,
        max_edges: int = 200,
        top_k_entities: int = 5,
    ) -> Optional[Dict[str, Any]]:
        seed_ids: List[str] = []
        entities: List[Dict[str, Any]] = []
        if cui:
            res = self.retrieve_entity_by_cui(cui, entity_type)
            entities = []
            for r in res or []:
                e = dict(r)
                if "entity_type" not in e:
                    e["entity_type"] = entity_type
                if "node_id" not in e and "entity_id" in e:
                    e["node_id"] = e["entity_id"]
                entities.append(e)
            seed_ids = [e.get("node_id", e.get("entity_id")) for e in entities if e]
        elif query:
            query_entities = self.retrieve_entity_by_query(query, entity_type=entity_type, top_k=top_k_entities)
            if query_entities:
                seed_ids = [e.get("entity_id") for e in query_entities if e.get("entity_id")]
                entities = [
                    {
                        "entity_id": e.get("entity_id"),
                        "node_id": e.get("entity_id"),
                        "entity_type": e.get("entity_type", entity_type),
                    }
                    for e in query_entities
                ]
            else:
                seed_ids_raw, entities_raw = self.get_node_ids_by_terms([str(query).strip()])
                entities = [e for e in entities_raw if str(e.get("entity_type", "")).lower() == entity_type.lower()]
                allowed_ids = {e.get("entity_id") for e in entities}
                seed_ids = [sid for sid in seed_ids_raw if sid in allowed_ids]
        if not seed_ids:
            return None

        out = self.get_subgraph(seed_ids, radius=radius, max_nodes=max_nodes, max_edges=max_edges)
        nodes = out.get("nodes", []) if out else []
        edges = out.get("edges", []) if out else []
        error = out.get("error") if out else None

        if entities and not nodes:
            seen_nid: set = set()
            entity_nodes = []
            for e in entities:
                nid = str(e.get("entity_id") or e.get("node_id") or "")
                if nid and nid not in seen_nid:
                    seen_nid.add(nid)
                    display_name = e.get("node_name") or e.get("name") or e.get("label") or nid
                    ent_node = {
                        "id": nid,
                        "node_type": str(e.get("entity_type", "")),
                        "title": str(display_name),
                        "node_name": str(display_name),
                    }
                    if e.get("cui"):
                        ent_node["cui"] = e["cui"]
                    if e.get("cuis"):
                        ent_node["cuis"] = e["cuis"]
                    entity_nodes.append(ent_node)
            if entity_nodes:
                nodes = entity_nodes

        result = {"nodes": nodes, "edges": edges}
        if error:
            result["error"] = error
        _enrich_subgraph_node_names(result, self.entity_indexes)
        return result

    def graph_coherence(self, nodes_a: List[str], nodes_b: List[str]) -> Dict[str, Any]:
        out = {"coherence_score": 0.0, "connected": False, "connected_pairs": [], "error": None}
        set_a = {str(n).strip() for n in nodes_a if n}
        set_b = {str(n).strip() for n in nodes_b if n}
        if not set_a or not set_b:
            return out
        overlap = set_a & set_b
        if overlap:
            out["coherence_score"] = 1.0
            out["connected"] = True
            out["connected_pairs"] = [[n, n] for n in overlap]
            return out
        if self._neo4j_driver is None:
            out["error"] = self._subgraph_backend_error()
            return out
        try:
            with self._neo4j_driver.session() as session:
                q_direct = (
                    "MATCH (a:" + self.NEO4J_NODE_LABEL + ")-[:" + self.NEO4J_REL_TYPE + "]-(b:"
                    + self.NEO4J_NODE_LABEL + ") "
                    "WHERE a.id IN $a_ids AND b.id IN $b_ids RETURN a.id AS a, b.id AS b"
                )
                r = session.run(q_direct, a_ids=list(set_a), b_ids=list(set_b))
                direct_pairs = [(rec["a"], rec["b"]) for rec in r]
                if direct_pairs:
                    out["coherence_score"] = 1.0
                    out["connected"] = True
                    out["connected_pairs"] = [list(p) for p in direct_pairs[:20]]
                    return out

                all_ids = list(set_a | set_b)
                q_neighbors = (
                    "MATCH (a:" + self.NEO4J_NODE_LABEL + ")-[:" + self.NEO4J_REL_TYPE + "]-(c:"
                    + self.NEO4J_NODE_LABEL + ") "
                    "WHERE a.id IN $ids RETURN a.id AS id, collect(c.id) AS neighbors"
                )
                r = session.run(q_neighbors, ids=all_ids)
                neighbors_map = {rec["id"]: set(rec["neighbors"]) - {rec["id"]} for rec in r}
                best_score = 0.0
                best_pairs = []
                for a in set_a:
                    na = neighbors_map.get(a, set())
                    for b in set_b:
                        nb = neighbors_map.get(b, set())
                        common = len(na & nb)
                        total = len(na | nb)
                        if total > 0 and common > 0:
                            pair_score = common / total
                            if pair_score > best_score:
                                best_score = pair_score
                                best_pairs = [[a, b]]
                            elif pair_score == best_score and len(best_pairs) < 20:
                                best_pairs.append([a, b])
                if best_score > 0:
                    out["coherence_score"] = round(best_score, 4)
                    out["connected"] = True
                    out["connected_pairs"] = best_pairs[:20]
        except Exception:
            pass
        return out

    def status(self) -> Dict[str, Any]:
        by_region = self.metadata_index.get("by_region", {}) if isinstance(self.metadata_index, dict) else {}
        by_scope = self.metadata_index.get("by_scope", {}) if isinstance(self.metadata_index, dict) else {}
        return {
            "guidelines": len(self.guideline_index),
            "sections": len(self.section_index),
            "pv_guidelines": len(self.guideline_type_index.get("pv_guideline_ids", [])),
            "clinical_guidelines": len(self.guideline_type_index.get("clinical_guideline_ids", [])),
            "section_faiss": self.section_faiss_index is not None,
            "entity_faiss": self.entity_faiss_index is not None,
            "faiss_gpu": getattr(self, "use_faiss_gpu", False),
            "hybrid_section": getattr(self, "use_hybrid_section", False),
            "cross_encoder_model": getattr(self, "cross_encoder_model_name", None),
            "entity_indexes": list(self.entity_indexes.keys()),
            "neo4j_subgraph": self._neo4j_driver is not None,
            "available_regions": sorted(by_region.keys()) if by_region else [],
            "available_scopes": sorted(by_scope.keys()) if by_scope else [],
            "warnings": list(self._startup_warnings),
        }
