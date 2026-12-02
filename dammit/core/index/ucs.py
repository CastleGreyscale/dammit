"""Universal Category System (UCS) table and filename parsing.

UCS v8.2.1 (the final version: 82 categories, 753 subcategories) ships as
``resources/ucs/ucs_v8_2_1.csv`` with columns Category, SubCategory, CatID,
CatShort, Explanation, Synonyms.

UCS file naming::

    CatID[-UserCategory]_FXName_CreatorID_SourceID[_UserData].ext
    e.g.  DOORWood_Heavy Oak Slam Close_B00M_DOORS.wav

A filename only counts as UCS-named when its first block is a CatID that
exists in the table, so "Door_Slam_01.wav" is not mis-read as CatID "Door".
"""

from __future__ import annotations

import csv
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dammit.paths import UCS_CSV


@dataclass(frozen=True)
class UcsCategory:
    category: str
    subcategory: str
    catid: str
    catshort: str
    explanation: str
    synonyms: tuple[str, ...]


@dataclass
class UcsName:
    catid: str
    user_category: str = ""
    fx_name: str = ""
    creator_id: str = ""
    source_id: str = ""
    user_data: str = ""


class UcsTable:
    def __init__(self, rows: list[UcsCategory]):
        self.rows = rows
        self.by_catid = {r.catid: r for r in rows}
        self._by_catid_ci = {r.catid.lower(): r for r in rows}
        self._by_pair = {(r.category.upper(), r.subcategory.upper()): r for r in rows}

    @classmethod
    def load(cls, path: Path | str = UCS_CSV) -> UcsTable:
        rows: list[UcsCategory] = []
        with open(path, encoding="utf-8-sig", newline="") as f:
            for rec in csv.DictReader(f):
                catid = (rec.get("CatID") or "").strip()
                if not catid:
                    continue
                syn = tuple(s.strip() for s in (rec.get("Synonyms") or "").split(",") if s.strip())
                rows.append(UcsCategory(
                    category=(rec.get("Category") or "").strip(),
                    subcategory=(rec.get("SubCategory") or "").strip(),
                    catid=catid,
                    catshort=(rec.get("CatShort") or "").strip(),
                    explanation=(rec.get("Explanation") or "").strip(),
                    synonyms=syn,
                ))
        return cls(rows)

    def lookup(self, catid: str | None) -> UcsCategory | None:
        if not catid:
            return None
        catid = catid.strip()
        return self.by_catid.get(catid) or self._by_catid_ci.get(catid.lower())

    def lookup_pair(self, category: str | None, subcategory: str | None) -> UcsCategory | None:
        if not category or not subcategory:
            return None
        return self._by_pair.get((category.strip().upper(), subcategory.strip().upper()))

    def categories(self) -> dict[str, list[UcsCategory]]:
        out: dict[str, list[UcsCategory]] = {}
        for r in self.rows:
            out.setdefault(r.category, []).append(r)
        return out

    def parse_filename(self, name: str) -> UcsName | None:
        """Parse a UCS-style filename (with or without extension, or a full path)."""
        stem = Path(name).stem
        blocks = stem.split("_")
        if not blocks:
            return None
        head = blocks[0]
        catid_part, _, user_cat = head.partition("-")
        cat = self.lookup(catid_part)
        if cat is None:
            return None
        out = UcsName(catid=cat.catid, user_category=user_cat.strip())
        rest = blocks[1:]
        if rest:
            out.fx_name = rest[0].strip()
        if len(rest) >= 2:
            out.creator_id = rest[1].strip()
        if len(rest) >= 3:
            out.source_id = rest[2].strip()
        if len(rest) >= 4:
            out.user_data = "_".join(rest[3:]).strip()
        return out


_table: UcsTable | None = None
_table_lock = threading.Lock()


def get_table() -> UcsTable:
    global _table
    with _table_lock:
        if _table is None:
            _table = UcsTable.load()
        return _table


@lru_cache(maxsize=1)
def category_text_prompts() -> tuple[tuple[str, str], ...]:
    """(catid, prompt) pairs for CLAP zero-shot category guesses (used by M3)."""
    t = get_table()
    return tuple((r.catid, f"{r.category.lower()} {r.subcategory.lower()}: {r.explanation}")
                 for r in t.rows)
