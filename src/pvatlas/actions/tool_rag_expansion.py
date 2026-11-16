"""Expansion terms for the tool documents.

These are written from what each tool DOES, never from evaluation errors. A
term added because it fixes a specific benchmark item is overfitting to that
benchmark, and the gain it shows is not a gain.

Why they are needed: plain idf token overlap matches words. A real query reads
"the EU rule for how fast a serious unexpected reaction must be reported",
which contains no word like "region", so the region-aware guideline tool never
ranks -- while "reaction" lands on the drug label tool. The expansion adds the
domain's own vocabulary (jurisdictions, organizations, concept words) to each
tool document.
"""
# The jurisdiction tokens are aligned with what the corpus actually holds.
# This list used to name countries with no guideline behind them at all, so
# reaching the tool retrieved nothing. These are the canonical tokens that do
# have documents, plus the common spoken and organizational aliases.
_JURIS = ("australia canada china eu global japan kenya uk us who afro who amro who emro who searo who wpro europe european britain united kingdom united states america americas japan japanese chinese australian kenyan who afro amro emro searo wpro ema fda mhra pmda nmpa tga nice cioms ich uspstf kdigo jurisdiction country national regional local authority agency competent member state")
_GUIDE = ("guideline guidance regulation regulatory requirement rule obligation deadline timeline "
          "timeframe day days calendar clock submit submission reportable expedited periodic "
          "threshold criterion criteria must shall required within")
_GLOBAL = "ich cioms who international global harmonised harmonized e2a e2b e2d m1 e2c psur"
_LABEL = "label labeling labelling prescribing information package insert spl monograph datasheet"

EXPANSION = {
 "list_guideline_regions": f"{_JURIS} which regions available coverage inventory list enumerate",
 "search_pv_guideline_in_region": f"{_JURIS} {_GUIDE} pharmacovigilance safety reporting",
 "search_pv_guideline_global_only": f"{_GLOBAL} {_GUIDE} pharmacovigilance harmonised standard",
 "search_pv_guideline_by_organization": f"{_JURIS} {_GLOBAL} {_GUIDE} organization issuer publisher body",
 "find_guideline_documents": f"{_GUIDE} document title which document source citation locate",
 "search_sections_in_guideline_documents": f"{_GUIDE} section clause paragraph article annex within document",
 "search_pv_guideline_multi_query": f"{_GUIDE} several aspects multiple questions broad sweep",
 "search_clinical_guideline_in_region": (f"{_JURIS} clinical treatment management therapy dosing "
     "practice recommendation standard of care nice esc aha"),
 "search_pv_guideline_for_task": f"{_GUIDE} authoritative rule decision criteria how to classify grade",
 "get_label_boxed_warning": f"{_LABEL} boxed black box most serious warning framed prominent",
 "get_label_adverse_reactions": (f"{_LABEL} adverse reaction event undesirable side effect listed "
     "labelled labeled expected unexpected known documented expectedness frequency incidence"),
 "get_label_warnings_and_precautions": f"{_LABEL} warning precaution caution monitor risk advise",
 "get_label_contraindications": f"{_LABEL} contraindicated must not avoid prohibited forbidden",
 "get_label_drug_interactions": (f"{_LABEL} interaction concomitant coadministration co-administration "
     "combination together with concurrent ddi affect increase decrease exposure"),
 "get_label_indications_and_usage": f"{_LABEL} indication indicated approved use treat therapy licensed",
 "get_label_clinical_pharmacology": (f"{_LABEL} pharmacokinetics pharmacodynamics metabolism cyp "
     "clearance half-life absorption distribution excretion enzyme transporter mechanism of action"),
 "get_label_use_in_specific_populations": (f"{_LABEL} special population renal hepatic impairment "
     "pregnancy lactation pediatric geriatric elderly children subgroup"),
 "get_label_pregnancy": f"{_LABEL} pregnancy pregnant lactation nursing breastfeeding fetal teratogenic birth",
 "get_label_description": f"{_LABEL} description chemical structure composition formulation excipient ingredient",
 "get_label_pediatric_use": f"{_LABEL} pediatric paediatric children child infant neonate adolescent age",
 "get_label_clinical_studies": f"{_LABEL} clinical trial study efficacy endpoint randomized evidence result",
 "get_label_geriatric_use": f"{_LABEL} geriatric elderly older age aged senior",
 "get_label_overdosage": f"{_LABEL} overdose overdosage toxicity poisoning excessive dose antidote",
 "get_label_warnings": f"{_LABEL} warning caution risk older format combined section",
 "find_mechanism_path_between": ("mechanism pathway biologically plausible plausibility how could "
     "cause link connect route target enzyme receptor transporter pharmacological rationale"),
 "get_mechanism_subgraph_for_terms": "mechanism neighbourhood context around terms subgraph related entities",
 "check_mechanism_coherence": "mechanism coherent consistent contradict direction support refute verify claim",
 "resolve_terms_to_kg_nodes": "resolve map normalise identifier node concept ground terms to graph",
 "find_kg_entity_by_name": "entity lookup by name identifier normalise which node concept id",
 "find_kg_entity_by_cui": "cui umls concept unique identifier lookup code",
 "get_faers_signal_for_drug_event": ("faers reporting database disproportionality prr ror ebgm signal "
     "case count reported how often statistic quantitative frequency spontaneous"),
 "get_faers_profile_for_drug": ("faers reporting profile pattern most reported top events demographics "
     "spontaneous database overview distribution"),
 "lookup_meddra_term": ("meddra coding code verbatim term llt pt hlt hlgt soc preferred term lowest level "
     "system organ class hierarchy terminology synonym map classify recode"),
 "get_label_dosage_and_administration": (_LABEL + " dose dosage administration route regimen titration "
     "mg daily frequency schedule maximum recommended adjustment renal hepatic how much given "
     "medication error wrong dose"),
 "get_label_nonclinical_toxicology": (_LABEL + " nonclinical preclinical animal toxicology carcinogenesis "
     "mutagenesis fertility target organ rodent plausibility mechanism"),
 "resolve_drug_name": ("drug name brand trade generic inn usan synonym alias mismatch not found unknown "
     "spelling different name same drug active ingredient combination product what is called"),
 "Tool_RAG": "",
}

