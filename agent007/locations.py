"""Turn the many ways people write a shelf place into aisle / level / slot.

Examples handled:
  "Aisle A, Shelf 3, Slot 7"     "aisle b shelf 1 slot 1"     "Aisel D, Shelf 1, Slot 10" (typo)
  "A3/8"   "C2/1"   "B-2-4"   "Regal C - Ebene 1 - Fach 3"   "Kühlraum K1, Fach 2"
  "Aisle D, Shelf 4, Slot 1 (overflow)"   "Floor area E"

In SAP LGM a bin location is aisle / stack / level. The customer's "slot" (position along the
shelf) becomes the LGM stack; the customer's "shelf"/"level" (height) becomes the LGM level.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import List, Optional

AISLE_WORDS = ["aisle", "regal", "gang", "rack", "row"]
COLD_WORDS = ["kühlraum", "kuehlraum", "cold room", "coldroom", "chiller", "kühlzelle"]
LEVEL_WORDS = ["shelf", "level", "ebene", "boden"]
SLOT_WORDS = ["slot", "fach", "position", "pos", "bin", "stack"]
FLOOR_WORDS = ["floor", "floor area", "bodenfläche", "boden fläche", "block", "freifläche"]


@dataclass
class Location:
    raw: str
    kind: str = "unparsed"  # bin | floor | unparsed
    aisle: Optional[str] = None
    level: Optional[str] = None
    slot: Optional[str] = None
    zone_hint: Optional[str] = None  # e.g. "chilled" when written as cold room
    notes: List[str] = field(default_factory=list)


def _fuzzy(word: str, choices: List[str], cutoff: float = 0.8) -> Optional[str]:
    w = word.lower()
    if w in choices:
        return w
    hit = difflib.get_close_matches(w, choices, n=1, cutoff=cutoff)
    return hit[0] if hit else None


_COMPACT = [
    # A3/8, C2/1, K1 3/2 -> aisle letters (+ optional digit if separated), level, slot
    re.compile(r"^(?P<aisle>[A-Za-z]{1,2})\s*(?P<level>\d{1,2})\s*/\s*(?P<slot>\d{1,3})$"),
    # B-2-4, A.3.7, A 3 7
    re.compile(r"^(?P<aisle>[A-Za-z]{1,2}\d?)\s*[-./ ]\s*(?P<level>\d{1,2})\s*[-./ ]\s*(?P<slot>\d{1,3})$"),
]


def parse_location(text) -> Location:
    raw = "" if text is None else str(text).strip()
    loc = Location(raw=raw)
    if not raw:
        loc.notes.append("no location given")
        return loc

    s = raw
    paren = re.search(r"\(([^)]*)\)", s)
    if paren:
        loc.notes.append(f"remark in location: '{paren.group(1).strip()}'")
        s = (s[:paren.start()] + s[paren.end():]).strip()

    for rx in _COMPACT:
        m = rx.match(s)
        if m:
            loc.kind = "bin"
            loc.aisle, loc.level, loc.slot = m.group("aisle").upper(), m.group("level"), m.group("slot")
            loc.notes.append(f"short form '{raw}' read as aisle {loc.aisle}, level {loc.level}, slot {loc.slot}")
            return loc

    lowered = s.lower()
    for fw in sorted(FLOOR_WORDS, key=len, reverse=True):
        if lowered.startswith(fw):
            loc.kind = "floor"
            rest = s[len(fw):].strip(" :-,")
            loc.aisle = rest.upper() or None
            loc.notes.append("floor storage, no shelf or slot")
            return loc

    # keyword segments: "Aisle A", "Shelf 3", "Kühlraum K1", "Fach 2" ...
    # words keep trailing digits, so "K1" stays one token
    tokens = re.findall(r"[A-Za-zÄÖÜäöüß]+\d*|\d+", s)
    i = 0
    found_any = False
    while i < len(tokens):
        word = tokens[i]
        value = tokens[i + 1] if i + 1 < len(tokens) else None
        two = (word + " " + value).lower() if value else None
        if two and two in COLD_WORDS and i + 2 < len(tokens):
            loc.aisle, loc.zone_hint = tokens[i + 2].upper(), "chilled"
            found_any = True
            i += 3
            continue
        kw = _fuzzy(word, AISLE_WORDS + COLD_WORDS + LEVEL_WORDS + SLOT_WORDS)
        if kw and value is not None:
            if kw != word.lower():
                loc.notes.append(f"read '{word}' as '{kw}'")
            if kw in AISLE_WORDS:
                loc.aisle = value.upper()
            elif kw in COLD_WORDS:
                loc.aisle, loc.zone_hint = value.upper(), "chilled"
            elif kw in LEVEL_WORDS:
                loc.level = value
            elif kw in SLOT_WORDS:
                loc.slot = value
            found_any = True
            i += 2
            continue
        i += 1

    if not found_any:
        loc.notes.append(f"could not read location '{raw}'")
        return loc
    loc.kind = "bin"
    for part, name in ((loc.aisle, "aisle"), (loc.level, "level"), (loc.slot, "slot")):
        if part is None:
            loc.notes.append(f"{name} missing in '{raw}'")
    return loc


def format_bin(pattern: str, aisle: Optional[str], level: Optional[str], slot: Optional[str]) -> Optional[str]:
    """Apply a naming rule like '{aisle}-{level:2}-{slot:2}'. Returns None if a part is missing."""
    if aisle is None or level is None or slot is None:
        return None

    def pad(value: str, width: Optional[str]) -> str:
        value = str(value)
        if width and value.isdigit():
            return value.zfill(int(width))
        return value

    def repl(m):
        name, width = m.group(1), m.group(2)
        return pad({"aisle": aisle, "level": level, "slot": slot}[name], width)

    name = re.sub(r"\{(aisle|level|slot)(?::(\d+))?\}", repl, pattern)
    return name.upper()


BIN_NAME_RULE = re.compile(r"^[A-Z0-9_\-]{1,40}$")  # from the LGM storage bin template
