# The records

What the environment holds, where it comes from, and what may be published.

## Guidelines

4,078 guidelines from 19 international, regional and national organizations,
parsed into 299,850 sections, of which 146,956 are marked useful for
pharmacovigilance. Each guideline is tagged with the region where it applies.

Seven regulators have their own guidelines: the United States, the European
Union, the United Kingdom, Japan, Australia, China and Kenya. Guidelines from
ICH, CIOMS and WHO are tagged global and are kept for every case, whatever the
country of the report.

**Not publishable.** The text of a guideline is copyrighted by the body that
issued it. This repository publishes the pipeline that turns a guideline into
a searchable section tree, and no guideline text, no section and no index built
from one.

## Drug labels

The reference safety information of a drug is its prescribing information, and
it is what decides whether a reaction is expected.

| source | what it gives |
|---|---|
| openFDA | the Structured Product Labeling approved by the FDA |
| DailyMed | the original SPL files, where the openFDA record is incomplete |
| EMA | summaries of product characteristics for products authorized centrally |

Both United States sources are queried live during an episode, so a label
revision is available as soon as it is published — and bounded by the date of
the case, so a revision later than the case is not returned.

Drug names are normalized to one ingredient through RxNav and RxNorm before
any lookup, since a case may name a brand, a salt form or a non-English
spelling.

## Case safety reports

FAERS is queried live through the openFDA API: about 28 million reports
received since 2004. A query returns the four counts needed for
disproportionality analysis — N, n_drug, n_AE and n_drug,AE — from which PRR,
ROR and IC follow.

The second source is the safety database of one marketing authorization
holder, about 4.5 million reports received between 2000 and 2022, which records
far more about each case than the public sources: the history and
characteristics of the patient, the concomitant and suspected drugs, the
description of each event, the outcomes at follow-up and the reporter's
narrative.

**Not publishable.** That database is private and was handled under the
de-identification and security terms of a data use agreement. Nothing derived
from it is in this repository.

## MedDRA

Reached through UMLS, which carries MedDRA under the source code MDR: 26,641
preferred terms, 79,661 lowest level terms, 1,738 high level terms, 337 high
level group terms, 27 system organ classes and 230 standardised queries, with
the full chain from each preferred term upward and the siblings under each
high level term.

Those are counts of terms and not of codes. MedDRA gives each term one code
and reuses a code at more than one level, so the six levels hold 108,634 terms
but 81,993 distinct codes; with the further UMLS term type the environment
holds 91,317 distinct MedDRA codes. That last number is the one to report.

**Not publishable.** MedDRA and UMLS are licensed. Obtain them from MSSO and
the NLM directly.

## Drug safety associations and pharmacology

Both come from a curated biomedical knowledge graph that combines DrugBank, the
EMA, the Gene Ontology, the Human Phenotype Ontology and KEGG, with entities
normalized to standard identifiers.

The safety associations are 68,853 drug-disease, 10,918 drug-phenotype and
1,176,039 drug-drug, which is 1,255,810 over 11,436 drugs, 2,103 diseases and
501 phenotypes. The pharmacology links each drug to its targets, the proteins
those interact with, and the processes, functions, pathways, tissues, organs,
diseases and phenotypes they take part in, covering 13,116 drugs.

Together these form the graph part of the environment.
