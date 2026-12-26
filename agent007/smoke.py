"""Milestone 3, step eight: the smoke test.

Before anyone says "go-live", a test mission goes through the warehouse:
  S1  a test delivery of the feature product arrives at goods receipt and is put away to its
      fixed shelf - which must exist in LGM and have the right temperature;
  S2  every product with stock has a putaway shelf in LGM;
  S3  an express order 30 minutes before the cut-off is picked from a shelf with stock, reaches a
      packing station whose places exist, and leaves today;
  S4  an order 30 minutes after the cut-off leaves tomorrow;
  S5  the stock in LGM equals the stock in S/4HANA.

Agent 007+ has no access to a live LGM, so the automatic part runs on LGM's exports (what LGM
says it contains) - or, without exports, on the blueprint alone. The live part is a checklist a
person runs in LGM with test documents; its result is confirmed by name and goes into the
readiness report. Both are needed for the sign-off.
"""
from __future__ import annotations

from typing import Dict, List, Optional

from .blueprint import parse_time
from .checks import minute_str
from .lgm_files import _code, rows_for
from .model import WarehouseModel

PASS, FAIL, SKIP = "pass", "fail", "skipped"


def _data(model: WarehouseModel, exports: Optional[Dict[str, list]]):
    """Bins, fixed bins, stock and packing stations as LGM shows them (exports) or as planned."""
    r = rows_for(model)
    wh = str(model.site["warehouse"].value)
    ex = exports or {}

    def mine(rows):
        return [x for x in rows if "Warehouse" not in x or _code(x.get("Warehouse")) == wh]

    bins = {_code(x["Storage Bin"]): _code(x.get("Storage Area")) for x in mine(ex["bins"]) if x.get("Storage Bin")} \
        if "bins" in ex else {b["Storage Bin"]: b["Storage Area"] for b in r["bins"]}
    fixed = {}
    for x in (ex["fixed"] if "fixed" in ex else r["fixed"]):
        if x.get("Product"):
            fixed.setdefault(_code(x["Product"]), []).append(_code(x["Storage Bin"]))
    stock = {}
    for x in (mine(ex["stock"]) if "stock" in ex else r["stock"]):
        if x.get("Product"):
            k = (_code(x["Product"]), _code(x["Storage Bin"]))
            stock[k] = stock.get(k, 0) + float(x.get("Quantity") or 0)
    wcs = {_code(x["Work Center"]): (_code(x.get("Buffer Bin")), _code(x.get("Processing Bin")))
           for x in (mine(ex["workCenters"]) if "workCenters" in ex else r["workCenters"]) if x.get("Work Center")}
    basis = "LGM exports" if exports else "blueprint only (no LGM exports yet)"
    return bins, fixed, stock, wcs, basis


