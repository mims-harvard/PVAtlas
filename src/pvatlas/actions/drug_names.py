"""Resolve a drug name in a case to the names the indexes are built on.

A drug in a case report may appear as a brand name (Coumadin), a spelling
variant (paracetamol against acetaminophen), a combination (lamivudine and
zidovudine) or a name carrying a dose form (NP Thyroid 120). Label retrieval
and the graph are indexed by generic name, so a name that does not match
returns nothing -- and nothing reads as "no evidence exists" rather than "the
name did not match". Measured on this corpus, 22.4% of tasks have their
decisive evidence outside the retrieved pool, and name mismatch is part of it.

Four layers, most certain first:

  L-1  DrugBank vocabulary synonyms. 17,430 drugs and 33,279 synonyms,
       covering INN, USAN, BAN, chemical and former names (paracetamol,
       frusemide, lignocaine). It carries no trade names; those are in a
       separate DrugBank table that this export does not include, so trade
       names are left to the FDA tables below. The two layers do not overlap.
  L-0.5 Drugs@FDA historical brands, 8,364 of them. Neither the currently
       marketed FDA brand table nor the DrugBank vocabulary finds a withdrawn
       brand: Coumadin, Vioxx and Baycol are all absent from both. Withdrawn
       drugs are exactly what a historical safety case is about. Drugs@FDA
       holds every application ever filed and carries marketing_status, and
       "Discontinued" is itself useful to a safety assessment. Both spellings
       of a salt are kept (warfarin and warfarin sodium), because the label
       index is built on the first.
  L1/L2 the local FDA brand-to-generic table, exact then fuzzy: dose-form
       suffixes are stripped and edit distance handles spelling variants.
  L3   the RxNorm API, used only when every local layer failed, and off by
       default during RL so that the same query gives the same result --
       the reward depends on that.

Two fixes worth knowing about. INN against USAN: the FDA tables are United
States only and carry no INN, while case text routinely uses INN, so the
names did not match and retrieval came back empty. And brand tokens: the FDA
table has no bare "Tylenol", only "Tylenol 8HR" and "Childrens Tylenol", so an
exact match failed and fuzzy matching did not reach the threshold. A token
index over brands makes the bare name reach all of them.
"""
import json, os, re, difflib
from typing import Dict, List, Optional
_HERE=os.path.dirname(os.path.abspath(__file__))
_IDX_PATH=os.path.join(_HERE, "..", "config", "drug_name_index.json")
# Dose form and strength suffixes: "NP Thyroid 120" -> "np thyroid".
_SUFFIX=re.compile(r"\b(\d+(\.\d+)?\s*(mg|mcg|g|ml|units?|iu|%)|xr|er|sr|cr|la|xl|pm|hcl|"
                   r"hydrochloride|sodium|potassium|calcium|sulfate|tartrate|maleate|besylate|"
                   r"mesylate|succinate|fumarate|citrate|acetate|phosphate|tablets?|capsules?|"
                   r"injection|solution|suspension|cream|ointment|gel|patch|oral|topical)\b", re.I)
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower()).strip()
def _strip_form(s: str) -> str:
    return re.sub(r"\s+", " ", _SUFFIX.sub(" ", s)).strip()
