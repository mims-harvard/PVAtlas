"""Work out which assessment activity a task is, from the task text alone.

The patterns are standard PV terminology. Nothing here reads a label, a task
id or a correct answer: the activity has to be recoverable from what the model
itself can see, or it cannot be used at inference. Labels are for scoring this
module, not for feeding it.

Three things a shorter pattern table gets wrong:

  * one `signal` pattern swallows signal detection, signal validation and
    signal prioritization, three separate activities that together are over a
    quarter of the tasks, and a prefix match cannot tell them apart. The three
    must be separated first.
  * the classification of adverse drug reactions, the second largest activity,
    had no pattern at all.
  * short names here against long names in the rule tables meant two naming
    schemes that did not line up.

Output is the long activity name, matching the keys of the rule tables, or
None when nothing matches. Order matters: specific patterns come before
general ones, the dict is ordered, and the first match wins.
"""
import re
from typing import Optional

_P = [
 # The three signal activities. They must be separated first, or a general
 # signal pattern swallows all three.
 ("signal_prioritization", r"prioriti[sz]|priority tier|priorit\w+\s+(?:tier|level|categor)|"
                           r"triage|de-?prioriti[sz]|routine\s+(?:signal|handling)|"
                           r"which priority|assign\w*\s+priority"),
 ("signal_validation",     r"signal validat|validat\w+\s+(?:the\s+)?signal|refut\w+\s+the\s+signal|"
                           r"signal management.*validat|is\s+this\s+a\s+validated\s+signal"),
 ("signal_detection",      r"signal detect|disproportionalit|\bPRR\b|\bROR\b|\bEBGM\b|\bIC0?25\b|"
                           r"reporting odds ratio|proportional reporting|statistical\s+signal"),
 # Classification of adverse drug reactions (Rawlins-Thompson)
 ("adr_type_classification", r"\btype\s+[abcdef]\b|rawlins|adr type|type of (?:adverse )?reaction|"
                             r"classify.*(?:adverse )?reaction|augmented\b.*bizarre|"
                             r"idiosyncratic|dose-?(?:in)?dependent.*(?:predictab|reaction)|"
                             r"pharmacolog\w+ predictab"),
 ("dili_assessment",       r"\bRUCAM\b|drug.?induced liver|\bDILI\b|hepatotox|hepatocellular|"
                           r"cholestatic|liver injury|Hy'?s law|\bALT\b.*\bULN\b|\bR\s*(?:value|ratio)\b"),
 ("causality_assessment",  r"causalit|causal\s+(?:relationship|assessment|attribut)|WHO.?UMC|naranjo|"
                           r"dechallenge|rechallenge|certain.*probable.*possible|"
                           r"attribut\w+\s+(?:the\s+)?(?:event|reaction)\s+to"),
 ("expectedness_assessment", r"expectedness|unexpected|unlisted|listedness|"
                             r"reference safety information|\bRSI\b|\bSmPC\b|"
                             r"already (?:in|on) the label|labell?ed\s+(?:reaction|event)\b"),
 ("seriousness_assessment", r"seriousness|serious\s+(?:adverse|criteri|or\s+non)|non-?serious|"
                            r"life.?threatening|hospitali[sz]ation|persistent.*disabilit|"
                            r"congenital anomal|medically important"),
 ("expedited_reporting",   r"expedited|15.?(?:day|calendar)|7.?(?:day|calendar)|reporting (?:timeline|deadline|clock)|"
                           r"clock\s+start|day\s+zero|submission deadline|within\s+\d+\s+(?:calendar\s+)?days"),
 ("meddra_coding",         r"meddra|preferred term|\bPT\b\s+(?:level|term)|system organ class|\bSOC\b|"
                           r"\bHLGT\b|\bHLT\b|\bLLT\b|term selection|code\s+(?:this|the)\s+(?:event|reaction)"),
 ("case_validity",         r"\bICSR\b|minimum criteria|valid\w*\s+(?:case|report)|case validity|"
                           r"identifiable (?:patient|reporter)|four\s+(?:minimum\s+)?element"),
 ("pregnancy_safety",      r"pregnan|teratogen|trimester|lactation|breast.?feed|fetal|foetal|"
                           r"in utero|congenital malformation"),
 ("pediatric_assessment",  r"p(?:a)?ediatric|neonat|infant|child(?:ren)?\b|adolescen|\bage\s*<\s*1[78]"),
 ("drug_interaction_assessment", r"interaction|concomitant|co-?administ|\bDDI\b|"
                                 r"\bCYP\d[A-Z]\d?\b|inhibitor.*substrate|induc\w+.*metabolis"),
 ("confounding_analysis",  r"confound|alternative (?:cause|explanation|aetiolog|etiolog)|"
                           r"comorbid\w*\s+(?:explain|account)|underlying disease.*(?:cause|explain)"),
 ("benefit_risk_assessment", r"benefit.?risk|favourable.*unfavourable|favorable.*unfavorable|"
                             r"\bRMP\b|\bREMS\b|risk minimi[sz]ation"),
 ("risk_characterization", r"risk characteri[sz]|important identified risk|important potential risk|"
                           r"missing information"),
 ("followup_assessment",   r"follow.?up|further information (?:is |should )?(?:be )?(?:required|requested)|"
                           r"query the reporter|additional information.*request"),
 ("case_narrative",        r"narrativ|case description|summarise the case|summarize the case"),
 ("emerging_risk",         r"emerging (?:risk|safety)|new safety (?:concern|issue)|"
                           r"early warning|newly identified risk"),
 ("medication_error",      r"medication error|\bNCC ?MERP\b|prescribing error|dispensing error|"
                           r"wrong (?:dose|drug|route)|administration error"),
]
_C = [(t, re.compile(p, re.I)) for t, p in _P]

def detect_task_type(question: str, query: str = "") -> Optional[str]:
    """The long activity name, matching the rule tables, or None."""
    s = f"{question} {query}"
    for t, pat in _C:
        if pat.search(s):
            return t
    return None
