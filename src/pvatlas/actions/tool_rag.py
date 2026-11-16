#!/usr/bin/env python
"""Tool retrieval: let the model ask for the actions it needs.

A large tool set does not have to sit in the prompt. The model calls Tool_RAG,
and the schemas it gets back go into the conversation as that call's result.
This works because of two properties of the rollout loop:

  * a tool call is dispatched by NAME against the full tool table from the
    config, so any tool in the config is callable whether or not its schema
    appeared in the prompt;
  * the tool list is rendered once, in the initial prompt. Later turns encode
    only the new messages and send no tools, so changing the schema list
    mid-episode has no effect.

So the schemas travel as tool RESULTS rather than as a re-rendered prompt.
Nothing is re-rendered and the incremental token concatenation stays intact.

Two scorers:

  keyword    idf-weighted token overlap. No dependencies, deterministic, no
             GPU memory. Measured macro recall@10 of 79.8%.
  embedding  sentence-transformers. Costs memory and encodes every query.

keyword is the default. During RL every rollout calls this, and determinism is
a hard requirement because the reward depends on the same query giving the
same result; an embedding model also competes with the policy for GPU memory.
"""
import json, os, re, math, hashlib, collections
from typing import List, Dict, Optional, Tuple

_STOP = set("""the a an of for by to in on and or with from is are was were be been being that this these
those it its their which who use used using when where you your we our they them then than so such may
might can could would should does do did done have has had having other more most some any all each both
few many much own same too very not no nor but if only just also about into over under again further""".split())

# Two-letter tokens that carry meaning here. A 3+ character minimum drops
# EU, US and UK entirely, which is why "the EU rule for ..." failed to reach
# the region-aware tools.
_SHORT_OK = {"eu", "us", "uk", "pt", "pk", "pd", "ae", "ar", "cv", "gi", "ml", "mg", "kg"}

def _toks(s: str) -> List[str]:
    ws = re.findall(r"[a-z][a-z0-9]*", (s or "").lower())
    return [w for w in ws if w not in _STOP and (len(w) >= 3 or w in _SHORT_OK)]

