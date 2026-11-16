"""The precision indexes of the guideline store.

Stage two of a guideline query searches the sections of the ten guidelines
stage one kept. These builders produce the indexes that search reads: a
FAISS index over guideline descriptions, BM25 over section titles, a PV
keyword index, a drug-mention index, task relevance, document structure,
parent-child links and an index of the algorithms a guideline states.
"""

from __future__ import annotations

import json
import logging
import pickle
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np

logger = logging.getLogger(__name__)


# =============================================================================
# PV Task Keywords
# =============================================================================

PV_TASK_KEYWORDS: Dict[str, List[str]] = {
    "expectedness": [
        "expectedness", "expected adverse", "unexpected adverse", "listed", "unlisted",
        "reference safety information", "RSI", "SmPC", "summary of product characteristics",
        "company core data sheet", "CCDS", "USPI", "investigator brochure",
        "ICH E2A", "ICH E2D", "labeling", "listedness",
    ],
    "causality": [
        "causality", "causal assessment", "causal relationship", "WHO-UMC",
        "Naranjo", "Naranjo algorithm", "Naranjo scale", "Karch-Lasagna",
        "certain", "probable", "possible", "unlikely", "unassessable",
        "temporal relationship", "dechallenge", "rechallenge",
        "Bradford Hill", "attribution", "ICH E2A",
    ],
    "dili": [
        "RUCAM", "Roussel Uclaf", "drug-induced liver injury", "DILI",
        "hepatotoxicity", "hepatocellular", "cholestatic", "mixed pattern",
        "Hy's Law", "ALT", "AST", "bilirubin", "alkaline phosphatase",
        "CIOMS DILI", "liver injury scoring",
    ],
    "signal": [
        "signal detection", "signal management", "signal validation",
        "signal prioritization", "disproportionality", "PRR",
        "proportional reporting ratio", "ROR", "reporting odds ratio",
        "EBGM", "information component", "BCPNN",
        "CIOMS Working Group VIII",
    ],
    "seriousness": [
        "seriousness", "serious adverse event", "SAE",
        "death", "life-threatening", "hospitalization",
        "disability", "congenital anomaly", "medically important",
        "ICH E2A", "seriousness criteria",
    ],
    "expedited_reporting": [
        "expedited reporting", "15-day", "7-day", "clock start",
        "SUSAR", "IND safety report", "regulatory submission",
        "ICH E2A", "ICH E2D", "reporting timeline",
    ],
    "meddra": [
        "MedDRA", "preferred term", "system organ class", "SOC",
        "high level term", "HLT", "HLGT", "LLT",
        "standardised MedDRA queries", "SMQ", "medical coding",
    ],
    "case_validity": [
        "ICSR", "individual case safety report", "minimum criteria",
        "valid report", "case validity", "identifiable patient",
        "four elements", "ICH E2B", "E2B(R3)",
    ],
    "benefit_risk": [
        "benefit-risk", "risk characterization", "risk management plan",
        "RMP", "REMS", "PBRER", "PSUR",
    ],
    "pregnancy": [
        "pregnancy", "teratogenicity", "fetal exposure",
        "pregnancy registry", "breastfeeding", "lactation",
        "childbearing potential",
    ],
    "pediatric": [
        "pediatric", "paediatric", "neonatal", "ICH E11",
        "pediatric use", "juvenile",
    ],
    "confounding": [
        "confounding", "alternative explanation", "concomitant medication",
        "comorbidity", "competing cause",
    ],
    "drug_interaction": [
        "drug-drug interaction", "DDI", "CYP450",
        "pharmacokinetic interaction", "enzyme inhibitor", "enzyme inducer",
    ],
    "adr_type_classification": [
        "type A", "type B", "type C", "type D", "type E",
        "augmented", "bizarre", "dose-related", "idiosyncratic",
        "Rawlins-Thompson", "adverse drug reaction classification",
        "dose-dependent", "immunological", "hypersensitivity",
    ],
    "medication_error": [
        "medication error", "prescribing error", "dispensing error",
        "administration error", "wrong dose", "wrong drug", "wrong route",
        "near miss", "medication safety",
    ],
    "case_narrative": [
        "case narrative", "ICSR narrative", "narrative construction",
        "case summary", "medical history", "clinical course",
        "CIOMS form", "E2B narrative",
    ],
    "followup_assessment": [
        "follow-up", "follow up", "additional information",
        "missing information", "incomplete report",
        "follow-up request", "data completeness",
    ],
    "signal_prioritization": [
        "signal prioritization", "signal priority", "signal ranking",
        "impact analysis", "public health impact",
        "signal work-up", "triage",
    ],
    "signal_validation": [
        "signal validation", "signal evaluation", "signal confirmation",
        "clinical review", "signal assessment",
        "validated signal", "refuted signal",
    ],
    "emerging_risk": [
        "emerging risk", "emerging safety", "new safety signal",
        "risk identification", "safety concern",
        "post-marketing surveillance", "newly identified risk",
    ],
    "risk_characterization": [
        "risk characterization", "risk quantification", "risk estimate",
        "incidence rate", "exposure-adjusted", "risk factor",
        "risk management", "risk profile",
    ],
}

