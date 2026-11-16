#!/usr/bin/env python3
"""
python -m pvatlas.guidelines.build

The guideline pipeline: Markdown to section tree to graph to indexes.

Deduplication of the metadata:
  * load_metadata() now de-duplicates entries with identical (organization, pdf_url).
    Root cause: NICE's Pathways publishing model cross-references the same PDF
    from many disease category pages; the crawler stores the same file under
    multiple folders, producing duplicate guideline entries.
    Measured on the metadata file:
      - 6199 raw → 3956 unique (organization, pdf_url)
      - 2243 duplicate entries removed
      - "Suspected cancer" (NICE) went from 35 copies → 1 canonical
    Downstream effect: de-duplicated FAISS, fewer but more trustworthy retrieval
    hits, smaller KG, and cleaner guideline_index.pkl.

Three properties that matter:
  1. HTML <table> content is PRESERVED (dropping it loses the RUCAM scoring table)
  2. MedCPT embeddings (768d, biomedical-specific) instead of MiniLM (384d)
  3. Stricter boilerplate filtering
  4. Builds the precision indexes (guideline FAISS, title BM25, keyword)

Two-phase operation:
  Phase 1 (--phase 1):  MD → parse → filter → KG → embeddings → base indexes
                         (guideline_index, section_index, hierarchy_index, etc.)
  Phase 2 (--phase 2):  Build the precision indexes on top of phase 1
                         (guideline_description_faiss, section_title_bm25, etc.)
  Default (no --phase):  Run both phases.

Usage:
  # Full reprocessing (both phases)
  python python -m pvatlas.guidelines.build \\
      --guideline_dir  /path/to/Guidelines_Processed0316 \\
      --metadata_file  /path/to/metadata_flat_Guidelines_Processed6199.json \\
      --kg_input       /path/to/kg_graph_new.gpickle \\
      --output_dir     /path/to/INDEX_DIR \\
      --model ncbi/MedCPT-Query-Encoder

  # Disable dedup, to compare against the undeduplicated metadata
  python python -m pvatlas.guidelines.build \\
      --no_dedup ...

  # Phase 2 only (if phase 1 indexes already exist)
  python python -m pvatlas.guidelines.build \\
      --phase 2 \\
      --output_dir /path/to/INDEX_DIR
"""

from __future__ import annotations

import argparse
import hashlib
import html as html_module
import json
import logging
import os
import pickle
import re
import sys
import time
import unicodedata
from collections import OrderedDict, defaultdict
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
from tqdm import tqdm

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# Defaults
_DEFAULT_GUIDELINE_DIR = "${GUIDELINES_DIR}"
_DEFAULT_METADATA = "${KG_DIR}/metadata_flat.json"
_DEFAULT_KG_INPUT = "${KG_DIR}/kg_graph_new.gpickle"
_DEFAULT_OUTPUT = "${INDEX_DIR}"
_DEFAULT_MODEL = "ncbi/MedCPT-Query-Encoder"


# =============================================================================
# Text cleaning
# =============================================================================

_ZERO_WIDTH_CHARS = {"\u200b", "\u200c", "\u200d", "\ufeff", "\u2060", "\u00ad"}
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UNWANTED_SPECIAL_CHARS = re.compile(
    r"[\u2000-\u200F\u2028-\u202F\u205F-\u206F\uFEFF\u200B-\u200D\u2060]"
)


def clean_unicode(text: str) -> str:
    if not isinstance(text, str):
        return ""
    text = html_module.unescape(text)
    text = unicodedata.normalize("NFKC", text)
    for ch in _ZERO_WIDTH_CHARS:
        text = text.replace(ch, "")
    text = _CONTROL_CHARS_RE.sub(" ", text)
    text = _UNWANTED_SPECIAL_CHARS.sub(" ", text)
    text = text.replace("\u00a0", " ")
    return text


def normalize_whitespace(text: str, keep_newlines: bool = False) -> str:
    if not text:
        return ""
    if keep_newlines:
        lines = text.split("\n")
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in lines]
        text = "\n".join(lines)
        text = re.sub(r"\n{3,}", "\n\n", text)
    else:
        text = re.sub(r"\s+", " ", text)
    return text.strip()


def make_embedding_text(raw_text: str, max_chars: int = None, keep_newlines: bool = False) -> str:
    text = clean_unicode(raw_text)
    text = normalize_whitespace(text, keep_newlines=keep_newlines)
    if max_chars and len(text) > max_chars:
        text = text[:max_chars]
    return text


def hash_for_embedding(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


# =============================================================================
# HTML table to structured text
# =============================================================================

_TABLE_TAG_RE = re.compile(r"<table[^>]*>(.*?)</table>", re.DOTALL | re.IGNORECASE)
_TR_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.DOTALL | re.IGNORECASE)
_TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.DOTALL | re.IGNORECASE)
_TH_RE = re.compile(r"<th[^>]*>(.*?)</th>", re.DOTALL | re.IGNORECASE)
_STRIP_TAGS_RE = re.compile(r"<[^>]+>")


def _strip_html_tags(text: str) -> str:
    return _STRIP_TAGS_RE.sub("", text).strip()


def parse_html_table(html: str) -> List[Dict[str, Any]]:
    """Parse an HTML <table> into a list of row dicts.
    Returns: [{"_row_idx": 0, "col0": "val", "col1": "val", ...}, ...]
    Also returns a readable text version."""
    rows_data = []
    for tr_match in _TR_RE.finditer(html):
        tr_content = tr_match.group(1)
        cells = []
        for cell_match in list(_TH_RE.finditer(tr_content)) + list(_TD_RE.finditer(tr_content)):
            cells.append(_strip_html_tags(cell_match.group(1)))
        if cells:
            rows_data.append(cells)
    return rows_data


def html_table_to_text(html: str) -> str:
    """Convert HTML table to readable plain text with | separators."""
    rows = parse_html_table(html)
    if not rows:
        return _strip_html_tags(html)
    lines = []
    for row in rows:
        lines.append(" | ".join(row))
    return "\n".join(lines)


def html_table_to_json(html: str) -> List[Dict[str, str]]:
    """Convert HTML table to JSON. First row as header if it looks like one."""
    rows = parse_html_table(html)
    if len(rows) < 2:
        return [{"row": " | ".join(r)} for r in rows]

    # Use first row as header
    headers = rows[0]
    result = []
    for row in rows[1:]:
        entry = {}
        for i, cell in enumerate(row):
            key = headers[i] if i < len(headers) else f"col{i}"
            entry[key] = cell
        result.append(entry)
    return result


def extract_tables_from_text(text: str) -> Tuple[str, List[Dict]]:
    """Extract all <table>...</table> from text.
    Returns: (text_with_tables_replaced_by_readable_version, extracted_tables_json)"""
    tables_json = []

    def replace_table(match):
        table_html = match.group(0)
        readable = html_table_to_text(table_html)
        json_data = html_table_to_json(table_html)
        tables_json.append({
            "text": readable,
            "json": json_data,
            "num_rows": len(json_data),
        })
        # Replace HTML with readable text version
        return f"\n[TABLE {len(tables_json)}]\n{readable}\n[/TABLE]\n"

    new_text = _TABLE_TAG_RE.sub(replace_table, text)
    return new_text, tables_json


