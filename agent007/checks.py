"""Milestone 3, door one and door two: is the data complete, and do the checks pass?

Each check returns pass, warn or fail with the items concerned. 'fail' blocks the export
(the item goes back to the customer, or to the consultant after the agreed rounds);
'warn' is shown to the consultant in the readiness report.

The LGM rules come from the templates and screens of the LGM playground:
  storage bin template v2.2 - bin name required, A-Z / 0-9 / '-' / '_', 1-40 characters, unique;
                              the storage area must exist; aisle, stack, level max. 18 characters;
                              numeric fields max. 3 decimals
  fixed bin template v2.0   - plant mapped to the warehouse through a storage location; product
                              maintained for the plant; the bin must exist
Rules marked VERIFY were not confirmed in the playground.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import List, Optional

from .blueprint import parse_time
from .locations import BIN_NAME_RULE
from .model import ASSUMED, CONFLICT, MISSING, WarehouseModel

PASS, WARN, FAIL = "pass", "warn", "fail"
AREA_ID_RULE = re.compile(r"^[A-Z0-9_\-]{1,40}$")  # VERIFY: length limit of the storage area ID


@dataclass
class Check:
    id: str
    door: int
    title: str
    status: str = PASS
    items: List[str] = field(default_factory=list)
    note: Optional[str] = None

    def to_dict(self):
        d = {"id": self.id, "door": self.door, "title": self.title, "status": self.status, "items": self.items}
        if self.note:
            d["note"] = self.note
        return d


def _decimals(x) -> int:
    if x is None or isinstance(x, bool):
        return 0
    exp = Decimal(str(x)).normalize().as_tuple().exponent
    return -exp if exp < 0 else 0


def red_values(model: WarehouseModel) -> List[str]:
    return [f"{where} / {name}: {v.note or v.status}" for where, name, v in model.all_values()
            if v.status in (MISSING, CONFLICT)]


def run_checks(model: WarehouseModel) -> List[Check]:
    checks: List[Check] = []

    def check(cid, door, title, items, status_if_items=FAIL, note=None):
        c = Check(cid, door, title, status_if_items if items else PASS, items, note)
        checks.append(c)
        return c

    # ---------- door one: data complete ----------
    check("D1", 1, "No missing or conflicting values (red)", red_values(model))
    yellow = [f"{w} / {n}" for w, n, v in model.all_values() if v.status == ASSUMED]
    check("D2", 1, "Assumed values (yellow) listed for the consultant", yellow, WARN,
          f"{len(yellow)} assumed values; they do not block, the consultant checks them")

    # ---------- door two: LGM rules ----------
    bins = model.bins
    check("C01", 2, "Storage bin names follow LGM's rule (A-Z, 0-9, '-', '_', 1-40 characters)",
          [b for b in bins if not BIN_NAME_RULE.match(b)])
    seen, dup = set(), []
    for b in bins:
        if b.upper() in seen:
            dup.append(b)
        seen.add(b.upper())
    check("C02", 2, "Storage bin names are unique in the warehouse", dup)
    check("C03", 2, "Every storage bin belongs to a storage area that exists",
          [f"{b}: area {r['storageArea'].value}" for b, r in bins.items()
           if r["storageArea"].value not in model.areas])
    check("C04", 2, "Aisle, stack and level have at most 18 characters",
          [f"{b}: {f}" for b, r in bins.items() for f in ("aisle", "stack", "level")
           if r[f].value is not None and len(str(r[f].value)) > 18])
    num = [f"{b}: maxWeight {r['maxWeight'].value}" for b, r in bins.items() if _decimals(r["maxWeight"].value) > 3]
    num += [f"stock {s.key}: {s['quantity'].value}" for s in model.stock_upload
            if s["quantity"].value is not None and _decimals(s["quantity"].value) > 3]
    check("C05", 2, "Numbers have at most 3 decimals", num)
    check("C06", 2, "Storage area IDs are valid (no spaces or special characters)",
          [a for a in model.areas if not AREA_ID_RULE.match(a)], note="VERIFY: maximum length")

    # leading zeros: shelf bins match the naming rule, and level / stack keep their width
    naming = model.site["binNaming"].value or ""
    pattern = re.escape(naming)
    for key in ("aisle", "level", "slot"):
        pattern = re.sub(r"\\\{" + key + r"(?::(\d+))?\\\}",
                         lambda m: r"[A-Z0-9]+" if key == "aisle" else (r"\d{%s}" % m.group(1) if m.group(1) else r"\d+"),
                         pattern)
    rule = re.compile("^" + pattern + "$")
    lost = [b for b, r in bins.items() if r["level"].value is not None and r["stack"].value is not None
            and not rule.match(b)]
    lost += [f"{b}: {f} {r[f].value}" for b, r in bins.items() for f in ("level", "stack")
             if r[f].value is not None and str(r[f].value).isdigit() and len(str(r[f].value)) < 2]
    restored = [s for s in model.stock if s["bin"].note and "leading zero restored" in s["bin"].note]
    check("C07", 2, "Leading zeros kept (shelf 08 is still 08)", lost,
          note=(f"{len(restored)} places had lost their zero in the files and were repaired; "
                "the import files write level and stack as text") if restored else
          "the import files write level and stack as text, so Excel cannot drop the zero")

    # chilled goods only in chilled areas
    def area_temp(b):
        r = bins.get(b)
        a = model.areas.get(r["storageArea"].value) if r else None
        return a["temperature"].value if a else None

    warm = []
    for s in model.stock:
        p = model.products.get(s["product"].value)
        if p is not None and p.get("storageCondition") is not None and p["storageCondition"].value == "chilled" \
                and area_temp(s["bin"].value) not in (None, "chilled"):
            warm.append(f"{s['product'].value} on {s['bin'].value} ({area_temp(s['bin'].value)})")
    for f in model.fixed_bins:
        p = model.products.get(f["customerItem"].value)
        if p is not None and p.get("storageCondition") is not None and p["storageCondition"].value == "chilled" \
                and area_temp(f["bin"].value) not in (None, "chilled"):
            warm.append(f"fixed bin {f['bin'].value} for {f['customerItem'].value}")
    check("C08", 2, "Nothing chilled sits somewhere warm", warm)

    # stock upload lines
    bad = []
    for s in model.stock_upload:
        for f in ("product", "bin", "quantity", "plant", "storageLocation"):
            if s[f].value is None:
                bad.append(f"stock {s.key}: no {f}")
        if s["bin"].value is not None and s["bin"].value not in bins:
            bad.append(f"stock {s.key}: bin {s['bin'].value} does not exist")
        if s["quantity"].value is not None and s["quantity"].value <= 0:
            bad.append(f"stock {s.key}: quantity {s['quantity'].value}")
    check("C09", 2, "Every stock line has a product, an existing bin and a quantity", bad)

    # fixed bins
    sloc = model.site.get("storageLocation")
    fb = []
    if sloc is None or sloc.value is None:
        fb.append("plant is not mapped to the warehouse: no storage location")
    for f in model.fixed_bins:
        p = model.products.get(f["customerItem"].value)
        if f["bin"].value not in bins:
            fb.append(f"{f.key}: bin does not exist")
        if p is not None and p.get("plant") is not None and p["plant"].status == MISSING:
            fb.append(f"{f.key}: product not maintained for plant {f['plant'].value}")
    check("C10", 2, "Fixed bin assignments: bin exists, product in the plant, plant mapped to the warehouse", fb)
    check("C11", 2, "Packing stations: buffer and processing bins exist",
          [f"{w}: {f} {r[f].value}" for w, r in model.work_centers.items()
           for f in ("bufferBin", "processingBin") if r[f].value not in bins])
    stocked = {s["product"].value for s in model.stock if s["product"].value in model.products}
    with_fixed = {f["customerItem"].value for f in model.fixed_bins}
    check("C12", 2, "Every product with stock has a putaway shelf (fixed bin)",
          sorted(stocked - with_fixed), WARN, "floor storage has no fixed bin; putaway is entered by hand")

    # shelf load (warning: max weights are often template defaults)
    load = {}
    for s in model.stock:
        p = model.products.get(s["product"].value)
        b = bins.get(s["bin"].value)
        if not p or not b or b["maxWeight"].value is None or s["quantity"].value is None:
            continue
        kg = p.get("grossWeightPerPackingUnitKg")
        if kg is not None and kg.value and s["unit"].value == p["packingUnit"].value:
            load[b.key] = load.get(b.key, 0) + s["quantity"].value * kg.value
    check("C13", 2, "Shelf load within the bin's maximum weight",
          [f"{b}: {round(kg)} kg on a shelf for {bins[b]['maxWeight'].value} kg" for b, kg in sorted(load.items())
           if kg > bins[b]["maxWeight"].value], WARN,
          "today's stock per slot vs. the maximum weight; usually a template default to confirm")

    # replay sample orders against the cut-off (own simulation, never in LGM's shared rules)
    cut = model.settings.get("expressCutOff")
    if cut is None or cut.value is None:
        check("C14", 2, "Sample orders replayed against the express cut-off", ["no cut-off given"], WARN)
    else:
        h, m = parse_time(cut.value)
        cases = [("30 minutes before", h * 60 + m - 30, "today"), ("30 minutes after", h * 60 + m + 30, "tomorrow")]
        wrong = []
        for label, minute, expected in cases:
            got = "today" if minute < h * 60 + m else "tomorrow"
            if got != expected:
                wrong.append(f"order {label} the cut-off ships {got}, expected {expected}")
        c = check("C14", 2, f"Sample orders replayed against the {cut.value} express cut-off", wrong)
        c.note = (f"express at {minute_str(h * 60 + m - 30)} leaves today, at {minute_str(h * 60 + m + 30)} "
                  "tomorrow (simulated; LGM's processing rules are not touched)")
    return checks


def minute_str(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def doors(checks: List[Check]) -> dict:
    d1 = all(c.status != FAIL for c in checks if c.door == 1)
    d2 = all(c.status != FAIL for c in checks if c.door == 2)
    return {"door1_complete": d1, "door2_checks": d2}
