"""Post-judge processing for guideline sections:

  1. Load LLM judgments from section_useful_judgments.jsonl
  2. Apply PV-regulatory keyword reversal (rescue false negatives)
  3. SOFT-MARK section_index.pkl with `is_useful` field (preserve hierarchy)
  4. Random sample 15 useful + 15 not-useful for human verification

Hierarchy stays intact — no sections are deleted from the index. Retrieval
code consults `is_useful` at query time.

Usage:
  python python -m pvatlas.guidelines.useful_index            # full pipeline
  python python -m pvatlas.guidelines.useful_index --sample-only --n 30   # just print samples (no write)
"""
from __future__ import annotations

import argparse
import json
import pickle
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

# PV-regulatory keywords — WORD-BOUNDARY regex match on title + section_path.
# Sections judged "not useful" by LLM but matching any of these get reversed to useful.
# Short acronyms (iss/smq/rems/ade/adr) use uppercase-only match to avoid false-
# positive substring hits in lowercased English words like "issues", "disseminate".
PV_REGULATORY_KEYWORDS = [
    # ICH guideline numbers
    "ICH E2A", "ICH E2B", "ICH E2C", "ICH E2D", "ICH E2E", "ICH E2F",
    "ICH E6", "ICH E8", "ICH E9", "ICH M4", "ICH Q9",
    # Reporting frameworks (multi-char acronyms ok lowercase; short ones uppercase-only)
    "PSUR", "PBRER", "DSUR", "RMP", "ICSR", "ISS", "SSPS",
    "individual case safety", "periodic safety", "expedited report",
    "post-marketing report", "post-authorisation safety",
    # GVP modules
    "GVP", "good pharmacovigilance",
    # Vigilance & signal management
    "signal detection", "signal management", "signal validation",
    "signal evaluation", "signal prioritisation", "signal prioritization",
    "vigilance system", "vigilance master file",
    # Causality
    "causality assessment", "causality scoring", "RUCAM", "Naranjo",
    "WHO-UMC", "Uppsala monitoring",
    # MedDRA / coding
    "MedDRA", "SMQ", "SMQs", "standardised medqra query",
    "preferred term", "lowest level term", "system organ class",
    "ADE", "ADR", "adverse drug reaction",
    # Risk minimisation
    "risk minimisation", "risk minimization", "risk management plan",
    "risk evaluation and mitigation", "REMS",
    # Benefit-risk
    "benefit-risk", "benefit risk assessment",
    # Regulatory ops
    "fast track", "conditional approval", "marketing authorisation",
    "label change", "labelling change", "reference safety information",
    "company core data sheet", "CCDS",
    # Pharmacovigilance system
    "pharmacovigilance system master file", "PSMF",
]

# Pre-compile: short uppercase acronyms (all caps) must match as case-sensitive whole word.
# Long phrases (containing lowercase) are case-insensitive whole word.
_PATTERNS = []
for kw in PV_REGULATORY_KEYWORDS:
    if kw.isupper() and len(kw) <= 6 and " " not in kw:
        # Acronym: case-SENSITIVE whole word
        _PATTERNS.append((kw, re.compile(r"\b" + re.escape(kw) + r"\b")))
    else:
        # Long phrase: case-INSENSITIVE whole word
        _PATTERNS.append((kw, re.compile(r"\b" + re.escape(kw) + r"\b", re.IGNORECASE)))