_ALL_PV_KEYWORDS: Set[str] = set()
for _kws in PV_TASK_KEYWORDS.values():
    for _kw in _kws:
        _ALL_PV_KEYWORDS.add(_kw.lower())


# Known algorithms
KNOWN_ALGORITHMS = [
    {"name": "RUCAM", "aliases": ["RUCAM", "Roussel Uclaf", "RUCAM scale", "CIOMS scale"], "task": "dili"},
    {"name": "Naranjo", "aliases": ["Naranjo", "Naranjo algorithm", "Naranjo scale"], "task": "causality"},
    {"name": "WHO-UMC", "aliases": ["WHO-UMC", "WHO UMC", "WHO causality", "Uppsala Monitoring"], "task": "causality"},
    {"name": "Hy's Law", "aliases": ["Hy's Law", "Hys Law"], "task": "dili"},
    {"name": "Bradford Hill", "aliases": ["Bradford Hill", "Hill's criteria"], "task": "causality"},
    {"name": "ICH E2A Expedited Reporting", "aliases": ["ICH E2A", "expedited reporting criteria"], "task": "expedited_reporting"},
    {"name": "ICH E2B ICSR Criteria", "aliases": ["ICH E2B", "E2B(R3)", "minimum ICSR criteria"], "task": "case_validity"},
    {"name": "Seriousness Criteria", "aliases": ["seriousness criteria", "SAE criteria"], "task": "seriousness"},
]

_CROSS_REF_PATTERNS = [
    re.compile(r"ICH\s+(E\d+[A-Z]?(?:\([A-Z]\d+\))?)", re.I),
    re.compile(r"CIOMS\s+(?:Working\s+Group\s+)?([IVXLC]+)", re.I),
    re.compile(r"GVP\s+Module\s+([IVXLC]+)", re.I),
]

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "has", "he", "in", "is", "it", "its", "of", "on", "or", "that",
    "the", "to", "was", "were", "will", "with",
}

def _tokenize(text: str) -> List[str]:
    tokens = re.findall(r"[a-zA-Z0-9]+(?:[-'][a-zA-Z0-9]+)*", text.lower())
    return [t for t in tokens if t not in _STOPWORDS and len(t) >= 2]


# =============================================================================
# Index builders
# =============================================================================

def build_guideline_description_faiss(guideline_index: Dict, model_name: str, output_dir: Path) -> None:
    """Build FAISS index on guideline descriptions with MedCPT embeddings."""
    logger.info("=== Building guideline description FAISS ===")
    try:
        import faiss
        from sentence_transformers import SentenceTransformer
    except ImportError:
        logger.error("Need: pip install faiss-cpu sentence-transformers")
        return

    model = SentenceTransformer(model_name)
    dim = model.get_sentence_embedding_dimension()

    gids = sorted(guideline_index.keys())
    texts = []
    for gid in gids:
        info = guideline_index[gid]
        parts = [info.get("title", "") or ""]
        desc = info.get("description", "") or ""
        if desc:
            parts.append(desc[:500])
        org = info.get("organization", "") or ""
        if org:
            parts.append(f"Organization: {org}")
        kws = info.get("keywords", []) or []
        kws = [str(k) for k in kws if k is not None]
        if kws:
            parts.append("Keywords: " + ", ".join(kws[:20]))
        texts.append(" | ".join(parts))

    logger.info(f"  Encoding {len(texts)} guidelines with {model_name} (dim={dim})...")
    embeddings = model.encode(texts, normalize_embeddings=True, show_progress_bar=True, batch_size=64)
    embeddings = np.array(embeddings, dtype=np.float32)

    index = faiss.IndexFlatIP(dim)
    index.add(embeddings)
    faiss.write_index(index, str(output_dir / "guideline_description_faiss.index"))

    id_map = {
        "guideline_id_to_index": {gid: i for i, gid in enumerate(gids)},
        "guideline_index_to_id": gids,
        "num_embeddings": len(gids),
        "embedding_dim": dim,
        "model": model_name,
    }
    with open(output_dir / "guideline_description_faiss_id_map.pkl", "wb") as f:
        pickle.dump(id_map, f)
    logger.info(f"  Done: {len(gids)} guidelines, dim={dim}")


