"""PVAtlas: the environment an agent assesses case safety reports in.

Four parts, in the order they matter:

    pvatlas.guidelines  turning guideline PDFs into a searchable section tree
    pvatlas.retrieval   two-stage search, hybrid and reranked, over that tree
    pvatlas.graph       the drug safety and pharmacology graph
    pvatlas.actions     the rules that sit in front of the nine query actions
    pvatlas.server      the HTTP service an agent talks to
    pvatlas.client      a thin client for it

Two rules constrain every query and are not search options: the region of the
case selects which guidelines are searched, and the date of the case bounds
what any dated record may return.

No data ships with this package. The case corpus is private, MedDRA and UMLS
are licensed, and guideline full text is copyrighted. What is here is how the
environment is built and served.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
