"""Normalize a drug name to its ingredient, through RxNav and RxNorm.

A name in a case report can be a brand, a salt form, a non-English spelling or
a combination. The label index and the graph are built on ingredient names, so
a name that is not normalized simply retrieves nothing -- and nothing reads as
"no evidence" rather than "wrong name".

Two steps, exact before fuzzy:

  1. /rxcui.json?name=X        an exact match, which already covers brands
                               (Coumadin, Advil), generics, salt forms and
                               common non-English spellings
  2. /approximateTerm.json     only when the exact match missed, and only
                               above a score threshold

Then /rxcui/<id>/related?tty=IN gives the ingredient. If the concept found is
already an ingredient, its own name is the answer.

Non-ASCII input is rejected before either call. The approximate endpoint is an
English drug dictionary: given Cyrillic, accented or CJK input it returns
confident matches that have nothing to do with the drug, which is worse than
returning nothing, because the caller cannot tell the difference.
"""
from __future__ import annotations

import json
import threading
import urllib.parse
import urllib.request
from typing import Optional

_BASE = "https://rxnav.nlm.nih.gov/REST"

# Real matches score around 10 to 13; a nonsense string scores around 5. The
# threshold rejects "xxx-fake-drug" (5.3) while accepting "vioxx" (9.3) and
# "paracetamol" with an accent (7.05).
_APPROX_MIN_SCORE = 7.0

_cache: dict[str, Optional[str]] = {}
_lock = threading.Lock()


def _get(url: str, timeout: int):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read())


def normalize(drug_name: str, timeout: int = 10) -> Optional[str]:
    """Return the ingredient name, or None when the name cannot be resolved."""
    key = (drug_name or "").strip().lower()
    if not key:
        return None

    ascii_only = "".join(c for c in key if c.isascii())
    if len(ascii_only) < max(3, int(len(key) * 0.7)):
        with _lock:
            _cache[key] = None
        return None

    with _lock:
        if key in _cache:
            return _cache[key]

    enc = urllib.parse.quote(drug_name)
    result: Optional[str] = None
    try:
        rxcui = ""
        try:
            data = _get(f"{_BASE}/rxcui.json?name={enc}", timeout)
            ids = (data.get("idGroup") or {}).get("rxnormId") or []
            if ids:
                rxcui = ids[0]
        except Exception:
            pass

        if not rxcui:
            data = _get(f"{_BASE}/approximateTerm.json?term={enc}&maxEntries=1", timeout)
            candidates = (data.get("approximateGroup") or {}).get("candidate") or []
            if candidates and float(candidates[0].get("score", 0) or 0) >= _APPROX_MIN_SCORE:
                rxcui = candidates[0].get("rxcui", "")

        if rxcui:
            props = _get(f"{_BASE}/rxcui/{rxcui}/properties.json", timeout)
            prop = props.get("properties") or {}
            if (prop.get("tty") or "").upper() == "IN":
                result = prop.get("name") or None
            else:
                rel = _get(f"{_BASE}/rxcui/{rxcui}/related.json?tty=IN", timeout)
                groups = ((rel.get("relatedGroup") or {}).get("conceptGroup") or [])
                for g in groups:
                    for c in (g.get("conceptProperties") or []):
                        if c.get("name"):
                            result = c["name"]
                            break
                    if result:
                        break
                if not result:
                    result = prop.get("name") or None
    except Exception:
        result = None

    with _lock:
        _cache[key] = result
    return result