def build_section_title_bm25(section_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building section title BM25 ===")
    try:
        from rank_bm25 import BM25Okapi
    except ImportError:
        logger.error("Need: pip install rank_bm25")
        return
    sids = sorted(section_index.keys())
    tokenized = []
    titles = []
    for sid in sids:
        sec = section_index[sid]
        combined = f"{sec.get('title', '')} {sec.get('section_path', '')}"
        titles.append(combined)
        tokenized.append(_tokenize(combined))
    bm25 = BM25Okapi(tokenized)
    with open(output_dir / "section_title_bm25.pkl", "wb") as f:
        pickle.dump({"bm25": bm25, "section_ids": sids, "titles": titles}, f)
    logger.info(f"  Done: {len(sids)} titles")


def build_pv_keyword_index(guideline_index: Dict, section_index: Dict,
                           hierarchy_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building PV keyword index ===")
    kw_to_gl: Dict[str, Set[str]] = defaultdict(set)
    kw_to_sec: Dict[str, Set[str]] = defaultdict(set)

    for gid, info in guideline_index.items():
        text = " ".join([
            info.get("title", "") or "",
            info.get("description", "") or "",
            " ".join(str(k) for k in (info.get("keywords", []) or []) if k is not None),
        ]).lower()
        for kw in _ALL_PV_KEYWORDS:
            if kw in text:
                kw_to_gl[kw].add(gid)

    for sid, sec in section_index.items():
        combined = ((sec.get("title", "") or "") + " " + (sec.get("text", "") or "")[:2000]).lower()
        for kw in _ALL_PV_KEYWORDS:
            if kw in combined:
                kw_to_sec[kw].add(sid)

    result = {
        "keyword_to_guidelines": {kw: sorted(gids) for kw, gids in kw_to_gl.items()},
        "keyword_to_sections": {kw: sorted(sids) for kw, sids in kw_to_sec.items()},
        "task_keywords": PV_TASK_KEYWORDS,
        "num_keywords": len(kw_to_gl),
    }
    with open(output_dir / "pv_keyword_index.pkl", "wb") as f:
        pickle.dump(result, f)
    logger.info(f"  Done: {len(kw_to_gl)} → guidelines, {len(kw_to_sec)} → sections")


def build_drug_mention_index(section_index: Dict, drug_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building drug mention index ===")
    by_name = drug_index.get("by_name", {})
    drug_lower = {name.lower(): name for name in by_name if len(name) >= 4}
    first_word_map: Dict[str, List[str]] = defaultdict(list)
    for dl in drug_lower:
        first = dl.split()[0] if dl.split() else dl
        first_word_map[first].append(dl)

    d2s: Dict[str, List[str]] = defaultdict(list)
    for i, (sid, sec) in enumerate(section_index.items()):
        text_l = ((sec.get("title", "") or "") + " " + (sec.get("text", "") or "")[:3000]).lower()
        words = set(text_l.split())
        for word in words:
            if word in first_word_map:
                for dl in first_word_map[word]:
                    if dl in text_l:
                        d2s[drug_lower[dl]].append(sid)
        if (i + 1) % 10000 == 0:
            logger.info(f"    {i+1}/{len(section_index)}")

    result = {"drug_to_sections": {d: sorted(set(s)) for d, s in d2s.items()}, "num_drugs_found": len(d2s)}
    with open(output_dir / "drug_mention_index.pkl", "wb") as f:
        pickle.dump(result, f)
    logger.info(f"  Done: {len(d2s)} drugs")


def build_guideline_task_relevance(guideline_index: Dict, guideline_type_index: Dict,
                                   section_index: Dict, hierarchy_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building guideline task relevance ===")
    g2s = hierarchy_index.get("guideline_to_sections", {})
    pv_ids = set(guideline_type_index.get("pv_guideline_ids", []))

    task_to_gl: Dict[str, List[Dict]] = {}
    for task_type, keywords in PV_TASK_KEYWORDS.items():
        kw_set = {kw.lower() for kw in keywords}
        scored = []
        for gid in pv_ids:
            info = guideline_index.get(gid, {})
            meta_text = ((info.get("title", "") or "") + " " + (info.get("description", "") or "")).lower()
            meta_hits = sum(1 for kw in kw_set if kw in meta_text)
            sec_hits = 0
            for sid in g2s.get(gid, []):
                sec = section_index.get(sid, {})
                combined = ((sec.get("title", "") or "") + " " + (sec.get("text", "") or "")[:2000]).lower()
                sec_hits += sum(1 for kw in kw_set if kw in combined)
            total = meta_hits * 3 + sec_hits
            if total > 0:
                scored.append({"guideline_id": gid, "score": total,
                               "title": info.get("title", ""), "organization": info.get("organization", "")})
        scored.sort(key=lambda x: -x["score"])
        task_to_gl[task_type] = scored[:30]
    with open(output_dir / "guideline_task_relevance.pkl", "wb") as f:
        pickle.dump(task_to_gl, f)
    logger.info(f"  Done: {len(task_to_gl)} task types")


def build_guideline_structure_index(guideline_index: Dict, section_index: Dict,
                                    hierarchy_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building guideline structure index ===")
    g2s = hierarchy_index.get("guideline_to_sections", {})
    structures: Dict[str, Dict] = {}

    for gid, sec_ids in g2s.items():
        info = guideline_index.get(gid, {})
        sections = []
        for sid in sec_ids:
            sec = section_index.get(sid, {})
            sections.append({
                "section_id": sid, "title": sec.get("title", ""),
                "level": sec.get("level", 1), "section_path": sec.get("section_path", ""),
                "text_length": len(sec.get("text", "")),
            })
        sections.sort(key=lambda s: s["section_id"])

        root_children = []
        stack = []
        for sec in sections:
            node = {"section_id": sec["section_id"], "title": sec["title"],
                    "level": sec["level"], "path": sec["section_path"],
                    "text_length": sec["text_length"], "children": []}
            while stack and stack[-1][0] >= sec["level"]:
                stack.pop()
            if stack:
                stack[-1][1]["children"].append(node)
            else:
                root_children.append(node)
            stack.append((sec["level"], node))

        structures[gid] = {"guideline_id": gid, "title": info.get("title", ""),
                           "organization": info.get("organization", ""),
                           "num_sections": len(sections), "tree": root_children}

    with open(output_dir / "guideline_structure_index.pkl", "wb") as f:
        pickle.dump(structures, f)
    logger.info(f"  Done: {len(structures)} trees")


def build_section_parent_child_index(section_index: Dict, hierarchy_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building section parent-child index ===")
    g2s = hierarchy_index.get("guideline_to_sections", {})
    p2c: Dict[str, List[str]] = defaultdict(list)
    c2p: Dict[str, str] = {}
    siblings: Dict[str, List[str]] = defaultdict(list)

    for gid, sec_ids in g2s.items():
        sections = [(sid, section_index.get(sid, {}).get("level", 1)) for sid in sec_ids]
        sections.sort(key=lambda s: s[0])
        stack = []
        level_groups: Dict[str, List[str]] = defaultdict(list)
        for sid, level in sections:
            while stack and stack[-1][1] >= level:
                stack.pop()
            if stack:
                parent = stack[-1][0]
                p2c[parent].append(sid)
                c2p[sid] = parent
                level_groups[parent].append(sid)
            stack.append((sid, level))
        for parent, children in level_groups.items():
            for child in children:
                siblings[child] = children

    result = {"parent_to_children": dict(p2c), "child_to_parent": dict(c2p),
              "section_siblings": dict(siblings)}
    with open(output_dir / "section_parent_child_index.pkl", "wb") as f:
        pickle.dump(result, f)
    logger.info(f"  Done: {len(p2c)} parents, {len(c2p)} children")


def build_algorithm_index(section_index: Dict, guideline_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building algorithm index ===")
    algorithms = []
    for algo in KNOWN_ALGORITHMS:
        pattern = re.compile("|".join(re.escape(a) for a in algo["aliases"]), re.I)
        matches = []
        for sid, sec in section_index.items():
            title = sec.get("title", "") or ""
            text = sec.get("text", "") or ""
            if pattern.search(f"{title} {text}"):
                gid = sec.get("guideline_id", "")
                m = pattern.search(text)
                snippet = text[max(0, m.start()-200):m.end()+800] if m else text[:1000]
                matches.append({
                    "section_id": sid, "guideline_id": gid,
                    "guideline_title": guideline_index.get(gid, {}).get("title", ""),
                    "section_title": title, "section_path": sec.get("section_path", ""),
                    "is_primary": bool(pattern.search(title)),
                    "snippet": snippet, "text_length": len(text),
                })
        matches.sort(key=lambda x: (-x["is_primary"], -x["text_length"]))
        algorithms.append({"name": algo["name"], "task": algo["task"],
                           "num_sections": len(matches),
                           "primary_sections": [m for m in matches if m["is_primary"]],
                           "all_sections": matches[:20]})
        logger.info(f"  {algo['name']}: {len(matches)} sections ({sum(1 for m in matches if m['is_primary'])} primary)")
    with open(output_dir / "algorithm_index.pkl", "wb") as f:
        pickle.dump(algorithms, f)


def build_cross_reference_index(guideline_index: Dict, section_index: Dict,
                                hierarchy_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building cross-reference index ===")
    g2s = hierarchy_index.get("guideline_to_sections", {})
    gl_kw_to_id: Dict[str, str] = {}
    for gid, info in guideline_index.items():
        title = info.get("title", "") or ""
        for pat in _CROSS_REF_PATTERNS:
            for m in pat.finditer(title):
                gl_kw_to_id[m.group(0).upper()] = gid

    gl_refs: Dict[str, Set[str]] = defaultdict(set)
    concept_to_gl: Dict[str, Set[str]] = defaultdict(set)
    for gid, sec_ids in g2s.items():
        for sid in sec_ids:
            text = (section_index.get(sid, {}).get("text", "") or "")[:5000]
            for pat in _CROSS_REF_PATTERNS:
                for m in pat.finditer(text):
                    ref_key = m.group(0).upper()
                    ref_gid = gl_kw_to_id.get(ref_key)
                    if ref_gid and ref_gid != gid:
                        gl_refs[gid].add(ref_gid)
                    concept_to_gl[ref_key].add(gid)

    result = {"guideline_references": {g: sorted(r) for g, r in gl_refs.items()},
              "concept_to_guidelines": {c: sorted(g) for c, g in concept_to_gl.items()}}
    with open(output_dir / "cross_reference_index.pkl", "wb") as f:
        pickle.dump(result, f)
    logger.info(f"  Done: {len(gl_refs)} guidelines with refs, {len(concept_to_gl)} concepts")


def build_table_index(section_index: Dict, guideline_index: Dict, output_dir: Path) -> None:
    logger.info("=== Building table index ===")
    _TABLE_PAT = re.compile(r"\[TABLE\s+\d+\]", re.I)
    tables = []
    for sid, sec in section_index.items():
        text = sec.get("text", "") or ""
        title = sec.get("title", "") or ""
        if _TABLE_PAT.search(text) or re.match(r"Table\s+\d+", title, re.I):
            gid = sec.get("guideline_id", "")
            tables.append({
                "table_id": f"tbl_{sid}", "section_id": sid, "guideline_id": gid,
                "guideline_title": guideline_index.get(gid, {}).get("title", ""),
                "section_title": title, "section_path": sec.get("section_path", ""),
                "text_length": len(text), "preview": text[:500],
            })
    with open(output_dir / "table_index.pkl", "wb") as f:
        pickle.dump(tables, f)
    logger.info(f"  Done: {len(tables)} tables")
