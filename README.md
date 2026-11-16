# PVAtlas

**A global pharmacovigilance environment that an agent can act in.**

[![Website](https://img.shields.io/badge/website-PVAtlas-1F4E6E)](https://mims-harvard.github.io/PVAtlas/)
[![Agent](https://img.shields.io/badge/agent-PVigil-2E5E7E)](https://github.com/mims-harvard/PVigil)
[![Python](https://img.shields.io/badge/python-3.9%2B-3776AB)](https://www.python.org/)
[![License](https://img.shields.io/badge/license-MIT-6B8E2A)](LICENSE)

In drug safety practice the records needed to assess one case live in separate
places: guidelines that often exist only as PDF files or web pages, drug
labels, national and regional databases of case safety reports, coding
dictionaries and pharmacological resources. PVAtlas brings them together in one
environment with four parts — the records an agent can observe, the actions it
can take on them, the rules of each episode, and the verifiers that check each
reasoning step.

[PVigil](https://github.com/mims-harvard/PVigil) is the agent trained in it, and
the project site is at **https://mims-harvard.github.io/PVAtlas/**.

## The four parts

### Records

Six kinds of source that safety experts consult.

| | |
|---|---|
| Guidelines | 4,078 from 19 international, regional and national organizations, each tagged with the region where it applies, parsed into 299,850 sections |
| Drug labels | openFDA and DailyMed for the United States, EMA summaries of product characteristics for the European Union, queried live |
| Case safety reports | FAERS through the openFDA API, and the database of a marketing authorization holder |
| MedDRA | 91,317 codes through UMLS, with the chain from each preferred term to its SOC and the siblings under each HLT |
| Drug safety associations | 1,255,810 associations over 11,436 drugs, 2,103 diseases and 501 phenotypes |
| Drug pharmacology | targets, pathways, tissues and processes for 13,116 drugs |

### Actions

Nine query actions, in four groups: two guideline searches, five drug-record
searches, one case-report search and one MedDRA lookup. `configs/tools.yaml`
holds their schemas, and it is the same file the agent is given, so what a tool
advertises and what the server serves cannot drift apart.

### Rules of each episode

Neither is a parameter the agent may choose.

**Region.** Each guideline is tagged with one of twelve regions. A query keeps
the guidelines of the region of the case together with the ones tagged global,
which come from ICH, CIOMS and WHO and are kept for every case. Seven
regulators have their own guidelines here — the United States, the European
Union, the United Kingdom, Japan, Australia, China and Kenya. When the case
states no country, the search covers all guidelines.

**Date.** Every one of the nine actions is bound by the date of the case. The
sources do not share one date field, so the rule lands on a different date in
each — FAERS and the holder's reports by receipt date, drug labels by the
effective date of the version, guidelines by publication year — and MedDRA and
the graph are fixed snapshots with no per-record date at all. Every answer
reports the cutoff, which date of its source that cutoff was applied to, and
whether it could filter anything, so an ungated answer is never mistaken for a
gated one. The agent never sends the date: the client is built for a case and
puts it on every request. See [guide/rules.md](guide/rules.md).

### Verifiers

Each query returns records, never free text. A record carries its passage, its
source and a source identifier built from the real source keys — the
organization, guideline and section for a guideline passage, the graph node for
a relation, the label section for a drug label — and not from a running
counter. The same source therefore keeps the same identifier in every turn, and
an identifier that no query returned points at nothing. That is what makes the
citation check in PVigil's reward mean something.

## How a guideline becomes searchable

This is the part of the pipeline that is published. The processed text is not;
see **What is not here**.

```
PDF  ──parse──▶  Markdown  ──▶  section tree  ──▶  usefulness mark  ──▶  index
```

1. **Parse.** Each guideline is converted to Markdown. The conversion loses
   heading levels, so the section structure is rebuilt while parsing, and HTML
   tables are kept — guidance given in a table is guidance, and dropping tables
   loses things like the RUCAM scoring grid outright.
2. **Mark.** Every section is marked useful or not. Nothing is deleted, so a
   returned passage always keeps the sections around it. An LLM reads each
   section and decides whether it carries clinical or safety content as opposed
   to a table of contents, a reference list or a version note; sections under
   50 characters are marked without a call. A second pass recovers PV sections
   the first missed, by matching titles and paths against a fixed list of
   regulatory terms (ICH E2A to E2F, PSUR, PBRER, RMP, ICSR, RUCAM, WHO-UMC,
   MedDRA, benefit-risk). 146,956 of 299,850 sections are marked useful, 2,323
   of them recovered in the second pass.
3. **Index.** Every section is embedded with MedCPT and stored in a FAISS
   index. All sections are embedded; the mark is applied when a query is
   answered, not when the index is built.

```bash
python -m pvatlas.guidelines.build --phase 0 --index_dir "$PVATLAS_INDEX_DIR"
python -m pvatlas.guidelines.section_marking
python -m pvatlas.guidelines.useful_index
```

## How a query is answered

Two stages, so that a passage is always read inside the guideline it belongs
to.

**Stage 1** matches the query against a description of each guideline and keeps
the ten best, adding a description score, a keyword score and a title score
with weights 0.5, 0.3 and 0.2, plus an activity-relevance score at 0.4, and
keeping at most two versions of the same title.

**Stage 2** searches the sections of those ten and returns the three best. BM25
runs over the section text, with PV synonyms added to the query and stopwords
removed, for BM25 only. The other leg embeds the query with MedCPT and scores
each section against the FAISS index. The two are summed at 0.7 and 0.3, the
candidates are reranked with the MedCPT cross encoder, and the final score
gives the cross encoder 0.8, the dense score 0.15 and BM25 0.05. Sections that
are near-duplicates at a Jaccard threshold of 0.62 are removed, and at most
four sections come from any one guideline.

So a strong match in words or in meaning can bring a section into the
candidates, and the cross encoder decides the order.

## Running it

```bash
pip install -e ".[serve]"
cp .env.template .env            # fill in paths
make check                       # release hygiene, also a sanity check of your tree
PVATLAS_INDEX_DIR=/path/to/index make serve
```

```python
from pvatlas.client import PVAtlasClient

# The date of the case is given once, to the client, and every query it
# makes carries it. It is a rule of the episode, not an argument of a call.
atlas = PVAtlasClient("http://localhost:8010", as_of_date="2021-03-04")

atlas.retrieve_two_stage(
    query="expedited reporting timeline for a serious unexpected reaction",
    region="EU",
)
atlas.retrieve_drug_label("warfarin", "adverse_reactions")
atlas.retrieve_faers("warfarin", "haemorrhage")
```

## Repository layout

```
src/pvatlas/
    guidelines/  PDF to Markdown to section tree to index; the usefulness mark
    retrieval/   two-stage search, the batchers, the local encoders, RxNorm
    graph/       export to Neo4j, and the region tagging of each guideline
    actions/     the rules in front of the actions: activity detection, drug
                 name resolution, tool retrieval, the region inventory
    server.py    the HTTP service an agent talks to
    client.py    a thin client for it
configs/         tools.yaml, the nine query actions
guide/           the records, the rules, and how the site is built
docs/            the project site, served by GitHub Pages
tools/           check_release.sh (what `make check` runs), and
                 build_site_data.py, which builds the site's data files
```

## What is not here

**No data.** Not by oversight — most of it is not ours to give.

| | |
|---|---|
| Processed guideline sections | Guideline text is copyrighted. The pipeline that produces the sections is published; the sections are not, and neither are the indexes built from them, nor the section outlines, nor the summaries we write from a document. |
| The case safety report corpus | Private, and handled under a data use agreement with the holder. |
| MedDRA and UMLS | Licensed. Obtain them from MSSO and the NLM directly. |
| Model weights | Not released. |

What this means in practice: you can read, modify and test the environment, and
you can rebuild it from guidelines you are entitled to hold. You cannot
reproduce the paper's corpus from this repository, and nothing here will hand
you one.

The [project site](https://mims-harvard.github.io/PVAtlas/) follows the same
line. It lists a citation for each guideline in the corpus — title, issuing
organization, region, year, and a link to the publisher's own page — and counts
of what the corpus and the graph contain. It publishes no guideline text, no
section outline, no summary of any document and no sample of the graph, it
carries no publisher logos, and it has no endpoint an agent could query. The
code that produces the corpus is public; the corpus is not.

## Citation

```bibtex
@article{su_pvigil,
  title   = {An AI agent for assessing case safety reports worldwide},
  author  = {Su, Xiaorui and Dai, Michelle and Painter, Jeffery L. and Jin, Ying and Powell, Gregory E. and Ramcharran, Darmendra and Kara, Vijay and Bate, Andrew and Zitnik, Marinka},
  year    = {2026},
  note    = {Preprint. Venue and identifiers to be added on publication.}
}
```

## License

The code in this repository is released under the **MIT License**, Copyright
(c) 2026 Zitnik Lab, Harvard Medical School. The full text is in
[LICENSE](LICENSE). In short: you may use, copy, modify, merge, publish,
distribute, sublicense and sell copies of the software, provided the copyright
notice and the permission notice are included in all copies or substantial
portions of it. The software is provided "as is", without warranty of any kind.

The MIT License covers this source code and nothing else. It grants no rights
to anything the code can reach:

| | |
|---|---|
| Guideline full text, and the indexes built from it | copyright of the issuing organization; not redistributable |
| Case safety reports | private, held under a data use agreement, not distributed here |
| MedDRA | licensed from the MSSO; obtain your own licence |
| UMLS | licensed from the US National Library of Medicine |
| Drug labels, FAERS | public sources, queried live through their own APIs and subject to their terms |
| Model weights | not released |

PVAtlas is research software. It is not a medical device, it has no regulatory
clearance, and it has not been validated for use in drug safety practice.