# =============================================================================
# Markdown parsing, with tables preserved
# =============================================================================

def _extract_inline_plain_text(token) -> str:
    """Extract plain text from inline token, stripping markdown formatting."""
    if token is None:
        return ""
    if not hasattr(token, "children") or token.children is None:
        return token.content or ""
    parts = []
    for child in token.children:
        if child.type == "text":
            parts.append(child.content or "")
        elif child.type == "code_inline":
            parts.append(child.content or "")
        elif child.type == "softbreak":
            parts.append(" ")
        elif child.type == "hardbreak":
            parts.append("\n")
        elif child.type in ("html_inline",):
            # Preserve HTML inline tags (might contain <sub>, <sup> etc.)
            parts.append(child.content or "")
    return "".join(parts)


def _extract_token_text(token) -> str:
    """Extract text from token. Preserves HTML tables as readable text."""
    if token is None:
        return ""
    if token.type == "inline":
        return _extract_inline_plain_text(token)
    if token.type in ("code_block", "fence"):
        return token.content or ""
    # preserve html_block content, tables above all
    if token.type == "html_block":
        content = token.content or ""
        if "<table" in content.lower() or "<tr" in content.lower():
            # Convert HTML table to readable text
            readable = html_table_to_text(content)
            return readable if readable else ""
        # Other HTML blocks: strip tags but keep text
        return _strip_html_tags(content)
    return ""


# Roman numerals that are also single letters (C=100, D=500, L=50, M=1000)
# Need to disambiguate: "C. Expectedness" = letter C (level 2), not Roman 100
_VALID_ROMAN_CHAPTER = re.compile(
    r'^(I{1,3}|IV|VI{0,3}|IX|XI{0,3}|XIV|XV|XVI{0,3}|XIX|XX)\.\s',
    re.IGNORECASE,
)

# EMA GVP numbering: I.A., P.II.A.1.1., XVI.Add.II.3., VI.Add.II.5.
# Two patterns:
#   Standard: Module.Section(Letter)[.N[.M]] — e.g. I.A., V.B.1., P.II.A.1.1.
#   Addendum: Module.Add.N.M — e.g. XVI.Add.I.1., XVI.Add.II.3.
_GVP_STANDARD = re.compile(
    r'^(?:P\.)?'                  # Optional P. prefix
    r'[IVXLC]+\.'                # Module Roman + dot
    r'([A-Z])'                   # Section letter (distinguishes from "I. INTRO")
    r'(?:\.(\d+))?'              # .N
    r'(?:\.(\d+))?'              # .N.M
    r'(?:\.(\d+))?'              # .N.M.P
    r'[\.\s]'
)
_GVP_ADDENDUM = re.compile(
    r'^(?:P\.)?'
    r'[IVXLC]+\.'                # Module Roman
    r'Add\.'                     # Addendum marker
    r'[IVXLC]+\.'                # Addendum number (Roman)
    r'(\d+)'                     # Section number
    r'(?:\.(\d+))?'              # .N
    r'[\.\s]'
)


def infer_heading_level(title: str) -> int:
    """Infer section heading level from title text pattern.

    PDF→MD conversion loses heading levels (all become h1).
    We recover them from numbering/formatting patterns in the title.

    Handles:
      - Roman numerals: I., II., III. → level 1
      - Letter sections: A., B., C. → level 2
      - Numbered items: 1., 2., 3. → level 3
      - Dotted numbering: 2.4.2 → level by depth
      - EMA GVP numbering: I.A., V.B.1., P.II.A.1.1. → level 2-4
      - CHAPTER N → level 1
      - Unnumbered: infer from formatting
    """
    t = title.strip()
    if not t:
        return 1

    # ── EMA GVP numbering (must check BEFORE other rules) ──
    # Standard: I.A. → h2, I.B.1. → h3, V.B.2.1. → h4, P.II.A.1.1. → h4
    gvp_s = _GVP_STANDARD.match(t)
    if gvp_s:
        _, n1, n2, n3 = gvp_s.groups()
        if n3:
            return 4
        elif n2:
            return 4
        elif n1:
            return 3
        else:
            return 2

    # Addendum: XVI.Add.I.1. → h3, XVI.Add.II.3. → h3, VI.Add.II.5. → h3
    gvp_a = _GVP_ADDENDUM.match(t)
    if gvp_a:
        n1, n2 = gvp_a.groups()
        if n2:
            return 4
        return 3

    # Article N (EMA legal documents)
    if re.match(r'^Article\s+\d+', t, re.I):
        return 2

    # ── Standard numbering ──

    # CHAPTER N → level 1
    if re.match(r'^CHAPTER\s+\d+', t, re.I):
        return 1

    # Roman numeral chapters: I., II., III., IV., IX., X., XI.
    # BUT NOT single letters that happen to be Roman (C., D., L., M.)
    if _VALID_ROMAN_CHAPTER.match(t):
        return 1

    # Single letter + dot: A., B., C., D. → level 2
    if re.match(r'^[A-Z]\.\s', t):
        return 2

    # Dotted numbering: 2.4, 2.4.2 → count parts
    m = re.match(r'^(\d+\.\d+(?:\.\d+)*)\s', t)
    if m:
        return min(len(m.group(1).split('.')), 4)

    # Single number + dot + space: '1. Adverse Event' → level 3
    if re.match(r'^\d+\.\s', t):
        return 3

    # Single number + space (NO dot): '1 Recommendations' → level 1
    if re.match(r'^\d+\s+[A-Z]', t):
        return 1

    # (a), (b), (i), (ii) → level 4
    if re.match(r'^\([a-z]+\)', t):
        return 4

    # ALL CAPS + long → likely chapter title
    if t.isupper() and len(t) > 15:
        return 1

    # Default
    return 2


def parse_markdown_to_tree(md_parser, markdown_text: str, guideline_title: str = "ROOT") -> Dict:
    """Parse markdown into tree structure. Preserves table content and infers heading levels."""
    tokens = md_parser.parse(markdown_text)
    nodes = []
    cur_node = None
    cur_text_parts = []
    cur_tables = []  # tables, tracked per section

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "heading_open":
            if cur_node is not None:
                raw = "\n".join(cur_text_parts)
                raw = clean_unicode(raw)
                raw = normalize_whitespace(raw, keep_newlines=True)
                cur_node["text"] = raw
                cur_node["tables"] = cur_tables
                nodes.append(cur_node)

            # infer the level from the title: the PDF conversion loses heading levels
            title_tok = tokens[i + 1] if i + 1 < len(tokens) else None
            title = _extract_inline_plain_text(title_tok).strip()
            title = clean_unicode(title)
            title = normalize_whitespace(title, keep_newlines=False)
            level = infer_heading_level(title)
            cur_node = {"level": level, "title": title, "text": "", "children": [], "tables": []}
            cur_text_parts = []
            cur_tables = []
        else:
            if cur_node is not None:
                piece = _extract_token_text(tok)
                if piece:
                    cur_text_parts.append(piece)
                # extract tables as structured data as well
                if tok.type == "html_block" and ("<table" in (tok.content or "").lower()):
                    table_json = html_table_to_json(tok.content or "")
                    if table_json:
                        cur_tables.append({
                            "json": table_json,
                            "text": html_table_to_text(tok.content or ""),
                        })
        i += 1

    if cur_node is not None:
        raw = "\n".join(cur_text_parts)
        raw = clean_unicode(raw)
        raw = normalize_whitespace(raw, keep_newlines=True)
        cur_node["text"] = raw
        cur_node["tables"] = cur_tables
        nodes.append(cur_node)

    if not nodes:
        body = clean_unicode(markdown_text)
        body = normalize_whitespace(body, keep_newlines=True)
        return {"title": guideline_title, "children": [], "text": body, "tables": []}

    root = {"title": guideline_title, "children": [], "text": "", "tables": []}
    stack = [(0, root)]
    for n in nodes:
        level = n["level"]
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack[-1][1]["children"].append(n)
        stack.append((level, n))
    return root


