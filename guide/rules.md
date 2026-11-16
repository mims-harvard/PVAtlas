# The rules of each episode

Two rules bound every query. Neither is a search option, and neither is a
parameter the agent chooses: an agent that could widen its own evidence window
is not being evaluated on the task you think it is.

## Region

Pharmacovigilance rules and clinical guidance apply locally. A reviewer in the
United Kingdom follows NICE; one in the United States follows NCCN and FDA
guidance. Each guideline is tagged with one of twelve regions.

When the case states its country, stage one of a guideline query keeps the
guidelines of that region **together with** the ones tagged global, which come
from ICH, CIOMS and WHO. A regional filter therefore never removes the
international standards — it adds the local ones. When the case states no
country, the search covers all guidelines.

The values a query may use come from the index itself, through
`pvatlas.actions.region_inventory`, and the canonicalization is the function
the retriever filters with, imported rather than copied. This matters more than
it sounds: asking for a region that does not exist fails **silently**. The
filter matches nothing, falls back to the global guidelines alone, and the
agent is handed ICH and WHO text while believing it holds the rules of that
country. One hand-written list of 34 region tokens had 27 with no document
behind them and was missing all five WHO tokens.

## Date

Every action is bound by the date of the case. The sources do not share one
date field, so the rule lands on a different date in each, and each answer
says which one it was applied to:

| source | what the cutoff is applied to |
|---|---|
| FAERS | receipt date of the report |
| marketing authorization holder reports | receipt date of the report |
| drug labels | effective date of the label version |
| guidelines | publication year of the guideline |
| MedDRA | nothing: a dictionary at one version, with no per-record date |
| the drug safety and pharmacology graph | nothing: one fixed snapshot |

The last two rows are the honest half of the rule. A cutoff cannot filter a
dictionary, so those answers report it and say that it filtered nothing, which
is better than a silence a reader would take for a gate.

**The agent never sends the date.** It belongs to the episode, so it belongs
to the client: `PVAtlasClient(..., as_of_date=...)` is built once for a case
and puts the date on every request it makes. Nine actions and one place to
forget it is a bad trade; this way there is none. The server reads it off
whichever request carries it, normalizes `2021`, `2021-03` and `2021-03-04`
to one cutoff, and returns `as_of_date`, `date_basis` and `date_gated` on
every answer, so an ungated answer cannot be mistaken for a gated one.

**Where the bound goes in.** For FAERS and drug labels it goes into the query
sent to openFDA — a `receivedate` or `effective_time` range, with the labels
sorted so the version in force on the date of the case comes back rather than
today's. It is not a filter applied to a result fetched without it. DailyMed
serves only the current version of a label and cannot be asked for a past one,
so a gated label query does not use it; an ungated one still does, because its
sections are fuller.

**An undated guideline is kept and counted.** Guidelines are compared by year,
and one whose year was never parsed cannot be judged. Dropping it silently
would remove some of the oldest and most cited standards, so it is returned
and the answer reports how many such records it contains.

**The cache is part of the rule.** A cache keyed without the cutoff will serve
an earlier episode a result retrieved for a later one, and the gate is undone
with no error anywhere. Both caches in the agent's action layer key on it. This
is not hypothetical: a result cache that ignored a rendering change once fed
2.54 million stale entries to both training and evaluation.

**A record that did not exist yet is worse than no record.** An assessment
justified by a label revision published after the case is wrong in the way that
matters least visibly — it reads as well-grounded.
