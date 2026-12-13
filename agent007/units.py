"""Units of measure.

SAP keeps three codes per unit (seen in the LGM playground, app Display Units of Measure):
  internal code  - stored in the database (crate: KI)
  commercial code - shown to users, depends on logon language (crate: CRT in EN, KI in DE)
  ISO code       - language independent (crate: CR)

Agent 007+ compares units by ISO code and shows the English commercial code.
Customer words like "Kiste", "Kasten", "crate", "Crates" all map to ISO CR.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Unit:
    iso: str
    commercial_en: str
    internal: Optional[str]
    name: str
    verified: bool  # True = seen in the LGM playground, False = assumption to check


UNITS = {
    # verified in the playground: crate KI / CRT / CR, product units PC, EA, PAL, BAG, weight KG
    "CR": Unit("CR", "CRT", "KI", "Crate", True),
    "PCE": Unit("PCE", "PC", "ST", "Piece", False),  # PC seen in LGM; ST/PCE are SAP standard
    "EA": Unit("EA", "EA", "EA", "Each", False),
    "PF": Unit("PF", "PAL", "PAL", "Pallet", False),
    "BG": Unit("BG", "BAG", "BAG", "Bag", False),
    "PU": Unit("PU", "TRY", None, "Tray", False),
    "BX": Unit("BX", "BOX", None, "Box / carton", False),
    "CS": Unit("CS", "CS", None, "Case", False),
    "KGM": Unit("KGM", "KG", "KG", "Kilogram", False),
}

# lower-case customer words -> ISO code
SYNONYMS = {
    "CR": ["crate", "crates", "kiste", "kisten", "kasten", "kästen", "kaesten", "ki", "crt", "cr"],
    "PCE": ["pc", "pcs", "piece", "pieces", "stk", "stk.", "stück", "stueck", "st", "pce"],
    "EA": ["ea", "each"],
    "PF": ["pal", "pallet", "pallets", "palette", "paletten", "pf"],
    "BG": ["bag", "bags", "beutel", "sack", "bg"],
    "PU": ["tray", "trays", "try", "pu"],
    "BX": ["box", "boxes", "karton", "kartons", "carton", "cartons", "bx"],
    "CS": ["case", "cases", "cs"],
    "KGM": ["kg", "kgs", "kilogram", "kilogramm", "kgm"],
}

_LOOKUP = {word: iso for iso, words in SYNONYMS.items() for word in words}


def to_iso(text) -> Optional[str]:
    """Map a customer's unit word to an ISO code, or None if unknown."""
    if text is None:
        return None
    word = str(text).strip().lower().rstrip(".")
    return _LOOKUP.get(word)


def commercial(iso: Optional[str]) -> Optional[str]:
    if iso is None:
        return None
    unit = UNITS.get(iso)
    return unit.commercial_en if unit else iso