# =============================================================================
# Section filtering
# =============================================================================

_USELESS_TITLES = {
    "acknowledgement", "acknowledgements", "acknowledgment", "acknowledgments",
    "reference", "references", "citation", "citations", "bibliography",
    "copyright", "disclaimer", "legal notice", "privacy policy",
    "conflict of interest", "conflicts of interest", "competing interests",
    "funding", "funding statement", "financial disclosure",
    "author contributions", "declaration of interests", "disclosures",
    "endnotes", "footnotes", "notes", "endnote", "footnote",
    "metadata", "document information", "document details",
    "table of contents", "contents", "index",
    "list of tables", "list of figures", "list of boxes",
    "cover page", "cover", "title page", "blank page", "blank",
    "this page intentionally left blank",
    "appendix", "appendices", "supplementary", "supplementary material",
    "glossary", "abbreviation", "abbreviations", "acronym", "acronyms",
    "version history", "revision history", "change log", "changelog",
    "publication history", "document history",
    "contact information", "contact us", "how to cite",
    "about this guideline", "about this document", "how to use this guideline",
    "scope of guidance", "scope of this guideline", "who is it for",
    "foreword", "preface", "terms of use", "terms and conditions",
    "works cited",
    # boilerplate common to every organization
    "your responsibility", "update information", "marketing authorisation indication",
    "disclosure", "disclosures", "competing interest",
    "financial support", "financial disclosure",
    "abstract", "keywords", "overview", "context",
    "regulatory information", "quality statement",
    "committee members", "committee discussion",
    "how the recommendations might affect practice",
    "putting this guideline into practice",
    "terms used in this guideline", "who developed this",
    "what is this guideline about", "audit support",
    "external links", "related links", "useful links",
}


def _looks_like_citation_line(line: str) -> bool:
    return bool(re.match(r"^\s*\[?\d{1,4}[\].)]\s", line))


def _reference_list_ratio(text: str) -> float:
    lines = [l for l in text.split("\n") if l.strip()]
    if len(lines) < 3:
        return 0.0
    ref_lines = sum(1 for l in lines if _looks_like_citation_line(l))
    return ref_lines / len(lines)


def is_meaningful_section(title: str, text: str) -> bool:
    """Check if section is meaningful (not boilerplate).

    STRICTLY filters out: acknowledgements, references, disclaimers, etc.
    These have a large negative impact on retrieval quality if left in."""
    title_lower = (title or "").strip().lower()

    # Exact match or prefix match against useless titles
    if any(title_lower == ut or title_lower.startswith(ut + " ") or
           title_lower.startswith(ut + ":") or ut in title_lower
           for ut in _USELESS_TITLES):
        return False

    # Additional strict patterns (regex for edge cases)
    _STRICT_USELESS_PATTERNS = [
        r"^references?\s*$",           # "Reference", "References"
        r"^references?\s*[\[\(]",      # "References [1-50]"
        r"^cited\s+references",        # "Cited references"
        r"^acknowledg",                # Any form of acknowledgement
        r"^works?\s+cited",
        r"^conflicts?\s+of\s+interest",
        r"^competing\s+interest",
        r"^financial\s+disclos",
        r"^author\s+(?:contribution|affiliation|information)",
        r"^about\s+(?:this|the)\s+(?:guideline|document|publication)",
        r"^(?:how|who)\s+(?:to|is|are|developed|should)",
        r"^committee\s+(?:member|discussion|composition)",
        r"^(?:editorial|peer)\s+(?:review|board|comment)",
        r"^(?:your|our)\s+responsibility",
        r"^update\s+information",
        r"^(?:list|table)\s+of\s+(?:table|figure|box|abbreviation|acronym)",
    ]
    if any(re.match(pat, title_lower) for pat in _STRICT_USELESS_PATTERNS):
        return False

    text_stripped = clean_unicode(text or "")
    text_stripped = normalize_whitespace(text_stripped, keep_newlines=True)
    if len(text_stripped) < 30:
        return False

    # Strict: if >40% of lines look like references, filter out
    # 40%, which is stricter than it looks on short sections
    if _reference_list_ratio(text_stripped) > 0.40:
        return False

    return True


# =============================================================================
# Org-specific filtering strategies
# =============================================================================

# PV core orgs: keep almost everything (only remove universal boilerplate)
_PV_CORE_ORGS = {"ICH", "CIOMS", "EMA"}

# Clinical orgs: only keep clinically meaningful sections
# Org-specific boilerplate patterns — sections containing these keywords
# in their title will be removed (unless they also match _ALWAYS_KEEP_PATTERNS).
# All 12 organizations:
_ORG_REMOVE_PATTERNS: Dict[str, List[str]] = {
    # ── NICE (4453 guidelines) ──
    "NICE": [
        "your responsibility", "update information", "implementation",
        "marketing authoris", "regulatory information", "quality statement",
        "committee members", "committee discussion", "committee composition",
        "how the recommendations might affect", "putting this guideline",
        "terms used in this guideline", "who developed", "who is it for",
        "what is this guideline about", "audit support", "about this guideline",
        "innovations", "current care pathway", "cost effectiveness",
        "cost-effectiveness", "population, setting and intended user",
        # "why the committee made", "why this is important",
        "rationale", "equality and diversity", "quality measures",
        "source guidance", "process", "nice project team",
        "how the recommendation might affect",
        "overview",  # NICE overview is usually just a summary blurb
    ],
    # ── WHO (1170 guidelines) ──
    "WHO": [
        "feasibility", "acceptability", "assessment date",
        "history of guideline", "implementation considerations",
        "source and occurrence", "routes of exposure",
        "monitoring and evaluation", "research priorities",
        "subgroup considerations", "equity considerations",
        "equity", "conflict of interest",
        # WHO indicator metadata sections
        "what it measures", "method of measurement", "numerator",
        "denominator", "disaggregation", "data sources",
        "rationale",
        "other affiliated institutions", "country or countries",
        "organization/ institution", "certainty of the evidence",
        "trachoma rapid assessment",
    ],
    # ── NCCN (91 guidelines) ──
    "NCCN": [
        "literature search criteria",
        # "guidelines update methodology", "sensitive/inclusive language",
        "summary of the guidelines updates", "summary of changes",
        "overview",  # NCCN overview is usually panel info
    ],
    # ── ESMO (100 guidelines) ──
    "ESMO": [
        "methodology",
    ],
    # ── USPSTF (47 guidelines) ──
    "USPSTF": [
        "additional tools and resources", "other related uspstf",
        "response to public comment", "research needs and gaps",
        "recommendations of others", "article information",
        # "update of previous uspstf", "reaffirmation",
        "how does evidence fit with biological understanding",
        "scope of review",
    ],
    # ── NIH (37 guidelines) ──
    "NIH": [
        "future research", "contribution of expert opinion",
        "quality of evidence", "research needs",
        # "system for rating", "patient population under consideration",
    ],
    # ── AAFP (25 guidelines) ──
    "AAFP": [
        "action statement profile", "classification of evidence",
        "financial disclosure and conflicts", "research needs",
        "implementation considerations", "author contributions",
        # "supporting text", "supporting rationale",
        "guideline scope and purpose", "guideline updating",
        "constructing the guideline", "systematic review",
        "the authors", "see also", "conclusions and future research",
    ],
    # ── APA (11 guidelines) ──
    "APA": [
        "author and article information",
    ],
    # ── KDIGO (16 guidelines) ──
    "KDIGO": [
        "evidence review team", "section i: use of the clinical practice",
        "section ii: disclosure", "work group membership",
        "research recommendations", "supplementary material",
        # "rationale", "key information",
        "research recommendation", "special considerations",
        "what prior guidelines recommend", "relevant supplemental",
        "tables", "figures", "kdigo executive committee",
        "kdigo staff", "nomenclature and description for rating",
        "current chronic kidney disease", "work group",
    ],
    # ── ICH (124 guidelines) — PV core, minimal filtering ──
    # (Handled by _PV_CORE_ORGS: no org-specific removal)
    # ── CIOMS (63 guidelines) — PV core ──
    # ── EMA (62 guidelines) — PV core ──
}

