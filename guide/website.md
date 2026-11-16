# The project site

Five static pages in `docs/`, served by GitHub Pages: Overview, Records,
Actions, Rules and Cite. No build step and no dependencies — open
`docs/index.html`, or serve the folder:

    python3 -m http.server -d docs 8000

To publish it, set the Pages source to the `docs` folder on the default
branch. The same convention as the [PVigil](https://github.com/mims-harvard/PVigil)
repository: `docs/` is the site, `guide/` is the markdown.

## What it is made of

| | |
|---|---|
| `docs/*.html` | one file per page, plain HTML |
| `docs/assets/site.css` | the only stylesheet; every page loads it |

The type, palette and furniture are the PVigil site's, so the two read as one
project: Arial, `#F6F8FA` behind the page, `#1F4E6E` for the project blue,
`#C2607E` for anything that marks a rule, and a 1200px column with a 32px
gutter that becomes 18px on a phone.

Two things are worth knowing before editing:

**A grid track minimum must be `min(Xpx, 100%)`.** A bare `minmax(320px, 1fr)`
cannot shrink below 320px, so on a 320px phone the column was wider than the
page and every card pushed the whole document sideways.

**A wide drawing is drawn twice.** The date timeline on the Rules page has a
version along the page and a version down it, `.wide-only` and `.narrow-only`,
because scaling the wide one to a phone makes its labels unreadable.

## The numbers on the page

Every count comes from the paper's description of the environment. Nothing is
recomputed from an index, so if a count changes, change it here and nowhere
else.

## The one thing the site must keep saying

Every action is bound by the date of the case, and each one says which date of
its own source the bound was applied to — including the two that have no
per-record date at all and can only report that the cutoff filtered nothing.
That claim appears on all four content pages because it is the rule the
environment is built around; if the code changes, the pages change with it.
