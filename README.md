# PVAtlas

**A global drug safety environment**

[![Website](https://img.shields.io/badge/Website-PVAtlas-2ea44f)](https://mims-harvard.github.io/PVAtlas/)
[![alphaXiv](https://img.shields.io/badge/alphaXiv-paper-red)](https://www.alphaxiv.org/abs/2612.pvigil-verifiable-drug-safety-monitoring)
[![Code](https://img.shields.io/badge/Code-PVAtlas-8B5CF6)](https://github.com/mims-harvard/PVAtlas)
[![PVigil](https://img.shields.io/badge/Agent-PVigil-0EA5E9)](https://github.com/mims-harvard/PVigil)

<p align="center">
  <img src="docs/assets/how_pvigil_works.gif" alt="PVigil assesses one case safety report in PVAtlas" width="860">
</p>
<p align="center"><sub>PVigil assesses a fictitious case safety report in PVAtlas. The same animation is on the PVigil website.</sub></p>

Assessing one case safety report means reading the label of the drug, the earlier reports of the
same drug and event, the MedDRA terms, and the guidelines of the country the report came from.
Those live in separate systems, and many guidelines exist only as PDF files. PVAtlas puts them
behind nine query actions, every one of them bound by the date and the region of the case, and
every answer a record carrying the identifier its citation will be checked against. It is the
environment [PVigil](https://github.com/mims-harvard/PVigil) is trained and evaluated in.

---

## Installation

```bash
pip install "git+https://github.com/mims-harvard/PVAtlas.git"
```

For the retrieval server and the index builders:

```bash
pip install "pvatlas[server,retrieval] @ git+https://github.com/mims-harvard/PVAtlas.git"
```

## Quick start

The server runs where your index and your API keys are. Copy `.env.template` to `.env`, fill it
in, and start it:

```bash
cp .env.template .env
python -m pvatlas.server --host 0.0.0.0 --port 8010
# health:  curl localhost:8010/health
# actions: configs/actions.yaml
```

### One episode

The date and the region belong to the episode, so they are given once, to the client. Every
request it makes carries them, and no action takes a date of its own.

```python
from pvatlas import PVAtlasClient

# One client per case. The cutoff is the date the case was received.
pv = PVAtlasClient("http://localhost:8010", as_of_date="2021-03-04")

out = pv.retrieve_two_stage(
    query="seriousness criteria for an adverse reaction",
    region="US",          # the region of the case; global bodies are kept as well
    top_k=5,
)

for sec in out["sections"]:
    print(f"  {sec['ref_id']}  {sec['organization']} · {sec['year']}")
    print(f"      {sec['title']}")

print(f"  date_basis = {out['date_basis']}")
print(f"  date_gated = {out['date_gated']}, dropped = {out['num_dropped_after_cutoff']}")
```

### The label in force on the date of the case

```python
label = pv.retrieve_drug_label(drug="omalizumab", section="adverse_reactions")

print(f"  version in force = {label['date_basis']}")
print(f"  sections = {len(label['sections'])}")
```

### Disproportionality counts a reviewer would have seen

```python
faers = pv.retrieve_faers(drug="omalizumab", event="urticaria")

c = faers["counts"]
print(f"  N = {c['N']}, n_drug = {c['n_drug']}, n_ae = {c['n_ae']}, n_both = {c['n_drug_ae']}")
print(f"  counted up to {faers['as_of_date']} ({faers['date_basis']})")
```

### A dictionary has no date, and the answer says so

```python
m = pv.retrieve_meddra(term="urticaria")

print(f"  {m['items'][0]['pt']} → {m['items'][0]['hlt']} → {m['items'][0]['soc']}")
print(f"  date_gated = {m['date_gated']}")   # False: one version, nothing to filter
```

### Async

```python
from pvatlas import PVAtlasClientAsync

async with PVAtlasClientAsync("http://localhost:8010", as_of_date="2021-03-04") as pv:
    out = await pv.retrieve_two_stage(query="RUCAM scoring", region="EU", top_k=5)
```

## The nine actions

`configs/actions.yaml` holds their schemas, and it is the same file the agent is given, so what an
action advertises and what the server serves cannot drift apart.

| action | returns | the cutoff is applied to |
| --- | --- | --- |
| `search_pv_guideline` | `[G_…]` guideline sections | publication year of the guideline |
| `search_clinical_guideline` | `[G_…]` guideline sections | publication year of the guideline |
| `search_drug_label` | `[L_…]` label sections | effective date of the version in force |
| `lookup_drug_pharmacology` | `[L_…] [K_…]` targets, pathways | nothing: one graph snapshot |
| `search_drug_adverse_effects` | `[K_…]` drug–event associations | nothing: one graph snapshot |
| `search_drug_interactions` | `[K_…]` drug–drug relations | the label passage only |
| `search_drug_class_safety` | `[K_…]` class nodes | nothing: one graph snapshot |
| `search_faers_signal` | `[F_…]` counts | receipt date of the report |
| `lookup_meddra_code` | `[M_…]` term chain | nothing: a dictionary at one version |

## The rules of an episode

Two rules hold for every action, and the environment applies both — the agent passes neither.

**Date.** No action returns a record dated after the case. The sources do not share one date
field and two of them carry none, so every answer reports the cutoff (`as_of_date`), the field it
landed on (`date_basis`), whether it could filter at all (`date_gated`), and how many records it
dropped or could not date.

**Region.** A guideline query keeps the guidelines of the region of the case together with the
ones tagged global, which come from ICH, CIOMS and WHO. A regional filter therefore adds the
local rules rather than removing the international ones.

```python
# A reviewer assessing a case in March 2021 could not read a label revised in 2023.
out = pv.retrieve_two_stage(query="hepatotoxicity", region="UK", top_k=5)
assert out["date_gated"] is True
assert out["as_of_date"] == "20210304"
```

| field | description |
| --- | --- |
| `as_of_date` | the cutoff, as `YYYYMMDD` |
| `date_basis` | which date of the source the cutoff was applied to |
| `date_gated` | whether that source carries a per-record date at all |
| `num_dropped_after_cutoff` | records removed because they postdate the case |
| `num_undated` | records kept and counted because their date would not parse |

An undated guideline is kept rather than dropped in silence: dropping those quietly would remove
some of the oldest and most cited standards.

## Repository layout

| path | what is in it |
| --- | --- |
| `src/pvatlas/server.py` | the FastAPI server, the nine routes and the date rule |
| `src/pvatlas/client.py` | the sync and async clients |
| `src/pvatlas/actions/` | one module per action |
| `src/pvatlas/guidelines/` | PDF → Markdown → section tree, and the usefulness pass |
| `src/pvatlas/retrieval/` | BM25, the MedCPT encoder, the FAISS index, the two-stage search |
| `src/pvatlas/graph/` | the drug safety graph loader |
| `configs/actions.yaml` | the action schemas the agent is given |
| `scripts/` | the index builders and the release checks |
| `guide/` | the written guide to the rules and the site |
| `docs/` | the project website |

## Running the checks

```bash
make check          # imports, configs, the date rule, and the release checks
python tests/check_site.py
```

## What is not here

The processing code is public. The processed corpus is not, and neither is any part of it:
guideline text, section outlines, the summaries PVAtlas writes from a document, the graph itself,
and the records of one publisher that reserves them. Case safety reports are held under a data
use agreement. MedDRA and UMLS are licensed from the MSSO and the NLM. Model weights are not
released.

Build your own index from your own copies of the sources with `scripts/`.

## Citation

```bibtex
@misc{2612.pvigil-verifiable-drug-safety-monitoring,
      title={An AI Agent With Verifiable Reasoning for Global Monitoring of Drug Safety},
      author={Xiaorui Su and Michelle Dai and Jeffery L. Painter and Ying Jin and Gregory E. Powell and Darmendra Ramcharran and Vijay Kara and Andrew Bate and Marinka Zitnik},
      year={2026},
      publisher={alphaXiv},
      url={https://www.alphaxiv.org/abs/2612.pvigil-verifiable-drug-safety-monitoring},
}
```

## License

MIT, Copyright © 2026 Zitnik Lab, Harvard Medical School. The licence covers the code in this
repository and nothing it is run against.

PVAtlas is research software. It is not a medical device, it has no regulatory clearance, and it
has not been validated for use in drug safety practice.

## Acknowledgements

Guidance comes from ICH, CIOMS, WHO and the national regulators that publish it. FAERS is reached
through openFDA, drug labels through openFDA, DailyMed and the EMA, drug names through RxNav and
RxNorm, and MedDRA terms through the UMLS. The drug safety graph comes from OptimusKG, version 0.37.0. Retrieval uses MedCPT and FAISS.
