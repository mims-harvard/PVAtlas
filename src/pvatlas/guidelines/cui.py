"""Link guideline sections to the entities of the graph through UMLS.

A guideline section names drugs, diseases and adverse events in prose. These
functions map those names to UMLS Concept Unique Identifiers and attach the
identifiers to both the graph nodes and the guideline tree, so a section can
be reached from an entity and an entity from a section.

UMLS is licensed: obtain it from the US National Library of Medicine. The
mapping file is read from the path you pass; nothing is distributed here.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List

import networkx as nx

logger = logging.getLogger(__name__)


def load_umls_cui_mapping(umls_file: str) -> Dict[str, List[str]]:
    term_to_cui: Dict[str, List[str]] = {}
    if not os.path.exists(umls_file):
        print(f"[WARNING] UMLS file not found: {umls_file}")
        return term_to_cui

    print(f"[INFO] Loading UMLS CUI mappings from {umls_file}")

    try:
        if umls_file.endswith(".json"):
            with open(umls_file, "r", encoding="utf-8") as f:
                data = json.load(f)
                for item in data:
                    term = str(item.get("term", "")).lower().strip()
                    cui = str(item.get("cui", "")).strip()
                    if term and cui:
                        term_to_cui.setdefault(term, [])
                        if cui not in term_to_cui[term]:
                            term_to_cui[term].append(cui)

        elif "MRCONSO" in os.path.basename(umls_file):
            count = 0
            with open(umls_file, "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    parts = line.strip().split("|")
                    if len(parts) >= 15:
                        cui = parts[0]
                        lang = parts[1]
                        term = parts[14].lower().strip()
                        if lang == "ENG" and term and cui:
                            term_to_cui.setdefault(term, [])
                            if cui not in term_to_cui[term]:
                                term_to_cui[term].append(cui)
                            count += 1
            print(f"[INFO] Loaded {count} UMLS mappings from {len(term_to_cui)} unique terms")

        else:
            print(f"[WARNING] Unknown UMLS file format: {umls_file}")

    except Exception as e:
        print(f"[ERROR] Failed to load UMLS file: {e}")
        import traceback
        traceback.print_exc()

    return term_to_cui


def enrich_kg_with_all_cuis(G: nx.Graph, term_to_cui: Dict[str, List[str]]) -> Dict[str, Any]:
    stats = {
        "total_nodes": 0, 
        "enriched_nodes": 0, 
        "nodes_with_cuis": defaultdict(list),
 "by_node_type": defaultdict(lambda: {"total": 0, "enriched": 0}) # 
    }
    logger.info("[INFO] Enriching KG nodes with all CUIs from node_name...")

    for node_id, node_data in tqdm(G.nodes(data=True), desc="Enriching KG with CUI"):
        node_type = node_data.get("node_type", "")
        if node_type in ["guideline", "guideline_section", "knowledge_source"]:
            continue

        stats["total_nodes"] += 1
        stats["by_node_type"][node_type]["total"] += 1

        node_name = None
        for name_field in ["name", "node_name", "label", "title"]:
            if name_field in node_data and node_data[name_field]:
                node_name = str(node_data[name_field]).strip()
                if node_name:
                    break
        if not node_name:
            continue

        key = node_name.lower()
        if key in term_to_cui:
            cuis = term_to_cui[key]
            G.nodes[node_id]["cuis"] = cuis
            G.nodes[node_id]["cui"] = cuis[0]
            stats["enriched_nodes"] += 1
            stats["nodes_with_cuis"][node_type].extend(cuis)
            stats["by_node_type"][node_type]["enriched"] += 1

    logger.info(f"\n[INFO] ==================== KG CUI Enrichment Results ====================")
    logger.info(f"[INFO] Total nodes processed: {stats['total_nodes']}")
    logger.info(f"[INFO] Nodes enriched with CUI: {stats['enriched_nodes']}")
    if stats["total_nodes"] > 0:
        logger.info(f"[INFO] Overall enrichment rate: {stats['enriched_nodes']/stats['total_nodes']*100:.1f}%")
    
 # 
    logger.info(f"\n[INFO] CUI Coverage by Node Type:")
    for node_type in sorted(stats["by_node_type"].keys()):
        type_stats = stats["by_node_type"][node_type]
        total = type_stats["total"]
        enriched = type_stats["enriched"]
        rate = (enriched / total * 100) if total > 0 else 0.0
        logger.info(f"  - {node_type}: {enriched}/{total} ({rate:.1f}%)")
    
    logger.info(f"[INFO] =========================================================\n")
    return stats


def enrich_guideline_with_cuis(
    metadata_dict: Dict[str, dict],
    term_to_cui: Dict[str, List[str]],
    filepath_to_gid: Dict[str, str],
) -> Dict[str, dict]:
    guideline_cuis = {}
    print("[INFO] Extracting entities and CUIs from guideline metadata...")

    for filepath, metadata in tqdm(metadata_dict.items(), desc="Processing metadata"):
        if not isinstance(metadata, dict) or not metadata:
            continue
        raw_meta = metadata.get("raw_metadata", metadata)
        if not isinstance(raw_meta, dict):
            continue
        if filepath not in filepath_to_gid:
            continue

        gid = filepath_to_gid[filepath]

        guideline_type = str(raw_meta.get("guideline_type", "")).strip().lower()
        if "pharmacovigilance" in guideline_type:
            continue

        diseases_cuis, drugs_cuis, symptoms_cuis = [], [], []

        diseases = []
        pop = raw_meta.get("population", {})
        if isinstance(pop, dict):
            pop_diseases = pop.get("disease", [])
            if isinstance(pop_diseases, list):
                diseases.extend(pop_diseases)
        spec = raw_meta.get("specific_disease", [])
        if isinstance(spec, list):
            diseases.extend(spec)

        for disease in diseases:
            if not disease:
                continue
            key = str(disease).lower().strip()
            if key in term_to_cui:
                diseases_cuis.extend(term_to_cui[key])

        drugs = raw_meta.get("drugs", []) or []
        if not isinstance(drugs, list):
            drugs = []
        for drug in drugs:
            if not drug:
                continue
            key = str(drug).lower().strip()
            if key in term_to_cui:
                drugs_cuis.extend(term_to_cui[key])

        symptoms = raw_meta.get("symptoms", []) or []
        if not isinstance(symptoms, list):
            symptoms = []
        for s in symptoms:
            if not s:
                continue
            key = str(s).lower().strip()
            if key in term_to_cui:
                symptoms_cuis.extend(term_to_cui[key])

        adverse_events = raw_meta.get("adverse_events", []) or []
        if not isinstance(adverse_events, list):
            adverse_events = []
        for ev in adverse_events:
            if not ev:
                continue
            key = str(ev).lower().strip()
            if key in term_to_cui:
                symptoms_cuis.extend(term_to_cui[key])

        if diseases_cuis or drugs_cuis or symptoms_cuis:
            guideline_cuis[gid] = {
                "diseases_cuis": list(set(diseases_cuis)),
                "drugs_cuis": list(set(drugs_cuis)),
                "symptoms_cuis": list(set(symptoms_cuis)),
            }

    print(f"\n[INFO] Guideline CUI Extraction Results:")
    print(f"  Guidelines with CUI mappings: {len(guideline_cuis)}")
    return guideline_cuis


def match_guideline_tree_to_kg(G: nx.Graph, guideline_ids: List[str], guideline_cuis: Dict[str, dict]) -> Dict[str, int]:
    edge_stats = {"guideline_disease": 0, "guideline_drug": 0, "guideline_symptom": 0}
    print("[INFO] Matching guidelines to KG via CUI...")

    cui_to_nodes: Dict[str, List[str]] = {}
    for node_id, node_data in G.nodes(data=True):
        cuis = []
        if "cuis" in node_data and isinstance(node_data["cuis"], list):
            cuis.extend(node_data["cuis"])
        if "cui" in node_data and isinstance(node_data["cui"], str):
            cuis.append(node_data["cui"])
        for cui in cuis:
            cui_to_nodes.setdefault(cui, [])
            cui_to_nodes[cui].append(node_id)

    print(f"[INFO] Built CUI index with {len(cui_to_nodes)} entries")

    for gid in tqdm(guideline_ids, desc="Matching guidelines"):
        if gid not in G:
            continue
        if gid not in guideline_cuis:
            continue

        info = guideline_cuis[gid]

        for cui in info.get("diseases_cuis", []):
            for target in cui_to_nodes.get(cui, []):
                if G.nodes[target].get("node_type") == "disease" and not G.has_edge(gid, target):
                    G.add_edge(gid, target, relation="guideline_disease")
                    edge_stats["guideline_disease"] += 1

        for cui in info.get("drugs_cuis", []):
            for target in cui_to_nodes.get(cui, []):
                if G.nodes[target].get("node_type") == "drug" and not G.has_edge(gid, target):
                    G.add_edge(gid, target, relation="guideline_drug")
                    edge_stats["guideline_drug"] += 1

        for cui in info.get("symptoms_cuis", []):
            for target in cui_to_nodes.get(cui, []):
                if G.nodes[target].get("node_type") in SYMPTOM_LIKE_NODE_TYPES and not G.has_edge(gid, target):
                    G.add_edge(gid, target, relation="guideline_symptom")
                    edge_stats["guideline_symptom"] += 1

    print(f"\n[INFO] Guideline-to-KG Matching Results:")
    total_matched = sum(edge_stats.values())
    if total_matched > 0:
        for k, v in sorted(edge_stats.items(), key=lambda x: x[1], reverse=True):
            if v > 0:
                print(f"  ✓ {k}: {v} edges")
    else:
        print(f"  ⚠️  No edges matched (0 total)")
        print(f"  Possible reasons:")
        print(f"    - No matching CUIs found in KG nodes")
        print(f"    - KG nodes don't have CUI attributes")
        print(f"    - Guideline metadata doesn't contain disease/drug/symptom information")
    return edge_stats


# =============================================================================
# Main
# =============================================================================