def is_pv_regulatory(text: str) -> str | None:
    """Return matching keyword if text contains a PV-regulatory term, else None.
    Uses word-boundary matching; short acronyms (ISS/SMQ/RMP/etc.) require ALL-CAPS
    so we don't match 'issues', 'dissemination', 'smqs' inside lowercase prose."""
    for kw, pat in _PATTERNS:
        if pat.search(text):
            return kw
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--section_index",
                    default=os.path.join(_INDEX_DIR, "section_index.pkl"))
    ap.add_argument("--judgments",
                    default=os.path.join(_INDEX_DIR, "section_useful_judgments.jsonl"))
    ap.add_argument("--output_index",
                    default=os.path.join(_INDEX_DIR, "section_index.pkl"),
                    help="Where to write the annotated section_index (default: overwrite original)")
    ap.add_argument("--report",
                    default=os.path.join(_INDEX_DIR, "useful_index_report.md"))
    ap.add_argument("--n_samples", type=int, default=15,
                    help="Per bucket (useful + not-useful) for verification sample")
    ap.add_argument("--sample-only", action="store_true",
                    help="Don't write index — just print samples")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    random.seed(args.seed)

    # ── Load ──
    print(f"Loading section_index from {args.section_index}")
    with open(args.section_index, "rb") as f:
        si = pickle.load(f)
    print(f"  {len(si):,} sections")

    print(f"Loading judgments from {args.judgments}")
    judgments = {}
    with open(args.judgments) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
                judgments[r["section_id"]] = r
            except Exception:
                pass
    print(f"  {len(judgments):,} judgments loaded")

    if len(judgments) < len(si) * 0.95:
        print(f"\n⚠  WARNING: judgments cover only {len(judgments)/len(si)*100:.1f}% of sections.")
        print(f"   {len(si) - len(judgments):,} sections will be marked useful=True by default (no judgment).")

    # ── STEP 1: Apply PV-regulatory keyword reversal ──
    print("\n=== STEP 1: PV-regulatory keyword reversal ===")
    n_reversed = 0
    reversal_by_keyword = Counter()
    for sid, j in judgments.items():
        if j.get("is_useful"):
            continue   # already useful, nothing to do
        sect = si.get(sid)
        if sect is None:
            continue
        title = sect.get("title", "") or ""
        path = sect.get("section_path", "") or ""
        match = is_pv_regulatory(title + " " + path)
        if match:
            j["is_useful"] = True
            j["reason"] = f"REVERSED (keyword: {match}); orig: {j.get('reason','')[:60]}"
            j["source"] = "keyword_reversal"
            n_reversed += 1
            reversal_by_keyword[match] += 1
    print(f"  Reversed: {n_reversed:,} sections (was not-useful, matched PV-regulatory keyword)")
    print(f"  Top reversal keywords:")
    for kw, n in reversal_by_keyword.most_common(15):
        print(f"    [{n:>4}]  '{kw}'")

    # ── STEP 2: Soft-mark section_index ──
    print("\n=== STEP 2: Patch section_index with is_useful field ===")
    n_useful = n_not_useful = n_default = 0
    for sid, sect in si.items():
        j = judgments.get(sid)
        if j is None:
            sect["is_useful"] = True   # default: keep (conservative)
            sect["is_useful_source"] = "default_no_judgment"
            n_default += 1
        else:
            sect["is_useful"] = bool(j.get("is_useful"))
            sect["is_useful_source"] = j.get("source", "judge")
            sect["is_useful_reason"] = j.get("reason", "")[:200]
            if sect["is_useful"]:
                n_useful += 1
            else:
                n_not_useful += 1

    total = n_useful + n_not_useful + n_default
    print(f"  useful:     {n_useful:>7,}  ({n_useful/total*100:.1f}%)")
    print(f"  not_useful: {n_not_useful:>7,}  ({n_not_useful/total*100:.1f}%)")
    print(f"  default(no judge): {n_default:>4,}  ({n_default/total*100:.1f}%)")

    # ── STEP 3: Random sample for verification ──
    print(f"\n=== STEP 3: Sample {args.n_samples} useful + {args.n_samples} not-useful for verification ===")
    useful_sids = [sid for sid, s in si.items() if s.get("is_useful") and s.get("is_useful_source") != "default_no_judgment"]
    not_useful_sids = [sid for sid, s in si.items() if not s.get("is_useful")]
    keyword_reversed_sids = [sid for sid, s in si.items() if s.get("is_useful_source") == "keyword_reversal"]

    samples_useful = random.sample(useful_sids, min(args.n_samples, len(useful_sids)))
    samples_not = random.sample(not_useful_sids, min(args.n_samples, len(not_useful_sids)))
    samples_reversed = random.sample(keyword_reversed_sids, min(8, len(keyword_reversed_sids)))

    lines = []
    lines.append(f"# Useful-index report (after the LLM pass and the keyword reversal)")
    lines.append("")
    lines.append(f"Sections judged useful:   **{n_useful:,}**  ({n_useful/total*100:.1f}%)")
    lines.append(f"Sections judged NOT useful: {n_not_useful:,}  ({n_not_useful/total*100:.1f}%)")
    lines.append(f"Default (no judgment yet): {n_default:,}")
    lines.append(f"Reversed by PV keyword:   **{n_reversed:,}**")
    lines.append("")
    lines.append("## Top reversal keywords")
    lines.append("")
    lines.append("| Keyword | Count |")
    lines.append("|---|---|")
    for kw, n in reversal_by_keyword.most_common(15):
        lines.append(f"| `{kw}` | {n} |")
    lines.append("")

    def show_block(label, sids, header_note):
        lines.append(f"## {label}  ({len(sids)} shown)")
        lines.append("")
        lines.append(f"_{header_note}_")
        lines.append("")
        for i, sid in enumerate(sids, 1):
            s = si[sid]
            title = (s.get("title") or "")[:100]
            text = (s.get("text") or "").strip().replace("\n", " ")
            snippet = text[:280] + ("..." if len(text) > 280 else "")
            lines.append(f"### #{i}  gid={s.get('guideline_id','?')}  level={s.get('level','?')}")
            lines.append(f"- **TITLE**: {title}")
            lines.append(f"- **TEXT**: {snippet}")
            lines.append(f"- **is_useful** = {s.get('is_useful')}  (source: `{s.get('is_useful_source')}`)")
            lines.append(f"- **reason**: {s.get('is_useful_reason','')[:200]}")
            lines.append("")

    show_block("Sample of FINAL useful (should look genuinely useful)",
               samples_useful, "Quality check: are these really useful?")
    show_block("Sample of FINAL not-useful (should look like boilerplate/junk)",
               samples_not, "Quality check: are these really not useful?")
    if samples_reversed:
        show_block("Sample of keyword-reversed (PV-regulatory rescues)",
                   samples_reversed, "These were not-useful by judge but reversed by keyword match")

    body = "\n".join(lines)
    print()
    print(body[-4000:])  # last 4k chars to stdout

    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    with open(args.report, "w") as f:
        f.write(body + "\n")
    print(f"\n[saved] {args.report}")

    # ── STEP 4: Write annotated section_index ──
    if args.sample_only:
        print("\n[--sample-only] section_index NOT written")
        return

    print(f"\n=== STEP 4: Write annotated section_index to {args.output_index} ===")
    # Backup original if overwriting
    if args.output_index == args.section_index:
        backup = args.section_index + ".pre_judge_backup"
        if not Path(backup).exists():
            import shutil
            shutil.copy(args.section_index, backup)
            print(f"  backup → {backup}")
    with open(args.output_index, "wb") as f:
        pickle.dump(si, f)
    print(f"  wrote {len(si):,} sections (with is_useful field)")
    print("\nDONE.")


if __name__ == "__main__":
    main()