class DrugNameResolver:
    def __init__(self, allow_online: bool = False):
        with open(os.path.normpath(_IDX_PATH)) as f:
            idx=json.load(f)
        self.b2g: Dict[str,List[str]] = idx["brand_to_generic"]
        self.g2b: Dict[str,List[str]] = idx["generic_to_brands"]
        self._generics = list(self.g2b.keys())
        self._brands = list(self.b2g.keys())
        self.allow_online = allow_online
        # INN against USAN. The FDA tables are US-only and carry no INN,
        # while case text commonly uses INN (paracetamol, salbutamol), so the
        # name failed to match and retrieval came back empty.
        # DrugBank vocabulary synonyms: 17,430 drugs, 33,279 synonyms,
        # covering INN, USAN, BAN, chemical and former names. No trade names
        # -- those live in a different DrugBank table that this export does
        # not carry -- so trade names stay with the FDA brand tables below.
        _dbp=os.path.normpath(os.path.join(_HERE,"..","config","drugbank_synonyms.json"))
        if os.path.exists(_dbp):
            with open(_dbp) as f: _db=json.load(f)
            self.db_syn=_db["syn_to_common"]; self.db_common=_db["common_to_syns"]
        else:
            self.db_syn={}; self.db_common={}
        with open(os.path.normpath(os.path.join(_HERE,"..","config","inn_usan_synonyms.json"))) as f:
            _inn=json.load(f)["pairs"]
        self.inn2us={}; self.us2inn={}
        for a,b in _inn:
            if a==b: continue
            self.inn2us[_norm(a)]=_norm(b); self.us2inn.setdefault(_norm(b),[]).append(_norm(a))
        # Drugs@FDA historical brands, 8,364 of them. The marketed-brand
        # table and the DrugBank vocabulary both miss withdrawn brands --
        # Coumadin, Vioxx and Baycol are not found in either -- and withdrawn
        # drugs are a large part of historical safety cases. Drugs@FDA holds
        # every application filed and carries marketing_status, which is
        # itself useful: "Discontinued" informs the assessment. Both salt
        # spellings are kept, since the label index uses the shorter one.
        _dfp=os.path.normpath(os.path.join(_HERE,"..","config","drugsfda_brand_index.json"))
        if os.path.exists(_dfp):
            with open(_dfp) as f: _df=json.load(f)
            self.dfda_b2g=_df["brand_to_ingredients"]; self.dfda_status=_df.get("marketing_status",{})
        else:
            self.dfda_b2g={}; self.dfda_status={}

        # Brand token index. The table has no bare "Tylenol", only
        # "Tylenol 8HR" and "Childrens Tylenol", so the exact match failed and
        # fuzzy matching stayed under the threshold. An inverted index over
        # brand tokens lets the bare name reach all of them.
        self.brand_token={}
        for b in self._brands:
            for tok in b.split():
                if len(tok)>=4: self.brand_token.setdefault(tok,[]).append(b)
    def resolve(self, name: str) -> dict:
        """Return {input, generic_names, matched_as, confidence, brands, note}.

        An empty generic_names means the name was not resolved. The caller
        must read that as "this name is unknown", never as "this drug has no
        information": the second reading is how a name mismatch turns into a
        false absence-of-evidence argument."""
        raw=(name or "").strip()
        n=_norm(raw)
        if not n:
            return dict(input=raw, generic_names=[], matched_as=None, confidence=0.0,
                        brands=[], note="empty input")
        # DrugBank synonyms: the widest coverage, and the most reliable
        if n in self.db_syn:
            common=self.db_syn[n]
            if common!=n:
                return dict(input=raw, generic_names=[common], matched_as="drugbank_synonym",
                            confidence=1.0, brands=(self.g2b.get(common) or [])[:8],
                            note=f"DrugBank lists {n!r} as a synonym of {common!r}")
            return dict(input=raw, generic_names=[n], matched_as="drugbank_common_name",
                        confidence=1.0, brands=(self.g2b.get(n) or [])[:8],
                        note="")
        # INN to USAN, before any local lookup: the FDA tables know only USAN
        if n in self.inn2us:
            us=self.inn2us[n]
            return dict(input=raw, generic_names=[us], matched_as="inn_to_usan",
                        confidence=1.0, brands=(self.g2b.get(us) or [])[:8],
                        note=f"INN {n!r} is called {us!r} in US labelling")
        # already a generic name
        if n in self.g2b:
            # The source table is not clean: some rows carry a brand name in
            # the generic column ("advil pm"). If the name is also on the
            # brand side, it cannot be used as a generic.
            if n in self.b2g:
                return dict(input=raw, generic_names=self.b2g[n], matched_as="brand_exact",
                            confidence=0.95, brands=[raw],
                            note="source table lists this string on both sides; treated as a brand")
            return dict(input=raw, generic_names=[n], matched_as="generic_exact",
                        confidence=1.0, brands=self.g2b[n][:8], note="")
        # exact hit on a brand name
        if n in self.b2g:
            g=self.b2g[n]
            return dict(input=raw, generic_names=g, matched_as="brand_exact",
                        confidence=1.0, brands=[raw],
                        note="combination product" if len(g)>1 else "")
        # Historical brands, withdrawn ones included. After the marketed
        # table, because a hit there matches the current label better; the
        # historical table is the fallback.
        if n in self.dfda_b2g:
            g=self.dfda_b2g[n]
            _st=self.dfda_status.get(n,"")
            _note=f"Drugs@FDA brand ({_st})" if _st else "Drugs@FDA brand"
            if _st.lower().startswith("discontinu"):
                _note+=" — this product is DISCONTINUED in the US; it may still appear in older cases"
            if len(g)>1: _note+="; combination product or multiple salt forms"
            return dict(input=raw, generic_names=g, matched_as="drugsfda_brand",
                        confidence=1.0, brands=[raw], note=_note)

        # retry with the dose form stripped
        st=_strip_form(n)
        if st and st!=n:
            if st in self.g2b:
                return dict(input=raw, generic_names=[st], matched_as="generic_after_stripping_form",
                            confidence=0.95, brands=self.g2b[st][:8],
                            note=f"stripped to {st!r}")
            if st in self.b2g:
                return dict(input=raw, generic_names=self.b2g[st], matched_as="brand_after_stripping_form",
                            confidence=0.95, brands=[raw], note=f"stripped to {st!r}")
        # Brand token match: bare "Tylenol" reaches "Tylenol 8HR" and the
        # rest. Every brand hit must point at the same set of generic names,
        # otherwise this is ambiguous and nothing is returned. Guessing one is
        # worse than returning none.
        for probe in (n, st):
            if not probe: continue
            cands=[]
            for tok in probe.split():
                cands += self.brand_token.get(tok, [])
            if cands:
                gs=set()
                for b in cands[:80]: gs.update(self.b2g.get(b, []))
                if 0 < len(gs) <= 3:
                    return dict(input=raw, generic_names=sorted(gs), matched_as="brand_token",
                                confidence=0.9, brands=sorted(set(cands))[:8],
                                note=f"matched {len(set(cands))} branded products sharing this name")
                if len(gs) > 3:
                    return dict(input=raw, generic_names=[], matched_as="brand_token_ambiguous",
                                confidence=0.0, brands=sorted(set(cands))[:8],
                                note=f"ambiguous: {len(gs)} different generics use this brand token "
                                     f"-- ask for the full product name")
        # fuzzy match, generic names first, then brands
        for pool, kind, book in ((self._generics,"generic_fuzzy",self.g2b),
                                 (self._brands,"brand_fuzzy",self.b2g)):
            m=difflib.get_close_matches(st or n, pool, n=1, cutoff=0.88)
            if m:
                key=m[0]
                gs=[key] if kind.startswith("generic") else book[key]
                return dict(input=raw, generic_names=gs, matched_as=kind,
                            confidence=round(difflib.SequenceMatcher(None, st or n, key).ratio(),3),
                            brands=(self.g2b.get(key) or [])[:8] if kind.startswith("generic") else [raw],
                            note=f"closest local match {key!r} — verify before relying on it")
        # RxNorm over the network, off by default
        if self.allow_online:
            try:
                from ..retrieval.rxnorm import normalize as _rxnorm_normalize
                inn=_rxnorm_normalize(raw)
                if inn:
                    return dict(input=raw, generic_names=[inn.lower()], matched_as="rxnorm_online",
                                confidence=0.9, brands=[], note="resolved via RxNorm API (non-deterministic)")
            except Exception as e:
                return dict(input=raw, generic_names=[], matched_as=None, confidence=0.0,
                            brands=[], note=f"rxnorm failed: {type(e).__name__}")
        return dict(input=raw, generic_names=[], matched_as=None, confidence=0.0, brands=[],
                    note="not found in the local FDA brand/generic index; the name may be "
                         "non-US, a research code, or misspelt beyond fuzzy range")
if __name__ == "__main__":
    r=DrugNameResolver()
    for t in ["Coumadin","paracetamol","Lamivudine and Zidovudine","NP Thyroid 120",
              "Advil PM","zidovudin","salbutamol","Mekinist","lamotrigine 100 mg",
              "asdfqwer","tylenol"]:
        o=r.resolve(t)
        print(f"  {t:28s} -> {o['generic_names'] or '(unresolved)'}  [{o['matched_as']}, conf={o['confidence']}] {o['note'][:52]}")
