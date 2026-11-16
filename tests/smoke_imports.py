#!/usr/bin/env python3
"""Import every module and check the properties that are easy to break.

No GPU, no index, no network. Heavy third-party packages are stubbed, because
what this checks is first-party: that the package imports, that the nine
actions in the config are the nine the server knows, that the date rule
normalizes and reaches the response, and that nothing re-grew a second copy of
anything.
"""
from __future__ import annotations

import importlib
import importlib.machinery
import re
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Stub only what is both heavy and absent. A module that IS installed is used.
for name in ("faiss", "torch", "sentence_transformers", "rank_bm25", "neo4j",
             "networkx", "numpy", "markdown_it", "bs4", "openai", "dotenv"):
    if name in sys.modules:
        continue
    try:
        importlib.import_module(name)
        continue
    except Exception:
        pass
    m = types.ModuleType(name)
    m.__spec__ = importlib.machinery.ModuleSpec(name, None, is_package=True)
    m.__path__ = []  # type: ignore[attr-defined]
    m.__getattr__ = lambda attr, _n=name: types.SimpleNamespace()  # type: ignore[attr-defined]
    sys.modules[name] = m

failures: list[tuple[str, str]] = []


def check(label, fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        failures.append((label, f"{type(e).__name__}: {e}"))
        print(f"  FAIL  {label}\n          {type(e).__name__}: {e}")
    else:
        print(f"  ok    {label}")


print("importing pvatlas modules")

check("pvatlas", lambda: importlib.import_module("pvatlas"))
check("pvatlas.client", lambda: importlib.import_module("pvatlas.client"))
check("pvatlas.actions.task_detect", lambda: importlib.import_module("pvatlas.actions.task_detect"))
check("pvatlas.actions.drug_names", lambda: importlib.import_module("pvatlas.actions.drug_names"))
check("pvatlas.actions.tool_rag", lambda: importlib.import_module("pvatlas.actions.tool_rag"))
check("pvatlas.actions.region_inventory",
      lambda: importlib.import_module("pvatlas.actions.region_inventory"))
check("pvatlas.retrieval.rxnorm", lambda: importlib.import_module("pvatlas.retrieval.rxnorm"))
check("pvatlas.retrieval.batching", lambda: importlib.import_module("pvatlas.retrieval.batching"))
def _guidelines():
    """The guideline build pipeline must at least import.

    It did not: two of its stages lived in modules that were never copied into
    the package, and the import of one of them was at module level, so the
    whole file failed to load. Nothing here imported it, so every check passed.
    """
    import pvatlas.guidelines.build as B
    import pvatlas.guidelines.indexes as I
    import pvatlas.guidelines.cui as C
    for name in ("build_guideline_description_faiss", "build_section_title_bm25",
                 "build_pv_keyword_index"):
        assert hasattr(I, name), "indexes is missing " + name
    for name in ("load_umls_cui_mapping", "enrich_kg_with_all_cuis",
                 "enrich_guideline_with_cuis", "match_guideline_tree_to_kg"):
        assert hasattr(C, name), "cui is missing " + name
check("pvatlas.guidelines.* (build, indexes, cui)", _guidelines)

check("pvatlas.graph.region_scope", lambda: importlib.import_module("pvatlas.graph.region_scope"))


def _nine_actions():
    import yaml
    cfg = yaml.safe_load((ROOT / "configs" / "actions.yaml").read_text())
    names = [t["tool_schema"]["function"]["name"] for t in cfg["tools"]]
    assert len(names) == 9, f"{len(names)} actions, expected nine: {names}"
    assert len(set(names)) == 9, f"duplicate action names: {names}"
check("configs/actions.yaml declares exactly nine query actions", _nine_actions)


def _activity_detection():
    """The activity has to come from the task text. If this ever reads a label
    or an id, it cannot be used at inference and the number it produces is a
    measurement of the label, not of the text."""
    from pvatlas.actions.task_detect import detect_task_type
    import inspect
    src = inspect.getsource(sys.modules["pvatlas.actions.task_detect"])
    # "label" is a PV term here (a labelled reaction), so it is not in this
    # list; what must not appear is anything that reads the answer key.
    for forbidden in ("gold", "correct_answer", "task_id", "answer_key"):
        assert forbidden not in src, f"the activity detector reads {forbidden!r}"
    # the three signal activities must stay distinguishable
    a = detect_task_type("Should this signal be prioritized for further review?")
    b = detect_task_type("Is this a validated signal under GVP Module IX?")
    assert a != b, f"signal activities collapsed: {a!r} == {b!r}"
check("the activity detector reads only the task text", _activity_detection)


def _date_rule():
    """The date rule is a rule of the episode, so it applies to every action.

    What this pins down is the part that is easy to lose: the normalizing of a
    date, the dropping of a record published after it, and the fact that each
    route says which date of its own source the cutoff was applied to. A route
    that answers without that block is a route whose answer cannot be told
    apart from an ungated one.
    """
    import inspect
    import pvatlas.server as S
    src = inspect.getsource(S)

    # 1. a date, however it was written, becomes one cutoff
    for raw, want in (("2021-03-04", "20210304"), ("20210304", "20210304"),
                      ("2021-03", "20210328"), ("2021", "20211231"),
                      ("", ""), (None, "")):
        got = S._as_of(types.SimpleNamespace(as_of_date=raw))
        assert got == want, f"_as_of({raw!r}) = {got!r}, expected {want!r}"
        assert S._as_of({"as_of_date": raw}) == want, "a dict request is read differently"

    # 2. every kind of record says what it is dated by
    for kind in ("guideline", "drug_label", "faers", "meddra", "graph"):
        blk = S._date_rule(types.SimpleNamespace(as_of_date="2021-03-04"), kind)
        assert blk["as_of_date"] == "20210304", kind
        assert blk["date_basis"], f"{kind} does not say what dates it"
    assert S._date_rule(types.SimpleNamespace(as_of_date="2021"), "faers")["date_gated"]
    # a dictionary has no per-record date, and the answer has to admit it
    assert not S._date_rule(types.SimpleNamespace(as_of_date="2021"), "meddra")["date_gated"]
    # no date on the request is an ungated answer, and says so
    assert S._date_rule(types.SimpleNamespace(as_of_date=None), "faers")["date_gated"] is False

    # 3. a guideline published after the case is dropped; an undated one is
    #    kept and counted, never dropped in silence
    items = [{"year": "2019"}, {"year": "2021"}, {"year": "2024"}, {"year": ""}]
    kept, dropped, undated = S._apply_date_rule(items, "20210304")
    assert [i["year"] for i in kept] == ["2019", "2021", ""], kept
    assert (dropped, undated) == (1, 1), (dropped, undated)
    assert S._apply_date_rule(items, "")[0] == items, "no cutoff must change nothing"

    # 4. the live sources are bounded in the query itself, not after the fact
    assert S._openfda_date_clause("receivedate", "20210304") == \
        "+AND+receivedate:[19000101+TO+20210304]"
    assert S._openfda_date_clause("effective_time", "") == ""
    assert "effective_time:desc" in src, \
        "the label route does not ask for the latest version at or before the cutoff"
    assert "_openfda_date_clause(\"receivedate\"" in src, "FAERS counts are not bounded"

    # 5. each route reports the rule rather than hard-coding one cutoff field
    assert src.count("_date_rule(req,") >= 9, \
        "not every route reports the rule it was served under"

    # 6. the client carries the date for the whole episode, so no single call
    #    can drop it by forgetting an argument
    from pvatlas.client import PVAtlasClient
    c = PVAtlasClient.__new__(PVAtlasClient)
    c.as_of_date = "2021-03-04"
    assert c._dated({"drug": "warfarin"})["as_of_date"] == "2021-03-04"
    assert c._dated({"drug": "w", "as_of_date": "2019"})["as_of_date"] == "2019", \
        "a date given to one call must win over the client's"
    c.as_of_date = None
    assert "as_of_date" not in c._dated({"drug": "warfarin"})
    for name in ("retrieve_two_stage", "retrieve_drug_label", "retrieve_faers",
                 "retrieve_meddra"):
        assert hasattr(PVAtlasClient, name), f"the client cannot reach {name}"
check("the date rule reaches every action and every answer", _date_rule)


def _one_copy():
    """Two copies of the retriever is how this project once served logic from
    a revision nobody believed was running."""
    import inspect
    import pvatlas.server as S
    src = inspect.getsource(S)
    assert "from .retrieval.search import PVAtlasRetriever" in src, \
        "the server does not import the retriever from this package"
    assert not re.search(r"\bfrom\s+[a-z_]*query[a-z_0-9]*\s+import", src), \
        "a second copy of the retriever came back"
check("the server imports the one retriever in this package", _one_copy)

print()
if failures:
    print(f"{len(failures)} FAILED")
    for label, err in failures:
        print(f"  {label}\n    {err}")
    sys.exit(1)
print("all checks passed (heavy dependencies stubbed where absent)")