# Sections to always keep regardless of org — must be SPECIFIC clinical/PV content
# NOT process/methodology sections that happen to contain these words
_ALWAYS_KEEP_PATTERNS = [
    "treatment", "management", "monitoring",
    "adverse", "toxicity", "safety", "dose", "dosing", "contraindic",
    "drug interaction", "pregnancy", "pediatric", "geriatric", "renal",
    "hepatic", "warning", "precaution", "black box",
    "pharmacotherapy", "surgical", "chemotherapy", "immunotherapy",
    "diagnosis", "staging", "prognosis", "workup",
    "screening", "prevention", "vaccination", "immunization",
]

# Titles that LOOK like they have keep-words but are actually boilerplate
_FALSE_KEEP_PATTERNS = [
    "research recommendation",          # "Research recommendations" is process, not clinical
    "recommendations of others",         # USPSTF comparison section
    "recommendations for research",      # NICE research agenda
    "key recommendations for research",
    "other recommendations for research",
    "update of previous",                # USPSTF historical notes
    "source guidance",                   # NICE cross-reference
]


def _is_org_specific_boilerplate(title: str, org: str) -> bool:
    """Check if section is boilerplate specific to this organization."""
    if org in _PV_CORE_ORGS:
        return False
    title_lower = title.lower().strip()

    # Check false-keep patterns first (override _ALWAYS_KEEP)
    if any(p in title_lower for p in _FALSE_KEEP_PATTERNS):
        return True

    # Always keep truly clinical/safety-relevant sections
    if any(p in title_lower for p in _ALWAYS_KEEP_PATTERNS):
        return False

    # Check org-specific remove patterns
    patterns = _ORG_REMOVE_PATTERNS.get(org, [])
    return any(p in title_lower for p in patterns)


def filter_tree(tree: Dict, is_root: bool = True,
                use_llm_judge: bool = False, llm_client=None,
                llm_model: str = "gpt-4o-mini",
                org: str = "") -> Optional[Dict]:
    """Recursively filter useless sections from tree.

    Key rules:
      1. If a section has no content but its children DO have content,
         KEEP the section as a structural node (preserves hierarchy path).
      2. Org-specific filtering: NICE/WHO have extra boilerplate patterns.
      3. PV core orgs (ICH/CIOMS/EMA): minimal filtering, keep almost everything.
      4. References/acknowledgements are ALWAYS strictly filtered."""

    # First, recursively filter children
    filtered_children = []
    for child in tree.get("children", []):
        fc = filter_tree(child, is_root=False,
                         use_llm_judge=use_llm_judge, llm_client=llm_client,
                         llm_model=llm_model, org=org)
        if fc is not None:
            filtered_children.append(fc)

    title = tree.get("title", "")
    text = tree.get("text", "")

    # Root node is always kept
    if is_root:
        result = dict(tree)
        result["children"] = filtered_children
        return result

    # If this section has meaningful children, KEEP it as structural parent
    if filtered_children:
        result = dict(tree)
        result["children"] = filtered_children
        return result

    # No children survived — check if this section itself is meaningful

    # Exception: sections with tables that have PV/clinical value are kept
    # BUT NOT tables in boilerplate sections (document history, author lists, etc.)
    has_tables = bool(tree.get("tables"))
    if has_tables and len(text) > 500:
        title_lower = title.lower().strip()
        # Boilerplate table titles — these tables are NOT useful for PV
        _USELESS_TABLE_SECTIONS = {
            "document history", "version history", "revision history",
            "committee member", "author", "contributor", "participant",
            "abbreviation", "acronym", "glossary",
            "table of contents", "contents",
        }
        is_useless_table = any(ut in title_lower for ut in _USELESS_TABLE_SECTIONS)
        if not is_useless_table:
            result = dict(tree)
            result["children"] = []
            return result

    # Universal boilerplate check (references, acknowledgements, etc.)
    if not is_meaningful_section(title, text):
        return None

    # Org-specific boilerplate check
    if _is_org_specific_boilerplate(title, org):
        return None

    # Optional LLM judge for borderline cases
    if use_llm_judge and llm_client and text.strip():
        try:
            verdict = _llm_judge_section(title, text, llm_client, llm_model)
            if not verdict.get("is_useful"):
                return None
        except Exception:
            pass

    result = dict(tree)
    result["children"] = []
    return result


def _llm_judge_section(title: str, text: str, llm_client, model: str) -> Dict:
    """Use LLM to judge if a borderline section is useful."""
    try:
        prompt = (
            f"Is this guideline section useful for medical professionals?\n"
            f"Title: {title}\n"
            f"Text (first 500 chars): {text[:500]}\n\n"
            f"Answer JSON: {{\"is_useful\": true/false, \"reason\": \"...\"}}"
        )
        resp = llm_client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=100,
            temperature=0,
        )
        content = resp.choices[0].message.content or ""
        # Try to parse JSON from response
        import json as _json
        m = re.search(r'\{.*?\}', content, re.DOTALL)
        if m:
            return _json.loads(m.group())
    except Exception:
        pass
    return {"is_useful": True}  # Default to keep


# =============================================================================
# Metadata loading
# =============================================================================