class ToolRAG:
    def __init__(self, tool_config_path: str, scorer: str = "keyword",
                 emb_model_path: Optional[str] = None, cache_dir: Optional[str] = None,
                 step_rag_num: int = 20, init_rag_num: int = 0,
                 always_include: Optional[List[str]] = None):
        import yaml
        cfg = yaml.safe_load(open(tool_config_path))
        self.tools: List[Dict] = cfg["tools"]
        self.names: List[str] = [t["name"] for t in self.tools]
        self.schemas: Dict[str, Dict] = {t["name"]: t["tool_schema"] for t in self.tools}
        self.descs: Dict[str, str] = {
            t["name"]: t["tool_schema"]["function"].get("description", "") for t in self.tools}
        self.step_rag_num = int(step_rag_num)
        self.init_rag_num = int(init_rag_num)
        # init_rag_num=0 means retrieval only. always_include is the escape
        # hatch: if a model never thinks to call Tool_RAG, pin one or two
        # frequently used tools into the prompt.
        self.always_include = list(always_include or [])
        self.scorer = scorer
        self._emb = None; self._tool_vecs = None
        from .tool_rag_expansion import EXPANSION, sibling_closure
        self._expansion = EXPANSION
        self._sibling_closure = sibling_closure
        # Document expansion: tool name, description and domain synonyms.
        # The expansion terms come from what the tool does, never from
        # evaluation errors.
        self._docs = [_toks(n.replace("_", " ") + " " + self.descs[n] + " "
                            + EXPANSION.get(n, "")) for n in self.names]
        df = collections.Counter()
        for d in self._docs: df.update(set(d))
        N = max(1, len(self._docs))
        self._idf = {w: math.log(1 + N / (1 + df[w])) for w in df}
        self._doc_sets = [set(d) for d in self._docs]
        if scorer == "embedding":
            self._init_emb(emb_model_path, cache_dir)

    # ---------- embedding scorer (optional) ----------
    def _fingerprint(self) -> str:
        return hashlib.md5(json.dumps(
            [(n, self.descs[n]) for n in self.names], sort_keys=True).encode()).hexdigest()[:16]

    def _init_emb(self, model_path, cache_dir):
        from sentence_transformers import SentenceTransformer
        import numpy as np
        self._np = np
        self._emb = SentenceTransformer(model_path)
        cache_dir = cache_dir or os.path.dirname(os.path.abspath(__file__))
        # The cache key carries a fingerprint of the descriptions, so
        # editing one recomputes automatically.
        p = os.path.join(cache_dir, f"tool_vecs_{self._fingerprint()}.npy")
        if os.path.exists(p):
            self._tool_vecs = np.load(p)
        else:
            texts = [n.replace("_", " ") + ". " + self.descs[n] for n in self.names]
            self._tool_vecs = self._emb.encode(texts, normalize_embeddings=True,
                                               show_progress_bar=False)
            np.save(p, self._tool_vecs)

    # ---------- retrieval ----------
    def rank(self, query: str) -> List[str]:
        """Every tool name, most relevant first."""
        if self.scorer == "embedding" and self._emb is not None:
            qv = self._emb.encode([query], normalize_embeddings=True, show_progress_bar=False)
            s = (qv @ self._tool_vecs.T)[0]
            order = list(self._np.argsort(-s))
        else:
            qt = set(_toks(query))
            s = [sum(self._idf.get(w, 0.0) for w in (ds & qt)) for ds in self._doc_sets]
            order = sorted(range(len(s)), key=lambda i: -s[i])
        return [self.names[i] for i in order]

    def retrieve(self, query: str, top_k: Optional[int] = None) -> Tuple[List[str], List[Dict]]:
        """step_rag_num defaults to 20.

        Measured: returning 10 at a time, the model called Tool_RAG 1.47 times
        on average (27.4% twice, 8.1% three times) and spent 45% of its action
        budget looking for tools, leaving 1.45 retrievals per task against 3.25
        for the control. Returning 20, more than half the table, makes one call
        enough.

        Over-fetching a multiple of the requested number does not apply here.
        It exists to leave room for filtering special tools out of a large
        candidate set; this table is small and the scorer already ranks all of
        it, so over-fetching is a no-op.

        Tool_RAG itself is excluded from its own results, and retrieved
        schemas stay in the conversation rather than being displaced by later
        calls.
        """
        k = self.step_rag_num if top_k is None else int(top_k)
        ranked = [n for n in self.rank(query) if n != "Tool_RAG"]
        picked = [n for n in self.always_include if n in self.schemas]
        # Take part of the quota by score, close over siblings, then fill the
        # rest by score. Without the closure, the core member of a family can
        # be pushed out entirely by its own fine-grained siblings.
        head = max(3, k // 2)
        for n in ranked:
            if len(picked) >= head: break
            if n not in picked: picked.append(n)
        for n in self._sibling_closure(picked, set(self.schemas)):
            if len(picked) >= k: break
            if n not in picked: picked.append(n)
        for n in ranked:
            if len(picked) >= k: break
            if n not in picked: picked.append(n)
        return picked, [self.schemas[n] for n in picked]

    # ---------- the two entry points the agent uses ----------
    def initial_schemas(self) -> List[Dict]:
        """The tools block of the initial prompt. With init_rag_num=0 this is
        Tool_RAG alone."""
        out = [self.tool_rag_schema()]
        for n in self.always_include:
            if n in self.schemas: out.append(self.schemas[n])
        if self.init_rag_num > 0:
            for n in self.names[:self.init_rag_num]:
                if n not in self.always_include: out.append(self.schemas[n])
        return out

    def tool_rag_schema(self) -> Dict:
        return {"type": "function", "function": {
            "name": "Tool_RAG",
            "description": (
                "Find the tools you need. You start with NO domain tools: describe in one sentence "
                "what information you are missing, and this returns the tools that can get it, with "
                "their exact parameters. Call it again with a different description whenever you need "
                "a different kind of evidence.\n"
                f"There are {len(self.names)} domain tools available covering: regulatory guidelines "
                "filtered by jurisdiction, individual drug-label sections, FAERS reporting statistics, "
                "MedDRA coding, and knowledge-graph mechanism paths between drugs and events."),
            "parameters": {"type": "object", "properties": {
                "query": {"type": "string", "description":
                    "One sentence saying what you need, e.g. 'the EU rule for how fast a serious "
                    "unexpected reaction must be reported' or 'whether rash is a labelled reaction "
                    "of lamotrigine' or 'how amiodarone could pharmacologically affect warfarin'."}},
                "required": ["query"]}}}

    # The response has to fit the tool-response limit, which the loop applies
    # as a hard character cut on the raw string. Returning full JSON schemas
    # produced 8,825 characters at k=10 and 16,135 at k=20, so the model
    # received syntactically broken JSON listing only some of the tools. That
    # is why 78% of the zero-evidence tasks called Tool_RAG again and again:
    # each call handed back half a menu. It also means the k=10 experiment
    # that measured -0.0535 was contaminated and cannot be read as the cost of
    # the budget alone.
    #
    # So the response is a compact signature instead: the tool name, the first
    # sentence of its description, and the parameters as name, type, the head
    # of any enum and whether it is required. Calling a tool by name needs
    # those; it does not need JSON-schema boilerplate.
    _BUDGET = 5500          # 500 characters of headroom for the JSON wrapper

    @staticmethod
    def _first_sentence(txt: str, cap: int = 220) -> str:
        t = " ".join(str(txt or "").split())
        for sep in (". ", "\n"):
            i = t.find(sep)
            if 0 < i <= cap:
                return t[:i + 1]
        return t[:cap] + ("…" if len(t) > cap else "")

    @classmethod
    def _sig(cls, schema: Dict) -> str:
        fn = schema.get("function", {}) or {}
        pr = (fn.get("parameters", {}) or {}).get("properties", {}) or {}
        req = set((fn.get("parameters", {}) or {}).get("required", []) or [])
        parts = []
        for k, v in pr.items():
            t = v.get("type", "?")
            if v.get("enum"):
                e = [str(x) for x in v["enum"]]
                t = "one of " + ",".join(e[:6]) + ("…" if len(e) > 6 else "")
            parts.append(f"{k}:{t}" + ("*" if k in req else ""))
        return f"{fn.get('name','?')}({'; '.join(parts)})"

    def format_response(self, query: str, picked: List[str], schemas: List[Dict]) -> str:
        """What a Tool_RAG call returns: compact signatures, never silently
        truncated. Over budget, whole entries are dropped from the end and the
        count of dropped entries is stated, so the model knows whether it is
        looking at the whole list or part of it. `*` marks a required
        parameter."""
        lines, dropped = [], 0
        for n, sc in zip(picked, schemas):
            fn = sc.get("function", {}) or {}
            entry = f"{self._sig(sc)}\n    {self._first_sentence(fn.get('description',''))}"
            if sum(len(x) + 1 for x in lines) + len(entry) > self._BUDGET:
                dropped = len(picked) - len(lines)
                break
            lines.append(entry)
        note = ("Call any of these BY NAME with the parameters shown (* = required). "
                "These are TOOLS, not evidence — you have not retrieved anything yet. "
                "Call one of them now rather than answering.")
        if dropped:
            note += f" ({dropped} lower-ranked tools omitted to fit the response limit.)"
        return json.dumps({"query": query,
                           "tools_now_available": picked[:len(lines)],
                           "how_to_use": note,
                           "tools": lines}, ensure_ascii=False)


if __name__ == "__main__":
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    tr = ToolRAG(os.path.join(here, "..", "config", "tool_config.yaml"),
                 scorer=("embedding" if "--emb" in sys.argv else "keyword"))
    print(f"loaded {len(tr.names)} tools, scorer={tr.scorer}, step_rag_num={tr.step_rag_num}, "
          f"init_rag_num={tr.init_rag_num}")
    print(f"initial prompt tools block: {[s['function']['name'] for s in tr.initial_schemas()]}")
    import json as _j
    print(f"the Tool_RAG schema itself is about {len(_j.dumps(tr.tool_rag_schema()))//4} tokens\n")
    for q in ["the EU rule for how fast a serious unexpected reaction must be reported",
              "whether rash is a labelled adverse reaction of lamotrigine",
              "how amiodarone could pharmacologically affect warfarin",
              "the MedDRA preferred term for foul taste sensation",
              "is this event serious under ICH E2A",
              "FAERS disproportionality for zidovudine and anaemia",
              "which priority tier applies to a non-serious labelled reaction",
              "pregnancy risk of valproate"]:
        picked,_ = tr.retrieve(q, top_k=6)
        print(f"  Q: {q}")
        print(f"     -> {picked}")