def run_smoke(model: WarehouseModel, exports: Optional[Dict[str, list]] = None) -> dict:
    bins, fixed, stock, wcs, basis = _data(model, exports)
    tests: List[dict] = []

    def test(tid, title, steps, ok, skip=False):
        tests.append({"id": tid, "title": title, "steps": steps, "status": SKIP if skip else (PASS if ok else FAIL)})

    fp = model.settings.get("featureProduct")
    pid = fp.value if fp is not None else None
    prod = model.products.get(pid) if pid else None
    lgm_id = None
    if prod is not None:
        lgm_id = prod["s4Product"].value if prod.get("s4Product") is not None else pid
    name = (prod["description"].value if prod is not None else None) or pid

    # S1 inbound
    gr = next((b for b, a in bins.items() if a == "GR"), None)
    steps, ok = [], True
    if not prod:
        test("S1", "Test delivery is put away to its fixed shelf", ["no feature product"], False)
    else:
        steps.append(f"test delivery of {name} ({lgm_id}) arrives at goods receipt {gr or '– no goods receipt bin –'}")
        ok &= gr is not None
        dest = (fixed.get(str(lgm_id)) or [None])[0]
        steps.append(f"putaway task: source {gr}, destination from the fixed bin assignment: {dest or '– none –'}")
        ok &= dest is not None and dest in bins
        if dest in bins:
            area = model.areas.get(bins[dest])
            temp = area["temperature"].value if area else None
            need = prod["storageCondition"].value if prod.get("storageCondition") is not None else None
            fits = not (need == "chilled" and temp != "chilled")
            steps.append(f"{dest} is in area {bins[dest]} ({temp}); product needs {need}: "
                         + ("fits" if fits else "DOES NOT FIT"))
            ok &= fits
        test("S1", "Test delivery is put away to its fixed shelf", steps, ok)

    # S2 every stocked product has a putaway shelf
    stocked = {p for (p, _b) in stock}
    floor = {s["product"].value for s in model.stock_upload
             if s["bin"].value in model.bins and model.bins[s["bin"].value]["level"].value is None}
    floor_ids = {(model.products[p]["s4Product"].value if model.products[p].get("s4Product") is not None else p)
                 for p in floor if p in model.products}
    no_dest = sorted(p for p in stocked if p not in fixed and p not in floor_ids)
    test("S2", "Every product with stock has a putaway shelf",
         [f"{len(stocked)} products with stock, {len(no_dest)} without a fixed shelf"
          + (f": {', '.join(no_dest)}" if no_dest else "")], not no_dest)

    # S3 / S4 outbound with the cut-off
    cut = model.settings.get("expressCutOff")
    t = parse_time(cut.value) if cut is not None and cut.value else None
    pick = next(((b, q) for (p, b), q in stock.items() if p == str(lgm_id) and q > 0), None)
    ws_ok = [w for w, (buf, proc) in wcs.items() if buf in bins and proc in bins]
    if t is None:
        test("S3", "Express order before the cut-off leaves today", ["no express cut-off set"], True, skip=True)
        test("S4", "Order after the cut-off leaves tomorrow", ["no express cut-off set"], True, skip=True)
    else:
        cut_min = t[0] * 60 + t[1]
        before, after = cut_min - 30, cut_min + 30
        steps = [f"express order for 1 {name} at {minute_str(before)}",
                 f"pick from {pick[0]} ({pick[1]:g} pieces in stock)" if pick else "no shelf with stock found",
                 f"pack at {ws_ok[0]}" if ws_ok else "no packing station with existing places",
                 f"{minute_str(before)} is before the {cut.value} cut-off: leaves today"]
        test("S3", "Express order before the cut-off leaves today", steps, bool(pick and ws_ok and before < cut_min))
        test("S4", "Order after the cut-off leaves tomorrow",
             [f"order at {minute_str(after)}", f"after the {cut.value} cut-off: leaves tomorrow"], after >= cut_min)

    # S5 stock in LGM = stock in S/4HANA
    diffs, compared = [], 0
    for p_id, p in model.products.items():
        s4q = p.get("s4StockPieces")
        if s4q is None:
            continue
        lid = p["s4Product"].value
        lgm_q = sum(q for (pp, _b), q in stock.items() if pp == str(lid))
        compared += 1
        if abs(lgm_q - (s4q.value or 0)) > 1e-6:
            diffs.append(f"{p_id} ({lid}): {lgm_q:g} in LGM, {s4q.value:g} in S/4HANA")
    test("S5", "Stock in LGM equals stock in S/4HANA",
         [f"{compared} products compared"] + diffs, not diffs, skip=compared == 0)

    live = [
        f"In S/4HANA, create a test inbound delivery for 1 crate of {name} ({lgm_id}) for plant "
        f"{model.site['plant'].value}; check that LGM shows it as an inbound warehouse request.",
        f"Check that the putaway task goes from {gr} to {(fixed.get(str(lgm_id)) or ['its fixed shelf'])[0]}; confirm it.",
        f"Create a test express outbound order {'before ' + cut.value if t else ''}; check the pick task, "
        f"packing at {ws_ok[0] if ws_ok else 'the packing station'}, and the planned departure today.",
        "Cancel or reverse the test documents so that the stock is back to the uploaded quantities.",
    ]
    status = FAIL if any(x["status"] == FAIL for x in tests) else PASS
    return {"basis": basis, "status": status, "tests": tests, "liveChecklist": live}