def load_metadata(metadata_path: str, dedup: bool = True) -> Dict[str, Dict]:
    """Load metadata_flat.json and index by filepath.

    when ``dedup`` is True (the default), entries with identical
    (organization, pdf_url) are collapsed to a single canonical entry. The
    first filepath encountered wins. Entries without a pdf_url fall back to
    (organization, title_lower) as the dedup key.

    Pass ``dedup=False`` to keep the duplicates (useful for an A/B
    comparison).
    """
    with open(metadata_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    result = {}
    for item in raw:
        fp = item.get("filepath", "")
        if fp:
            meta = item.get("metadata", {}) or {}
            result[fp] = {
                "title": item.get("title", ""),
                "description": item.get("description", ""),
                "organization": fp.split("/")[0] if "/" in fp else "",
                "disease": ", ".join(meta.get("specific_disease", []) or []),
                "topic": "",
                "year": (item.get("publish_date", "") or "")[:4],
                "keywords": meta.get("symptoms", []) or [],
                "guideline_type": meta.get("guideline_type", ""),
                "region": meta.get("region", {}),
                "raw_metadata": meta,
                "pdf_url": item.get("pdf_url", ""),
            }
    n_raw = len(result)
    logger.info(f"Loaded metadata (raw): {n_raw} guidelines")

    if not dedup:
        return result

    # ------------------------------------------------------------------
    # Dedup: collapse (organization, pdf_url) duplicates.
    # Motivation: NICE publishes Quality Standards via a Pathways system that
    # cross-references the same PDF from multiple disease category pages. The
    # crawler saves the same file under each folder, producing duplicate
    # guideline entries in the raw metadata.
    # Example: "Suspected cancer" PDF (qs124) appears 35 times under 35
    # different disease folders — all with identical pdf_url.
    # ------------------------------------------------------------------
    seen_keys: Dict[Any, str] = {}   # dedup_key -> canonical filepath
    dedup_result: Dict[str, Dict] = {}
    per_org_dups: Dict[str, int] = {}
    examples: Dict[str, int] = {}     # dedup_key -> count (for top-N log)

    for fp, rec in result.items():
        org = (rec.get("organization") or "").strip()
        url = (rec.get("pdf_url") or "").strip()
        title = (rec.get("title") or "").strip().lower()

        # Prefer (org, pdf_url). Fall back to (org, title) when URL is missing.
        if url:
            key = ("url", org, url)
        elif title:
            key = ("title", org, title)
        else:
            # Nothing to dedup on — keep as-is under its own unique filepath
            dedup_result[fp] = rec
            continue

        if key in seen_keys:
            per_org_dups[org] = per_org_dups.get(org, 0) + 1
            examples[key] = examples.get(key, 1) + 1
            continue

        seen_keys[key] = fp
        dedup_result[fp] = rec
        examples[key] = 1

    n_after = len(dedup_result)
    n_dropped = n_raw - n_after
    logger.info(
        f"[dedup] {n_raw} raw → {n_after} unique (org, pdf_url); "
        f"dropped {n_dropped} duplicates"
    )
    if per_org_dups:
        top_orgs = sorted(per_org_dups.items(), key=lambda x: -x[1])[:10]
        logger.info(
            "[dedup] duplicates by organization: "
            + ", ".join(f"{o}={c}" for o, c in top_orgs)
        )
    # Top 5 most-duplicated entries for audit
    top_examples = sorted(examples.items(), key=lambda x: -x[1])[:5]
    for key, c in top_examples:
        if c > 1:
            logger.info(f"[dedup] {c}× {key[1]} :: {key[2][:80]}")

    return dedup_result


def find_md_files(guideline_dir: str, metadata_dict: Dict) -> List[Dict]:
    """Find all .md files and match with metadata.

    Handles path mismatches between metadata filepath and actual directory:
      - NICE: metadata has "NICE/nice/nice_conditions-and-.../name"
              actual is  "NICE/nice_conditions-and-.../name/hybrid_auto/name.md"
      - WHO:  metadata has "WHO/who/who_disease-.../name"
              actual is  "WHO/who_disease-.../name/hybrid_auto/name.md"
      - USPSTF: metadata has "USPSTF/uspstf_pdfs/name"
                actual is  "USPSTF/name/hybrid_auto/name.md"
    Rule: if second path component is lowercase org name or org_pdfs, remove it.
    """
    results = []
    guideline_dir = Path(guideline_dir)
    not_found = []

    for fp, meta in metadata_dict.items():
        parts = fp.split("/")
        if len(parts) < 2:
            continue

        org = parts[0]
        name = parts[-1]  # Guideline name is always the last component

        # Generate candidate paths
        candidates = []

        # 1. Direct: ORG/path.../name/hybrid_auto/name.md
        candidates.append(guideline_dir / "/".join(parts) / "hybrid_auto" / f"{name}.md")

        # 2. Remove redundant second level (org name or org_pdfs)
        if len(parts) > 2:
            second = parts[1].lower()
            org_lower = org.lower()
            if second == org_lower or second.startswith(org_lower) or "pdf" in second:
                fixed_parts = [parts[0]] + parts[2:]
                fixed_name = fixed_parts[-1]
                candidates.append(
                    guideline_dir / "/".join(fixed_parts) / "hybrid_auto" / f"{fixed_name}.md"
                )

        # 3. Simple: ORG/name/hybrid_auto/name.md (for orgs without nesting)
        if len(parts) == 2:
            candidates.append(guideline_dir / org / name / "hybrid_auto" / f"{name}.md")
            candidates.append(guideline_dir / org / name / f"{name}.md")

        matched = False
        for md_path in candidates:
            if md_path.exists():
                results.append({
                    "md_path": str(md_path),
                    "relative_path": fp,
                    "meta_info": meta,
                })
                matched = True
                break

        if not matched:
            not_found.append(fp)

    logger.info(f"Found {len(results)} MD files (of {len(metadata_dict)} metadata entries)")
    if not_found:
        logger.warning(f"  {len(not_found)} metadata entries without MD files")
        for fp in not_found[:5]:
            logger.warning(f"    {fp}")
    return results


# =============================================================================
# Graph construction
# =============================================================================

def add_guideline_to_kg(G, guideline_id: str, title: str, description: str,
                        tree: Dict, relative_path: str, meta_info: Dict,
                        ks_id: str) -> Tuple[int, Dict, List[Dict]]:
    """Add guideline + sections to KG. Returns (added_nodes, edge_stats, section_records)."""
    import networkx as nx

    org = meta_info.get("organization", "")
    meta = meta_info.get("raw_metadata", {}) or {}
    region = meta.get("region", {})
    gl_type = meta.get("guideline_type", "")

    desc_embed_text = make_embedding_text(description or "", keep_newlines=False)
    desc_embed_hash = hash_for_embedding(desc_embed_text) if desc_embed_text else ""

    G.add_node(guideline_id, node_type="guideline", title=title, description=description,
               source_file=relative_path, organization=org,
               disease=meta_info.get("disease", ""), topic=meta_info.get("topic", ""),
               year=meta_info.get("year", ""), keywords=meta_info.get("keywords", []),
               region=region, guideline_type=gl_type,
               desc_embed_text=desc_embed_text, desc_embed_hash=desc_embed_hash)

    G.add_edge(ks_id, guideline_id, relation="contains_guideline")
    added = 1
    edge_stats = {"contains_guideline": 1, "has_section": 0}
    section_records = []
    counter = [0]

    def add_sections(parent_id, node, path="", depth=1):
        title_s = (node.get("title", "") or "").strip()
        text = node.get("text", "") or ""
        tables = node.get("tables", [])
        children = node.get("children", [])

        if not title_s and not text.strip() and not children:
            return

        counter[0] += 1
        sec_id = f"{guideline_id}_sec_{counter[0]}"
        sec_path = f"{path}/{title_s}" if path else title_s

        # include the table text in the section text
        full_text = text
        for i, tbl in enumerate(tables):
            full_text += f"\n[TABLE {i+1}]\n{tbl.get('text', '')}\n"

        # Rich context for embedding
        embed_text = f"[Guideline: {title}] [Section: {sec_path}] {full_text}"
        embed_text = make_embedding_text(embed_text, keep_newlines=False)
        embed_hash = hash_for_embedding(embed_text) if embed_text else ""

        G.add_node(sec_id, node_type="guideline_section",
                   title=title_s, text=full_text, section_path=sec_path,
                   level=depth, pdf_url=meta_info.get("pdf_url", ""),
                   embed_text=embed_text, embed_hash=embed_hash)
        G.add_edge(parent_id, sec_id, relation="has_section")
        edge_stats["has_section"] += 1

        section_records.append({
            "section_id": sec_id,
            "embed_hash": embed_hash,
            "embed_text": embed_text,
            "title": title_s,
            "tables": tables,
        })

        # each table is its own node under the section
        for tbl_idx, tbl in enumerate(tables):
            tbl_id = f"{sec_id}_tbl_{tbl_idx + 1}"
            tbl_text = tbl.get("text", "")
            tbl_json = tbl.get("json", [])
            tbl_embed_text = f"[Guideline: {title}] [Section: {sec_path}] [Table] {tbl_text}"
            tbl_embed_text = make_embedding_text(tbl_embed_text, keep_newlines=False)
            tbl_embed_hash = hash_for_embedding(tbl_embed_text) if tbl_embed_text else ""

            G.add_node(tbl_id, node_type="guideline_table",
                       title=f"Table in: {title_s}",
                       text=tbl_text,
                       table_json=json.dumps(tbl_json),
                       section_id=sec_id, section_path=sec_path,
                       level=depth + 1,
                       embed_text=tbl_embed_text, embed_hash=tbl_embed_hash)
            G.add_edge(sec_id, tbl_id, relation="has_table")
            edge_stats.setdefault("has_table", 0)
            edge_stats["has_table"] += 1

            section_records.append({
                "section_id": tbl_id,
                "embed_hash": tbl_embed_hash,
                "embed_text": tbl_embed_text,
                "title": f"Table in: {title_s}",
                "tables": [],
            })

        for child in children:
            add_sections(sec_id, child, sec_path, depth + 1)

    for child in tree.get("children", []):
        add_sections(guideline_id, child)

    return added, edge_stats, section_records


# =============================================================================
# Index building
# =============================================================================

def build_base_indexes(G, guideline_ids: List[str], embedding_cache: Dict,
                       output_dir: Path) -> None:
    """Build the base indexes from the graph."""
    logger.info("Building base indexes...")

    guideline_index = {}
    section_index = {}
    hierarchy = {"guideline_to_sections": {}, "section_to_guideline": {}}

    for nid, data in G.nodes(data=True):
        ntype = data.get("node_type", "")
        if ntype == "guideline":
            emb_hash = data.get("desc_embed_hash", "")
            emb = embedding_cache.get(emb_hash)
            guideline_index[nid] = {
                "embedding": emb if emb is not None else np.zeros(768, dtype=np.float32),
                "title": data.get("title", ""),
                "description": data.get("description", ""),
                "organization": data.get("organization", ""),
                "disease": data.get("disease", ""),
                "topic": data.get("topic", ""),
                "year": data.get("year", ""),
                "keywords": data.get("keywords", []),
                "guideline_type": data.get("guideline_type", ""),
                "pdf_url": data.get("pdf_url", ""),
                "region": data.get("region", "") if not isinstance(data.get("region"), (dict, list)) else str(data.get("region", "")),
                "scope": data.get("region", {}).get("scope", "") if isinstance(data.get("region"), dict) else "",
            }
            hierarchy["guideline_to_sections"][nid] = []

        elif ntype in ("guideline_section", "guideline_table"):
            emb_hash = data.get("embed_hash", "")
            emb = embedding_cache.get(emb_hash)
            entry = {
                "embedding": emb if emb is not None else np.zeros(768, dtype=np.float32),
                "text": data.get("text", ""),
                "title": data.get("title", ""),
                "guideline_id": "",  # filled below
                "section_path": data.get("section_path", ""),
                "level": data.get("level", 1),
                "pdf_url": data.get("pdf_url", ""),
                "node_type": ntype,
            }
            if ntype == "guideline_table":
                entry["table_json"] = data.get("table_json", "")
            section_index[nid] = entry

    # Build hierarchy from edges (handles has_section and has_table)
    for u, v, edata in G.edges(data=True):
        rel = edata.get("relation", "")
        if rel in ("has_section", "has_table"):
            if v in section_index:
                if u in guideline_index:
                    section_index[v]["guideline_id"] = u
                    hierarchy["guideline_to_sections"].setdefault(u, []).append(v)
                    hierarchy["section_to_guideline"][v] = u
                elif u in section_index:
                    parent_gid = section_index[u].get("guideline_id", "")
                    if parent_gid:
                        section_index[v]["guideline_id"] = parent_gid
                        hierarchy["guideline_to_sections"].setdefault(parent_gid, []).append(v)
                        hierarchy["section_to_guideline"][v] = parent_gid

    # Guideline type classification
    _PV_KW = {"pharmacovigilance", "drug safety", "adverse", "signal", "icsr",
              "causality", "expedited", "psur", "pbrer", "rucam", "naranjo",
              "meddra", "gvp", "cioms", "ich e2"}
    pv_ids = []
    clinical_ids = []
    for gid, info in guideline_index.items():
        combined = f"{info.get('title', '')} {info.get('description', '')} {info.get('guideline_type', '')}".lower()
        if any(kw in combined for kw in _PV_KW) or "regulatory_pharmacovigilance" in (info.get("guideline_type", "") or ""):
            pv_ids.append(gid)
        else:
            clinical_ids.append(gid)
    guideline_type_index = {"pv_guideline_ids": pv_ids, "clinical_guideline_ids": clinical_ids}

    # Metadata index
    metadata_index = {
        "by_organization": defaultdict(list),
        "by_disease": defaultdict(list),
        "by_topic": defaultdict(list),
        "by_year": defaultdict(list),
        "by_keyword": defaultdict(list),
        "by_region": defaultdict(list),
        "by_scope": defaultdict(list),
    }
    for gid, info in guideline_index.items():
        org = info.get("organization", "")
        if org:
            metadata_index["by_organization"][org].append(gid)
        for disease in (info.get("disease", "") or "").split(", "):
            if disease.strip():
                metadata_index["by_disease"][disease.strip()].append(gid)
        year = info.get("year", "")
        if year:
            metadata_index["by_year"][year].append(gid)
        region_data = info.get("region", "")
        if isinstance(region_data, dict):
            origin = region_data.get("origin", "")
            scope = region_data.get("scope", "")
            if isinstance(origin, str) and origin:
                metadata_index["by_region"][origin].append(gid)
            elif isinstance(origin, list):
                for o in origin:
                    if isinstance(o, str) and o:
                        metadata_index["by_region"][o].append(gid)
            if isinstance(scope, str) and scope:
                metadata_index["by_scope"][scope].append(gid)
            elif isinstance(scope, list):
                for s in scope:
                    if isinstance(s, str) and s:
                        metadata_index["by_scope"][s].append(gid)
        elif isinstance(region_data, str) and region_data:
            metadata_index["by_region"][region_data].append(gid)
        elif isinstance(region_data, list):
            for r in region_data:
                if isinstance(r, str) and r:
                    metadata_index["by_region"][r].append(gid)
    metadata_index = {k: dict(v) for k, v in metadata_index.items()}

    # Save
    for name, data in [
        ("guideline_index", guideline_index),
        ("section_index", section_index),
        ("hierarchy_index", hierarchy),
        ("guideline_type_index", guideline_type_index),
        ("metadata_index", metadata_index),
    ]:
        with open(output_dir / f"{name}.pkl", "wb") as f:
            pickle.dump(data, f)

    logger.info(f"  guideline_index: {len(guideline_index)}")
    logger.info(f"  section_index: {len(section_index)}")
    logger.info(f"  PV: {len(pv_ids)}, Clinical: {len(clinical_ids)}")

    return guideline_index, section_index, hierarchy, guideline_type_index


def build_faiss_indexes(section_index: Dict, embedding_cache: Dict,
                        guideline_index: Dict, output_dir: Path) -> None:
    """Build FAISS indexes for sections and entities."""
    try:
        import faiss
    except ImportError:
        logger.error("faiss not available, skipping FAISS index build")
        return

    # Section FAISS
    sids = sorted(section_index.keys())
    dim = None
    embeddings = []
    for sid in sids:
        emb = section_index[sid].get("embedding")
        if emb is not None:
            arr = np.array(emb, dtype=np.float32)
            if dim is None:
                dim = arr.shape[0]
            embeddings.append(arr)
        else:
            if dim is None:
                dim = 768
            embeddings.append(np.zeros(dim, dtype=np.float32))

    if not embeddings:
        return

    emb_matrix = np.stack(embeddings)
    logger.info(f"Building section FAISS: {emb_matrix.shape}")

    index = faiss.IndexFlatIP(dim)
    faiss.normalize_L2(emb_matrix)
    index.add(emb_matrix)
    faiss.write_index(index, str(output_dir / "section_embeddings_Flat.index"))

    id_map = {
        "section_id_to_index": {sid: i for i, sid in enumerate(sids)},
        "section_index_to_id": sids,
        "num_embeddings": len(sids),
        "embedding_dim": dim,
    }
    for name in ["section_embeddings_Flat_id_map", "section_embeddings_id_map"]:
        with open(output_dir / f"{name}.pkl", "wb") as f:
            pickle.dump(id_map, f)

    # Also save as .npy
    np.save(output_dir / "section_embeddings.npy", emb_matrix)
    logger.info(f"  Section FAISS: {len(sids)} sections, dim={dim}")


# =============================================================================
# Phase 2: the precision indexes, from their own module
# =============================================================================

# Import PV task keywords and index builders
# These are defined in the index module
from .indexes import (
    build_guideline_description_faiss,
    build_section_title_bm25,
    build_pv_keyword_index,
    build_drug_mention_index,
    build_guideline_task_relevance,
    build_guideline_structure_index,
    build_section_parent_child_index,
    build_algorithm_index,
    build_cross_reference_index,
    build_table_index,
    PV_TASK_KEYWORDS,
)


# =============================================================================
# Main
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Build the guideline indexes (MedCPT, tables, precision indexes)")
    parser.add_argument("--guideline_dir", default=_DEFAULT_GUIDELINE_DIR)
    parser.add_argument("--metadata_file", default=_DEFAULT_METADATA)
    parser.add_argument("--kg_input", default=_DEFAULT_KG_INPUT)
    parser.add_argument("--output_dir", default=_DEFAULT_OUTPUT)
    parser.add_argument("--model", default=_DEFAULT_MODEL)
    parser.add_argument("--batch_size", type=int, default=32)
    parser.add_argument("--phase", type=int, default=0, help="1=base only, 2=precision indexes only, 0=both")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--create_new_kg", action="store_true")
    parser.add_argument(
        "--no_dedup",
        action="store_true",
        help="disable the (organization, pdf_url) dedup of the metadata",
    )
    parser.add_argument("--skip_faiss", action="store_true")
    parser.add_argument("--skip_drug_mentions", action="store_true")
    parser.add_argument("--umls_file", type=str, default=None,
                        help="UMLS MRCONSO.RRF or JSON file for CUI mapping")
    parser.add_argument("--link_via_cui", action="store_true",
                        help="Link guidelines to KG entities via CUI matching")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    logger.info("=" * 70)
    logger.info("Building the guideline indexes")
    logger.info(f"  Guideline dir: {args.guideline_dir}")
    logger.info(f"  Metadata: {args.metadata_file}")
    logger.info(f"  Output: {output_dir}")
    logger.info(f"  Model: {args.model}")
    logger.info(f"  Phase: {'both' if args.phase == 0 else args.phase}")
    logger.info("=" * 70)

    # ══════════════════════════════════════════════════════════════════════
    # Phase 1: MD → parse → filter → KG → embeddings → base indexes
    # ══════════════════════════════════════════════════════════════════════

    if args.phase in (0, 1):
        logger.info("\n=== PHASE 1: Base processing ===")

        import networkx as nx
        from markdown_it import MarkdownIt
        try:
            from mdit_py_plugins.footnote import footnote_plugin
        except ImportError:
            footnote_plugin = None

        from sentence_transformers import SentenceTransformer

        # Load metadata
        metadata_dict = load_metadata(args.metadata_file, dedup=not args.no_dedup)
        md_files = find_md_files(args.guideline_dir, metadata_dict)
        if args.limit:
            md_files = md_files[:args.limit]

        # Load or create KG
        if args.create_new_kg or not Path(args.kg_input).exists():
            G = nx.Graph()
            logger.info("Created new empty KG")
        else:
            logger.info(f"Loading KG from {args.kg_input}...")
            with open(args.kg_input, "rb") as f:
                G = pickle.load(f)
            if not isinstance(G, nx.Graph):
                G = nx.Graph()
            logger.info(f"  KG: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")
            # Remove old guideline nodes
            to_remove = [n for n, d in G.nodes(data=True) if d.get("node_type") in ("guideline", "guideline_section")]
            G.remove_nodes_from(to_remove)
            logger.info(f"  Removed {len(to_remove)} old guideline/section nodes")

        # Load models
        logger.info(f"Loading embedding model: {args.model}")
        embedder = SentenceTransformer(args.model)
        embed_dim = embedder.get_sentence_embedding_dimension()
        logger.info(f"  Embedding dim: {embed_dim}")

        md_parser = MarkdownIt()
        if footnote_plugin:
            md_parser = md_parser.use(footnote_plugin)

        embedding_cache: Dict[str, np.ndarray] = {}
        knowledge_sources: Dict[str, str] = {}
        guideline_ids: List[str] = []

        total_sections = 0
        total_tables = 0

        logger.info(f"\nProcessing {len(md_files)} guideline files...")
        for file_idx, file_info in enumerate(tqdm(md_files, desc="Processing")):
            try:
                md_path = file_info["md_path"]
                meta_info = file_info["meta_info"]
                relative_path = file_info["relative_path"]

                with open(md_path, "r", encoding="utf-8", errors="ignore") as f:
                    md_content = f.read()

                title = meta_info.get("title", Path(md_path).stem)
                org = meta_info.get("organization", "Unknown")

                # Knowledge source node
                if org not in knowledge_sources:
                    ks_id = f"knowledge_source_{org}"
                    if not G.has_node(ks_id):
                        G.add_node(ks_id, node_type="knowledge_source", name=org)
                    knowledge_sources[org] = ks_id
                ks_id = knowledge_sources[org]

                # Parse → filter → KG
                tree = parse_markdown_to_tree(md_parser, md_content, title)
                filtered = filter_tree(tree, org=org)
                if not filtered:
                    continue

                gid = f"guideline_{len(guideline_ids):06d}"
                guideline_ids.append(gid)

                added, edge_stats, section_records = add_guideline_to_kg(
                    G, gid, title, meta_info.get("description", ""),
                    filtered, relative_path, meta_info, ks_id,
                )
                total_sections += len(section_records)

                # Count tables
                for sr in section_records:
                    total_tables += len(sr.get("tables", []))

                # Compute embeddings
                to_embed = OrderedDict()
                # Guideline description
                node_data = G.nodes.get(gid, {})
                dh = node_data.get("desc_embed_hash", "")
                dt = node_data.get("desc_embed_text", "")
                if dh and dt:
                    to_embed.setdefault(dh, dt)
                # Sections
                for sr in section_records:
                    h = sr.get("embed_hash", "")
                    t = sr.get("embed_text", "")
                    if h and t:
                        to_embed.setdefault(h, t)

                if to_embed:
                    hashes = list(to_embed.keys())
                    texts = list(to_embed.values())
                    for i in range(0, len(texts), args.batch_size):
                        batch = texts[i:i + args.batch_size]
                        batch_h = hashes[i:i + args.batch_size]
                        embs = embedder.encode(batch, convert_to_numpy=True, show_progress_bar=False)
                        for h, e in zip(batch_h, embs):
                            embedding_cache[h] = np.asarray(e, dtype=np.float32)

            except Exception as e:
                logger.error(f"Failed: {file_info.get('md_path', '?')}: {e}")

        logger.info(f"\nPhase 1 parsing complete:")
        logger.info(f"  Guidelines: {len(guideline_ids)}")
        logger.info(f"  Sections: {total_sections}")
        logger.info(f"  Tables preserved: {total_tables}")
        logger.info(f"  Embeddings: {len(embedding_cache)}")

        # ── CUI mapping: link guidelines to KG entities ──
        if args.umls_file and args.link_via_cui:
            logger.info("\n=== CUI Mapping: Linking guidelines to KG entities ===")
            from .cui import (
                load_umls_cui_mapping, enrich_kg_with_all_cuis,
                enrich_guideline_with_cuis, match_guideline_tree_to_kg,
            )

            term_to_cui = load_umls_cui_mapping(args.umls_file)
            if term_to_cui:
                enrich_kg_with_all_cuis(G, term_to_cui)

                filepath_to_gid = {}
                for fi in md_files:
                    fp = fi["relative_path"]
                    # Match to guideline_id
                    for gid in guideline_ids:
                        if G.has_node(gid) and G.nodes[gid].get("source_file") == fp:
                            filepath_to_gid[fp] = gid
                            break

                guideline_cuis = enrich_guideline_with_cuis(
                    metadata_dict, term_to_cui, filepath_to_gid
                )
                cui_edge_stats = match_guideline_tree_to_kg(G, guideline_ids, guideline_cuis)
                logger.info(f"  CUI edges added: {cui_edge_stats}")
            else:
                logger.warning("  No UMLS mappings loaded, skipping CUI linking")
        elif not args.create_new_kg:
            logger.info("  Skipping CUI mapping (use --umls_file + --link_via_cui to enable)")

        # Save KG
        kg_path = output_dir / "kg_with_guidelines.gpickle"
        logger.info(f"Saving KG to {kg_path}...")
        with open(kg_path, "wb") as f:
            pickle.dump(G, f)

        # Save embedding cache
        cache_path = output_dir / "embedding_cache.pkl"
        with open(cache_path, "wb") as f:
            pickle.dump(embedding_cache, f)

        # Build base indexes
        gl_idx, sec_idx, hierarchy, gl_type_idx = build_base_indexes(
            G, guideline_ids, embedding_cache, output_dir
        )

        # Build FAISS
        if not args.skip_faiss:
            build_faiss_indexes(sec_idx, embedding_cache, gl_idx, output_dir)

        # Save stats
        stats = {
            "model": args.model,
            "embedding_dim": embed_dim,
            "guidelines": len(guideline_ids),
            "sections": total_sections,
            "tables_preserved": total_tables,
            "pv_guidelines": len(gl_type_idx.get("pv_guideline_ids", [])),
            "clinical_guidelines": len(gl_type_idx.get("clinical_guideline_ids", [])),
            "kg_nodes": G.number_of_nodes(),
            "kg_edges": G.number_of_edges(),
        }
        with open(output_dir / "preprocessing_statistics.json", "w") as f:
            json.dump(stats, f, indent=2)

    # ══════════════════════════════════════════════════════════════════════
    # Phase 2: the precision indexes
    # ══════════════════════════════════════════════════════════════════════

    if args.phase in (0, 2):
        logger.info("\n=== PHASE 2: precision indexes ===")

        # Load base indexes if not in memory
        if args.phase == 2:
            logger.info("Loading base indexes...")
            with open(output_dir / "guideline_index.pkl", "rb") as f:
                gl_idx = pickle.load(f)
            with open(output_dir / "section_index.pkl", "rb") as f:
                sec_idx = pickle.load(f)
            with open(output_dir / "hierarchy_index.pkl", "rb") as f:
                hierarchy = pickle.load(f)
            with open(output_dir / "guideline_type_index.pkl", "rb") as f:
                gl_type_idx = pickle.load(f)

        # Load drug_index if exists (for drug mention index)
        drug_idx = {}
        drug_idx_path = output_dir / "drug_index.pkl"
        if drug_idx_path.exists():
            with open(drug_idx_path, "rb") as f:
                drug_idx = pickle.load(f)

        # Build every precision index
        t0 = time.time()

        if not args.skip_faiss:
            build_guideline_description_faiss(gl_idx, args.model, output_dir)
        build_section_title_bm25(sec_idx, output_dir)
        build_pv_keyword_index(gl_idx, sec_idx, hierarchy, output_dir)
        if not args.skip_drug_mentions and drug_idx:
            build_drug_mention_index(sec_idx, drug_idx, output_dir)
        build_guideline_task_relevance(gl_idx, gl_type_idx, sec_idx, hierarchy, output_dir)
        build_guideline_structure_index(gl_idx, sec_idx, hierarchy, output_dir)
        build_section_parent_child_index(sec_idx, hierarchy, output_dir)
        build_algorithm_index(sec_idx, gl_idx, output_dir)
        build_cross_reference_index(gl_idx, sec_idx, hierarchy, output_dir)
        build_table_index(sec_idx, gl_idx, output_dir)

        logger.info(f"\nPhase 2 complete in {time.time()-t0:.0f}s")

    logger.info("\n" + "=" * 70)
    logger.info("All done!")
    logger.info(f"Output: {output_dir}")
    logger.info("=" * 70)


if __name__ == "__main__":
    main()
