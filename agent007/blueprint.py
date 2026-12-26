"""Milestone 3, step three (end): complete the blueprint for LGM.

The model from milestones 1-2 describes the customer's warehouse. Before files can be made for
LGM, a few things LGM needs are added, each with a source label like everything else:

- the site and warehouse for the organisational model,
- work areas the customer files never mention (goods receipt, packing) - template, *assumed*,
- packing work centers (buffer and processing bin must exist as bins),
- fixed bin assignments (which shelf a product is put away to) - rule: its current shelf,
- the stock upload lines in the base unit, and
- the express cut-off time for the sample-order replay and the smoke test.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Optional

from .model import ASSUMED, MISSING, OK, Record, Value, WarehouseModel, assumed, missing, ok

TIME_RE = re.compile(r"^([01]?\d|2[0-3])[:.]([0-5]\d)$")


def parse_time(text) -> Optional[tuple]:
    m = TIME_RE.match(str(text or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def lgm_product(rec: Record) -> Optional[str]:
    """The product number LGM knows: the S/4HANA product, or the customer's number without S/4HANA."""
    s4p = rec.get("s4Product")
    if s4p is not None:
        return s4p.value
    return rec["id"].value


def complete_blueprint(model: WarehouseModel, template: dict, chat: Optional[dict] = None) -> WarehouseModel:
    chat = chat or {}
    site = model.site
    wh = site["warehouse"].value

    # site id for the organisational model
    if chat.get("siteId"):
        model.settings["siteId"] = ok(chat["siteId"], "chat")
    elif wh:
        model.settings["siteId"] = assumed(wh, "template rule", template.get("siteIdRule"))
    else:
        model.settings["siteId"] = missing(note="no warehouse number, so no site")

    # express cut-off
    if chat.get("expressCutOff"):
        t = parse_time(chat["expressCutOff"])
        model.settings["expressCutOff"] = ok(f"{t[0]:02d}:{t[1]:02d}", "chat") if t else \
            missing("chat", f"cannot read the time '{chat['expressCutOff']}'")
    else:
        model.settings["expressCutOff"] = assumed(None, "not given", "no same-day express rule is set up")

    # keep the zero: level and stack are written as text with the width of the naming rule
    widths = {k: int(w) for k, w in re.findall(r"\{(level|slot):(\d+)\}", site["binNaming"].value or "")}
    for b in model.bins.values():
        for field, key in (("level", "level"), ("stack", "slot")):
            v = b[field]
            if v.value is not None and str(v.value).isdigit() and key in widths:
                padded = str(v.value).zfill(widths[key])
                if padded != str(v.value):
                    b.fields[field] = ok(padded, v.source, "; ".join(x for x in (v.note, f"padded to {widths[key]} digits") if x))

    # work areas and their bins (template unless the chat names them)
    areas_src = "chat" if chat.get("workAreas") else "template default"
    make = ok if chat.get("workAreas") else assumed
    for a in chat.get("workAreas") or template.get("workAreas", []):
        if a["id"] not in model.areas:
            model.areas[a["id"]] = Record(a["id"], {
                "id": make(a["id"], areas_src), "description": make(a["description"], areas_src),
                "temperature": make(a.get("temperature", "ambient"), areas_src),
                "aisles": ok([], areas_src, "work area, no shelves")})
        for b in a.get("bins", []):
            if b not in model.bins:
                model.bins[b] = Record(b, {
                    "id": make(b, areas_src), "storageArea": make(a["id"], areas_src),
                    "aisle": ok(None, areas_src), "level": ok(None, areas_src), "stack": ok(None, areas_src),
                    "maxWeight": ok(None, areas_src, "work area"), "weightUnit": ok(None, areas_src)})

    # packing work centers
    ws_src = "chat" if chat.get("packingStations") else "template default"
    make = ok if chat.get("packingStations") else assumed
    for w in chat.get("packingStations") or template.get("packingStations", []):
        model.work_centers[w["id"]] = Record(w["id"], {
            "id": make(w["id"], ws_src), "description": make(w.get("description"), ws_src),
            "bufferBin": make(w["bufferBin"], ws_src), "processingBin": make(w["processingBin"], ws_src)})

    # fixed bin assignments: each product's current shelf, preferring the picking area
    order = template.get("fixedBinAreaOrder", [])
    chosen = {}
    for s in model.stock:
        pid, b = s["product"].value, s["bin"].value
        if pid not in model.products or b not in model.bins or model.bins[b]["level"].value is None:
            continue  # floor storage and unknown places get no fixed bin
        area = model.bins[b]["storageArea"].value
        rank = order.index(area) if area in order else len(order)
        if pid not in chosen or rank < chosen[pid][0]:
            chosen[pid] = (rank, b, s)
    plant = site["plant"].value
    for pid, (_rank, b, s) in chosen.items():
        prod = model.products[pid]
        model.fixed_bins.append(Record(f"{pid}@{b}", {
            "product": ok(lgm_product(prod), prod.get("s4Product").source if prod.get("s4Product") else prod["id"].source),
            "customerItem": ok(pid, prod["id"].source),
            "bin": assumed(b, f"rule: the product's current shelf ({s['bin'].source})",
                           "putaway goes to this shelf"),
            "plant": ok(plant, site["plant"].source) if plant else missing(),
            "minQuantity": ok(None, "not set", "optional in LGM"),
            "maxQuantity": ok(None, "not set", "optional in LGM"),
        }))

    # stock upload lines, in the base unit
    stock_type = template.get("stockType", "01")
    sloc = site.get("storageLocation")
    for s in model.stock:
        prod = model.products.get(s["product"].value)
        if prod is None:
            continue
        pcs = s.get("pieces")
        sc = prod.get("stockCheck")
        if sc is not None and sc.source == "chat answer" and sc.value is not None:
            lines = [x for x in model.stock if x["product"].value == s["product"].value]
            total = sum((x.get("pieces").value or 0) for x in lines if x.get("pieces") is not None)
            if abs(total - float(sc.value)) > 1e-6:
                pcs = ok(float(sc.value), "chat answer", f"recounted: {sc.value} instead of {total:g} in the files") \
                    if len(lines) == 1 else missing("chat answer", "recounted total: split it over the shelves")
        model.stock_upload.append(Record(s.key, {
            "product": ok(lgm_product(prod), prod.get("s4Product").source if prod.get("s4Product") else prod["id"].source)
            if lgm_product(prod) else missing(note="no LGM product number"),
            "bin": s["bin"],
            "quantity": pcs if pcs is not None else missing(note="pieces unknown"),
            "unit": ok("PC", prod["baseUnit"].source if prod.get("baseUnit") else "template",
                       "base unit, as LGM keeps stock"),
            "stockType": ok(stock_type, "template", "01 = unrestricted"),
            "plant": ok(plant, site["plant"].source) if plant else missing(),
            "storageLocation": sloc if sloc is not None else missing(note="storage location unknown"),
            "bestBefore": s["bestBefore"],
        }))

    model.settings["featureProduct"] = _feature(model, chat)
    return model


def _feature(model: WarehouseModel, chat: dict) -> Value:
    """The product whose journey the preview tells (the screenplay's bottle)."""
    if chat.get("featureProduct") in model.products:
        return ok(chat["featureProduct"], "chat")
    stocked = [s["product"].value for s in model.stock if s["product"].value in model.products]
    chilled = [p for p in stocked if model.products[p].get("storageCondition") is not None
               and model.products[p]["storageCondition"].value == "chilled"]
    pick = (chilled or stocked or [None])[0]
    return assumed(pick, "rule: first chilled product with stock")


def fingerprint(model: WarehouseModel) -> str:
    """A short hash of everything that goes to LGM; an approval is only valid for this version."""
    d = model.to_dict()
    keep = {k: d[k] for k in ("site", "products", "areas", "bins", "stock", "workCenters",
                              "fixedBins", "stockUpload", "settings")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True, ensure_ascii=False, default=str)
                          .encode("utf-8")).hexdigest()[:16]
