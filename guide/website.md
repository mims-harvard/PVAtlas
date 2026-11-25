# The project site

`docs/` is a static site, served by GitHub Pages: open `docs/index.html`, or

    python3 -m http.server -d docs 8000

To publish it, set the Pages source to the `docs` folder on the default branch.
Same convention as the [PVigil](https://github.com/mims-harvard/PVigil)
repository: `docs/` is the site, `guide/` is the markdown.

## The rule the site is built around

**The code that processes guidelines is published. The processed guidelines
are not.** Everything else here follows from that one line, and it is what
makes the site safe without a per-organization licence argument:

| | |
|---|---|
| published | a citation per guideline — title, issuing organization, region, year, and a link to the publisher's own page — plus counts of what the corpus and the graph contain |
| not published | section text, section outlines, our summaries, the sampled subgraph, publisher logos, and one publisher's records entirely |

A complete heading list is a reconstructed table of contents of the original
document, and that is the real exposure — not body text, of which the corpus
files hold none. Our descriptions are derivative works of text that is not
ours. The site no longer reads a sampled subgraph at all; the graph block is
counted off the graph itself. The sample used to be the easiest thing to miss: it carries guideline
titles, our summaries and parent section titles inside its node attributes, so
the site draws the graph's **schema** instead, from type counts alone.

Counting a document is not redistributing it, so the overview reports the
corpus as measured (4,078 guidelines, 19 organizations) while the catalogue
lists fewer (3,984, 18). Both numbers are in `docs/data/stats.json` under
`corpus_as_measured` and `catalog`, so a later reader cannot quietly reconcile
one to the other.

There is no action console and no chat on this site, and no endpoint for one
to call. The environment's query actions run from the repository, against a
retriever you host yourself.

## Rebuilding the data

```bash
python3 scripts/build_site_data.py \
    --records      /path/to/guideline_full.json \
    --graph_counts /path/to/graph_counts.json \
    --out          docs/data
```

The inputs are private and stay private; only `catalog.json` and `stats.json`
are written. The script is a filter with assertions, not a copier: it checks
the rows it is about to write for a field outside its whitelist, for any trace
of the withheld publisher by label **or by source host**, for UMLS CUIs, for
MedDRA identifiers and for titles long enough to be prose, and it writes
nothing at all if any check fails.

## What it is made of

| | |
|---|---|
| `docs/index.html` | all seven tabs |
| `docs/assets/app.js` | tab routing, charts, the schema graph, the catalogue |
| `docs/assets/style.css` | the design system: white, crisp type, coloured accents |
| `docs/data/*.json` | built by `scripts/build_site_data.py` |

ECharts and Fuse.js load from a CDN; nothing else does.

**There is no graph view, and that is deliberate.** An earlier draft drew the
graph's schema, and it made PVAtlas read as a knowledge graph. It is not one:
the graph is one of six kinds of record, and what the site has to convey is
the environment — what an agent may observe, what it may do, what bounds it,
and how its claims are checked. The graph's node counts appear on the Records
tab, where they belong.

**Keep the site free of advertising and paywalls.** Several of the sources the
corpus is built from carry non-commercial terms, and that condition binds the
site as a whole rather than any one record.
