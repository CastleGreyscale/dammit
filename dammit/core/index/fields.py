"""Turn raw container metadata into the catalog's descriptive columns.

Each column has an ordered list of sources and takes the first non-empty
one. The orders follow what commercial libraries actually populate:

* bext Description is the field every DAW and Soundminer shows, so it wins
  for ``description``.
* The UCS filename is authoritative for CatID / FXName / CreatorID /
  SourceID when it parses; iXML ``USER.*`` (Soundminer) and ``ASWG.*``
  fields fill in for libraries that don't use UCS names.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from dammit.core.index.metadata import AudioMeta
from dammit.core.index.ucs import UcsTable


@dataclass
class DescriptiveFields:
    description: str = ""
    fx_name: str = ""
    keywords: str = ""
    library: str = ""
    manufacturer: str = ""
    ucs_catid: str = ""
    ucs_category: str = ""
    ucs_subcategory: str = ""
    ucs_source: str = ""        # filename | ixml | ixml-pair | ixml-free | ""
    user_category: str = ""
    creator_id: str = ""
    source_id: str = ""


def _first(*vals: str | None) -> str:
    for v in vals:
        if v and v.strip():
            return v.strip()
    return ""


def derive_fields(meta: AudioMeta, filename: str, ucs: UcsTable) -> DescriptiveFields:
    ix = meta.ixml
    tags = meta.tags
    out = DescriptiveFields()

    parsed = ucs.parse_filename(filename)

    # --- UCS category -----------------------------------------------------
    cat = None
    if parsed:
        cat = ucs.lookup(parsed.catid)
        out.ucs_source = "filename"
    if cat is None:
        cat = ucs.lookup(_first(ix.get("USER.CATID"), ix.get("ASWG.CATID")))
        if cat:
            out.ucs_source = "ixml"
    if cat is None:
        cat = ucs.lookup_pair(
            _first(ix.get("USER.CATEGORY"), ix.get("ASWG.CATEGORY")),
            _first(ix.get("USER.SUBCATEGORY"), ix.get("ASWG.SUBCATEGORY")),
        )
        if cat:
            out.ucs_source = "ixml-pair"
    if cat:
        out.ucs_catid = cat.catid
        out.ucs_category = cat.category
        out.ucs_subcategory = cat.subcategory
    else:
        # Free-text category from a non-UCS library: keep it for search and the
        # tree, but leave catid empty so it never pretends to be UCS.
        free_cat = _first(ix.get("USER.CATEGORY"), ix.get("ASWG.CATEGORY"), tags.get("genre"))
        if free_cat:
            out.ucs_category = free_cat.upper()
            out.ucs_subcategory = _first(
                ix.get("USER.SUBCATEGORY"), ix.get("ASWG.SUBCATEGORY")
            ).upper()
            out.ucs_source = "ixml-free"

    # --- Naming blocks ----------------------------------------------------
    out.fx_name = _first(
        parsed.fx_name if parsed else None,
        ix.get("USER.FXNAME"), ix.get("ASWG.FXNAME"),
        tags.get("title"),
        Path(filename).stem,
    )
    out.user_category = _first(
        parsed.user_category if parsed else None,
        ix.get("USER.USERCATEGORY"), ix.get("ASWG.USERCATEGORY"),
    )
    out.creator_id = _first(
        parsed.creator_id if parsed else None,
        ix.get("USER.CREATORID"), ix.get("ASWG.CREATORID"),
    )
    out.source_id = _first(
        parsed.source_id if parsed else None,
        ix.get("USER.SOURCEID"), ix.get("ASWG.SOURCEID"),
    )

    # --- Descriptive text -------------------------------------------------
    out.description = _first(
        meta.description,
        ix.get("USER.DESCRIPTION"), ix.get("ASWG.NOTES"), ix.get("NOTE"),
        tags.get("comment"), tags.get("description"), tags.get("subject"),
    )
    out.keywords = _first(ix.get("USER.KEYWORDS"), ix.get("ASWG.KEYWORDS"), tags.get("keywords"))
    out.library = _first(
        ix.get("USER.LIBRARY"), ix.get("ASWG.LIBRARY"),
        tags.get("product"), tags.get("album"),
        out.source_id,
    )
    out.manufacturer = _first(
        ix.get("USER.MANUFACTURER"), ix.get("ASWG.MANUFACTURER"), ix.get("USER.PUBLISHER"),
        meta.originator, tags.get("artist"),
    )
    return out