# Sibling closure. Splitting a tool into fine-grained variants has a side
# effect: the variants push each other down the ranking. Two measured drops,
# 79 to 70 and 85 to 53, came from exactly that -- though note what the "gold"
# was there: whatever the older nine-tool configuration chose, which is not
# the same as the right answer. That configuration had one guideline endpoint
# and one graph endpoint, so every call was attributed to those two coarse
# tools; with a region filter available, the region-aware tool is often the
# better choice.
#
# Still, showing the model only ten of them makes a missing family member a
# real risk. A hit on any member of a family brings that family's core member
# along, and the model chooses within the family itself.
SIBLINGS = {
 "guideline_pv": ["search_pv_guideline_in_region", "search_pv_guideline_global_only",
                  "search_pv_guideline_by_organization"],
 "kg_mech":      ["find_mechanism_path_between", "get_mechanism_subgraph_for_terms"],
 "faers":        ["get_faers_signal_for_drug_event", "get_faers_profile_for_drug"],
 "warnings":     ["get_label_warnings_and_precautions", "get_label_boxed_warning"],
 "populations":  ["get_label_use_in_specific_populations"],
}
_MEMBER2FAM = {}
for _f, _ms in SIBLINGS.items():
    for _m in _ms: _MEMBER2FAM.setdefault(_m, []).append(_f)
# A non-core member of a family triggers its family too.
_TRIGGERS = {
 "guideline_pv": ["search_pv_guideline_for_task", "search_pv_guideline_multi_query",
                  "find_guideline_documents", "search_sections_in_guideline_documents",
                  "list_guideline_regions"],
 "kg_mech":      ["check_mechanism_coherence", "resolve_terms_to_kg_nodes",
                  "find_kg_entity_by_name", "find_kg_entity_by_cui"],
 "populations":  ["get_label_pregnancy", "get_label_pediatric_use", "get_label_geriatric_use"],
}
for _f, _ms in _TRIGGERS.items():
    for _m in _ms: _MEMBER2FAM.setdefault(_m, []).append(_f)

def sibling_closure(picked, all_names, top_n_trigger=3):
    """Pull the core members of the families of the first top_n_trigger picks
    to the front of the list."""
    add = []
    for n in picked[:top_n_trigger]:
        for fam in _MEMBER2FAM.get(n, []):
            for m in SIBLINGS.get(fam, []):
                if m in all_names and m not in picked and m not in add: add.append(m)
    return add
