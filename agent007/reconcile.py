"""Milestone 2: bring SAP S/4HANA into the model, find conflicts, apply the customer's answers.

Rules
- Products are matched to S/4HANA by product number or by ProductOldID (the legacy item
  number). Without a match, a name match is only *assumed*, and other evidence (same stock
  in pieces) is offered as a suggestion, never applied silently.
- A value missing from the customer's files is taken from S/4HANA (status ok, source S/4HANA).
- Where a customer file and S/4HANA disagree, the value becomes a *conflict*: both options are
  kept and a person decides. Product master data is display-only in LGM (it is replicated from
  S/4HANA), so a wrong S/4HANA value has to be corrected in S/4HANA - questions say so.
- Cross-checks: product maintained for the plant, stock in files vs stock in S/4HANA,
  chilled product on a shelf in an ambient area.
- Answers ("decisions" in the chat JSON) are applied on the next build, with source
  "chat answer", so the loop customer -> answers -> rebuild works.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

from . import units
from .model import ASSUMED, CONFLICT, MISSING, OK, Record, Value, assumed, conflict, missing, ok
from .s4 import S4Data, S4Product

DECISION_SOURCE = "chat answer"


def _norm(text: Optional[str]) -> str:
    t = (text or "").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    t = t.replace(",", ".")
    return re.sub(r"[^a-z0-9.%]+", " ", t).strip()


def _similar(a, b) -> float:
    return difflib.SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _same(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    return str(a).strip().upper() == str(b).strip().upper()


def _fmt(v):
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


class Reconciler:
    def __init__(self, builder, s4: Optional[S4Data]):
        self.b = builder
        self.m = builder.model
        self.t = builder.t
        self.s4 = s4
        cfg = self.t.get("s4", {})
        self.temp_map: Dict[str, str] = cfg.get("temperatureConditions", {})
        self.weight_tol: float = cfg.get("weightTolerance", 0.05)
        self.match: Dict[str, S4Product] = {}
        self.extra_questions: List[dict] = []
        self.answers: Dict[Tuple[str, str], dict] = {}
        for d in (builder.chat or {}).get("decisions", []):
            self.answers[(d["about"], d["field"])] = d
        self.used: set = set()

    # ---------- answers ----------
    def answer(self, about: str, field: str) -> Optional[dict]:
        a = self.answers.get((about, field))
        if a is not None:
            self.used.add((about, field))
        return a

    def _answered(self, about, field, note=None) -> Optional[Value]:
        a = self.answer(about, field)
        if a is None:
            return None
        txt = a.get("note") or note
        return ok(a["value"], DECISION_SOURCE, txt)

    # ---------- products the customer decided to leave out ----------
    LEAVE_OUT = ("leave out", "exclude", "no", "false")

    def apply_exclusions(self):
        out = []
        for pid in list(self.m.products):
            for field in ("include", "s4Product"):
                a = self.answers.get((f"product {pid}", field))
                if a is not None and str(a["value"]).strip().lower() in self.LEAVE_OUT:
                    self.used.add((f"product {pid}", field))
                    out.append(pid)
                    break
        for pid in out:
            del self.m.products[pid]
            self.m.stock = [s for s in self.m.stock if s["product"].value != pid]
            self.m.applied_answers.append(f"left out: product {pid} and its stock lines (chat answer)")

    # ---------- site ----------
    def site(self):
        if not self.s4:
            return
        site = self.m.site
        plant = site["plant"].value
        src = self.s4.system
        if plant is None and len(self.s4.plants) == 1:
            plant = next(iter(self.s4.plants))
            site["plant"] = assumed(plant, src, "the only plant in S/4HANA")
        if plant is None:
            return
        p = self.s4.plants.get(str(plant))
        if p is None:
            site["plant"] = Value(plant, site["plant"].source, MISSING,
                                  f"plant {plant} not found in {src}")
            return
        site["plantName"] = ok(p.name, src)
        if len(p.storage_locations) == 1:
            sl, name = next(iter(p.storage_locations.items()))
            site["storageLocation"] = ok(sl, src, f"{name}; LGM maps the plant to the warehouse "
                                                  "through this storage location")
        elif p.storage_locations:
            site["storageLocation"] = missing(src, "several storage locations: "
                                              + ", ".join(p.storage_locations))
        else:
            site["storageLocation"] = missing(src, "no storage location found")

    # ---------- matching ----------
    def _file_qty_by_unit(self, pid) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for s in self.m.stock:
            if s["product"].value == pid and s["quantity"].value is not None and s["unit"].value:
                out[s["unit"].value] = out.get(s["unit"].value, 0.0) + s["quantity"].value
        return out

    def _stock_evidence(self, pid, cand: S4Product) -> Optional[str]:
        plant = self.m.site["plant"].value
        s4q = self.s4.stock_in_plant(cand.number, str(plant)) if plant else None
        if not s4q:
            return None
        for unit, qty in self._file_qty_by_unit(pid).items():
            per = 1.0 if unit == cand.base_unit else (cand.units[unit].base_per_unit
                                                       if unit in cand.units else None)
            if per and abs(qty * per - s4q) < 1e-6:
                return (f"{_fmt(qty)} {units.commercial(unit)} x {_fmt(per)} = {_fmt(s4q)} pieces, "
                        f"the same as its stock in S/4HANA")
        return None

    def match_products(self):
        by_old = self.s4.by_old_id()
        for pid, rec in self.m.products.items():
            p = self.s4.products.get(pid) or by_old.get(pid.upper())
            if p:
                how = "product number" if p.number == pid else f"ProductOldID = {pid}"
                rec.fields["s4Product"] = ok(p.number, f"{self.s4.system}: {how}")
                self.match[pid] = p
        taken = {p.number for p in self.match.values()}
        free = [p for p in self.s4.products.values() if p.number not in taken and not p.deleted]
        for pid, rec in self.m.products.items():
            if pid in self.match:
                continue
            ans = self.answer(f"product {pid}", "s4Product")
            if ans is not None:
                p = self.s4.products.get(str(ans["value"]))
                if p:
                    rec.fields["s4Product"] = ok(p.number, DECISION_SOURCE)
                    self.match[pid] = p
                    taken.add(p.number)
                    continue
                rec.fields["s4Product"] = ok(None, DECISION_SOURCE, "not an S/4HANA product; left out")
                continue
            desc = rec.get("description").value if rec.get("description") else None
            scored = sorted(((_similar(desc, c.description), c) for c in free
                             if c.number not in taken), key=lambda x: -x[0])
            if desc and scored and scored[0][0] >= 0.85 and \
                    (len(scored) == 1 or scored[1][0] < scored[0][0] - 0.1):
                c = scored[0][1]
                rec.fields["s4Product"] = assumed(c.number, f"{self.s4.system}: name match",
                                                  f"'{desc}' ~ '{c.description}'; no item number link")
                self.match[pid] = c
                taken.add(c.number)
                continue
            evidence = [(c, self._stock_evidence(pid, c)) for c in free if c.number not in taken]
            evidence = [(c, e) for c, e in evidence if e]
            if len(evidence) == 1:
                c, e = evidence[0]
                rec.fields["s4Product"] = missing(
                    self.s4.system, f"no item number link; candidate {c.number} '{c.description}': {e}")
                rec.fields["s4Product"].options = [{"value": c.number, "source": f"{self.s4.system}: {e}"}]
            else:
                rec.fields["s4Product"] = missing(
                    self.s4.system, "not found in S/4HANA. LGM takes products only from S/4HANA "
                                    "(replication), so it has to be created there first or left out")

    # ---------- fields ----------
    def _merge(self, rec: Record, name: str, s4_value: Optional[Value]):
        """Fill from S/4HANA, or record a conflict when the customer's value differs."""
        if s4_value is None or s4_value.value is None:
            return
        cur = rec.fields.get(name)
        if cur is None or cur.status in (MISSING, ASSUMED):
            rec.fields[name] = s4_value
        elif cur.status == OK and cur.source != DECISION_SOURCE:
            if _same(cur.value, s4_value.value):
                cur.note = "; ".join(x for x in (cur.note, "same in S/4HANA") if x)
            else:
                rec.fields[name] = conflict([{"value": cur.value, "source": cur.source},
                                             {"value": s4_value.value, "source": s4_value.source}],
                                            s4_value.note)

    def merge_products(self):
        plant = self.m.site["plant"].value
        for pid, rec in self.m.products.items():
            for field in ("description", "packingUnit", "piecesPerPackingUnit",
                          "grossWeightPerPackingUnitKg", "storageCondition", "bestBeforeTracking"):
                v = self._answered(f"product {pid}", field)
                if v is not None:
                    rec.fields[field] = v
            p = self.match.get(pid)
            if not p:
                continue
            src = f"{p.ref()} (API_PRODUCT_SRV)"
            rec.fields["s4Description"] = ok(p.description, src)
            ipl = rec.get("inProductList")
            if ipl is not None and ipl.status == MISSING:
                rec.fields["inProductList"] = ok(False, ipl.source,
                                                 "not in your product list, but S/4HANA knows it")
            if p.gtin:
                rec.fields["gtin"] = ok(p.gtin, src)
            if plant:
                rec.fields["plant"] = ok(str(plant), src) if str(plant) in p.plants else Value(
                    None, src, MISSING,
                    f"maintained in S/4HANA only for plant {', '.join(p.plants) or '-'}, not {plant}")
            d = rec.get("description")
            if d is None or d.status != OK:   # a different language is not a conflict
                rec.fields["description"] = ok(p.description, src)

            # packing unit: the alternative unit in S/4HANA
            pu = rec.get("packingUnit")
            alt = list(p.units)
            if pu is not None and pu.status == OK and pu.value not in (p.base_unit, *alt) and len(alt) == 1:
                self._merge(rec, "packingUnit", ok(alt[0], src, f"S/4HANA unit {p.units[alt[0]].code}"))
            elif (pu is None or pu.status != OK) and len(alt) == 1:
                self._merge(rec, "packingUnit", ok(alt[0], src, f"S/4HANA unit {p.units[alt[0]].code}"))
            pu = rec.get("packingUnit")
            unit = p.units.get(pu.value) if pu is not None and pu.value else None

            if unit and p.base_unit == "PCE":
                self._merge(rec, "piecesPerPackingUnit",
                            ok(unit.base_per_unit, src, f"1 {unit.code} = {_fmt(unit.base_per_unit)} PC"))
            ppu = rec.get("piecesPerPackingUnit")
            if unit and p.gross_weight_per_base and (p.weight_unit or "KG").upper() == "KG" \
                    and ppu is not None and ppu.value:
                kg = round(p.gross_weight_per_base * ppu.value, 3)
                cur = rec.get("grossWeightPerPackingUnitKg")
                note = f"{p.gross_weight_per_base} kg per piece x {_fmt(ppu.value)}; empty {unit.code} not included"
                if cur is not None and cur.status == OK and cur.value:
                    if abs(cur.value - kg) <= self.weight_tol * max(cur.value, kg):
                        cur.note = "; ".join(x for x in (cur.note, f"fits S/4HANA ({_fmt(kg)} kg)") if x)
                    else:
                        rec.fields["grossWeightPerPackingUnitKg"] = conflict(
                            [{"value": cur.value, "source": cur.source}, {"value": kg, "source": src}], note)
                elif cur is None or cur.status in (MISSING, ASSUMED):
                    rec.fields["grossWeightPerPackingUnitKg"] = assumed(kg, src, note)

            cond = self.temp_map.get(p.temperature_condition or "")
            if cond:
                self._merge(rec, "storageCondition",
                            ok(cond, src, f"temperature condition {p.temperature_condition}"))
            if p.total_shelf_life_days is not None:
                track = p.total_shelf_life_days > 0
                cur = rec.get("bestBeforeTracking")
                if cur is None or cur.status in (MISSING, ASSUMED):
                    rec.fields["bestBeforeTracking"] = ok(
                        track, src, f"total shelf life {p.total_shelf_life_days} days")

    def s4_only_products(self):
        plant = self.m.site["plant"].value
        if not plant:
            return
        matched = {p.number for p in self.match.values()}
        matched |= {o["value"] for r in self.m.products.values()
                    if r.get("s4Product") is not None and r["s4Product"].options
                    for o in r["s4Product"].options}
        for p in self.s4.products.values():
            q = self.s4.stock_in_plant(p.number, str(plant))
            if p.number not in matched and q:
                self.m.s4_notes.append(
                    f"S/4HANA has {_fmt(q)} pieces of {p.number} '{p.description}' in plant {plant}, "
                    "but the customer's files do not say where they are")
                self.extra_questions.append(dict(
                    about=f"S/4HANA product {p.number}", field="location", kind="missing",
                    text=f"S/4HANA shows {_fmt(q)} pieces of {p.description} ({p.number}) in plant {plant}. "
                         "Where in the warehouse are they?"))

    # ---------- answers that change bins and stock ----------
    def apply_layout_answers(self):
        for b in self.m.bins.values():
            aisle = b["aisle"].value
            for field in ("maxWeight", "storageArea"):
                a = self.answer(f"aisle {aisle}", field)
                if a is not None and b[field].status == ASSUMED:
                    b.fields[field] = ok(a["value"], DECISION_SOURCE)
        for s in self.m.stock:
            for field in ("bin", "quantity"):
                v = self._answered(f"stock {s.key}", field)
                if v is not None:
                    s.fields[field] = v
            a = self.answer(f"stock {s.key}", "temperatureCheck")
            if a is not None and s["bin"].value in self.m.bins:
                b = self.m.bins[s["bin"].value]
                b.fields["storageArea"] = ok(a["value"], DECISION_SOURCE,
                                             f"moved to {a['value']} for {s['product'].value}")
    def apply_confirmations(self):
        """Answers that confirm template defaults; run after the defaults are filled in."""
        a = self.answer("products", "storageCondition")
        if a is not None and str(a["value"]).lower() in ("yes", "true", "correct"):
            for p in self.m.products.values():
                v = p.get("storageCondition")
                if v is not None and v.status == ASSUMED and v.value == "ambient":
                    p.fields["storageCondition"] = ok("ambient", DECISION_SOURCE)

    # ---------- checks after the model is complete ----------
    def check_stock(self):
        plant = self.m.site["plant"].value
        if not plant:
            return
        for pid, p in self.match.items():
            rec = self.m.products[pid]
            lines = [s for s in self.m.stock if s["product"].value == pid]
            if not lines or (rec.get("plant") is not None and rec["plant"].status == MISSING):
                continue   # not maintained for the plant: asked separately
            s4q = self.s4.stock_in_plant(p.number, str(plant))
            src = f"{p.ref()} stock in plant {plant} (API_MATERIAL_STOCK_SRV)"
            rec.fields["s4StockPieces"] = ok(s4q or 0.0, src)
            v = self._answered(f"product {pid}", "stockCheck")
            if v is not None:
                rec.fields["stockCheck"] = v
                continue
            pieces = [s.get("pieces").value if s.get("pieces") else None for s in lines]
            if any(x is None for x in pieces):
                rec.fields["stockCheck"] = missing(note="cannot compare: pieces per unit not decided yet")
                continue
            total = sum(pieces)
            if abs(total - (s4q or 0.0)) < 1e-6:
                rec.fields["stockCheck"] = ok(total, f"files and {src}", "same quantity")
            else:
                note = "the stock uploaded into LGM should match S/4HANA"
                ppu, pu = rec.get("piecesPerPackingUnit"), rec.get("packingUnit")
                qty = self._file_qty_by_unit(pid).get(pu.value) if pu is not None else None
                if s4q and qty and ppu is not None and ppu.source.startswith(p.ref()) \
                        and abs((s4q / qty) - round(s4q / qty)) < 1e-9 and round(s4q / qty) != ppu.value:
                    n = round(s4q / qty)
                    note = (f"the pieces per {units.commercial(pu.value)} come from S/4HANA ({_fmt(ppu.value)}); "
                            f"with {n} per {units.commercial(pu.value)} both counts would match "
                            f"({_fmt(qty)} x {n} = {_fmt(s4q)})")
                rec.fields["stockCheck"] = conflict(
                    [{"value": total, "source": "customer files (pieces)"}, {"value": s4q or 0.0, "source": src}],
                    note)

    def check_temperature(self):
        for s in self.m.stock:
            prod = self.m.products.get(s["product"].value)
            b = self.m.bins.get(s["bin"].value) if s["bin"].value else None
            if not prod or not b:
                continue
            cond = prod.get("storageCondition")
            area = self.m.areas.get(b["storageArea"].value)
            if cond is None or cond.value != "chilled" or area is None:
                continue
            temp = area["temperature"].value
            if temp and temp != "chilled":
                s.fields["temperatureCheck"] = conflict(
                    [{"value": "chilled", "source": cond.source},
                     {"value": f"{area.key} ({temp})", "source": area["temperature"].source}],
                    f"{b.key} is in storage area {area.key}, which is {temp}")
            else:
                s.fields["temperatureCheck"] = ok("chilled", f"{cond.source} and area {area.key}")

    def unused_answers(self):
        for key in self.answers:
            if key[1] in ("include", "s4Product") and str(self.answers[key]["value"]).strip().lower() in self.LEAVE_OUT:
                continue
            if key not in self.used:
                self.m.applied_answers.append(f"not used: {key[0]} / {key[1]} (no matching open item)")
            else:
                self.m.applied_answers.append(f"applied: {key[0]} / {key[1]} = {self.answers[key]['value']}")

    # ---------- questions ----------
    def conflict_questions(self, add):
        chilled = next((a for a, r in self.m.areas.items() if r["temperature"].value == "chilled"), None)
        site = self.m.site
        if self.s4 and site["plant"].status == MISSING and site["plant"].value:
            add("site", "plant", f"Plant {site['plant'].value} does not exist in S/4HANA. Which plant is this warehouse?",
                kind="missing")
        if site.get("storageLocation") is not None and site["storageLocation"].status == MISSING:
            add("site", "storageLocation",
                f"Which storage location belongs to this warehouse? ({site['storageLocation'].note})", kind="missing")
        for pid, p in self.m.products.items():
            desc = p["description"].value if p.get("description") and p["description"].value else pid
            s4p = p.get("s4Product")
            if s4p is not None and s4p.status == MISSING:
                if s4p.options:
                    c = s4p.options[0]["value"]
                    add(f"product {pid}", "s4Product",
                        f"{desc} ({pid}) has no link to S/4HANA. Is it S/4HANA product "
                        f"{c} '{self.s4.products[c].description}'? {s4p.note.split(': ', 1)[-1]}.",
                        suggestion=c, kind="missing", fix_in="S/4HANA")
                else:
                    add(f"product {pid}", "s4Product",
                        f"{desc} ({pid}) is not in S/4HANA. LGM only gets products from S/4HANA: "
                        "should it be created there, or left out of the warehouse?",
                        suggestion="leave out" if "empt" in _norm(desc) or "leergut" in _norm(desc) else None,
                        kind="missing", fix_in="S/4HANA")
            elif s4p is not None and s4p.status == ASSUMED:
                add(f"product {pid}", "s4Product",
                    f"{desc} ({pid}) was matched to S/4HANA product {s4p.value} by name only. Correct?",
                    suggestion=s4p.value, kind="assumed", fix_in="S/4HANA")
            pl = p.get("plant")
            if pl is not None and pl.status == MISSING:
                add(f"product {pid}", "plant",
                    f"{desc} is {pl.note}. Should it be extended to plant {site['plant'].value} in S/4HANA, "
                    "or is it in the stock list by mistake?", kind="missing", fix_in="S/4HANA")
            for field, label in (("piecesPerPackingUnit", "pieces per {u}"),
                                 ("packingUnit", "packing unit"),
                                 ("grossWeightPerPackingUnitKg", "weight of a full {u} (kg)"),
                                 ("storageCondition", "storage condition"),
                                 ("description", "description")):
                v = p.get(field)
                if v is None or v.status != CONFLICT:
                    continue
                pv = p["packingUnit"].value if p.get("packingUnit") else None
                u = units.UNITS[pv].name if pv in units.UNITS else "packing unit"
                a, b = v.options[0], v.options[1]
                text = (f"{desc}: {label.format(u=u.lower())} is {_fmt(a['value'])} in your file "
                        f"but {_fmt(b['value'])} in S/4HANA ({self.match[pid].number}). Which is right?")
                sugg = self._stock_hint(pid, field, v)
                if sugg:
                    text += f" Hint: {sugg[1]}."
                text += " If S/4HANA is wrong, it must be corrected there: LGM shows S/4HANA's value."
                add(f"product {pid}", field, text, suggestion=_fmt(sugg[0]) if sugg else None,
                    kind="conflict", fix_in="S/4HANA")
            sc = p.get("stockCheck")
            if sc is not None and sc.status == CONFLICT:
                add(f"product {pid}", "stockCheck",
                    f"{desc}: your files add up to {_fmt(sc.options[0]['value'])} pieces, S/4HANA shows "
                    f"{_fmt(sc.options[1]['value'])} in plant {site['plant'].value}. Which count is right? "
                    + (f"Hint: {sc.note}. " if sc.note and sc.note.startswith("the pieces") else "")
                    + "LGM's stock should match S/4HANA, so a difference needs a recount or a correction in S/4HANA.",
                    kind="conflict", fix_in="S/4HANA or count")
            gw = p.get("grossWeightPerPackingUnitKg")
            if pid in self.match and gw is not None and gw.status == MISSING:
                add(f"product {pid}", "grossWeightPerPackingUnitKg",
                    f"S/4HANA has no weight for {desc} either. What does one full "
                    f"{units.commercial(p['packingUnit'].value) or 'unit'} weigh in kg? "
                    "(Best maintained in S/4HANA, so LGM receives it.)", kind="missing", fix_in="S/4HANA")
        for s in self.m.stock:
            tc = s.get("temperatureCheck")
            if tc is not None and tc.status == CONFLICT:
                prod = self.m.products[s["product"].value]
                desc = prod["description"].value or s["product"].value
                add(f"stock {s.key}", "temperatureCheck",
                    f"{desc} must be stored chilled (source: {tc.options[0]['source']}), but {s['bin'].value} "
                    f"is in {tc.options[1]['value']}. Make {s['bin'].value} part of the chilled area"
                    f"{' ' + chilled if chilled else ''}?", suggestion=chilled, kind="conflict")
        for q in self.extra_questions:
            add(q["about"], q["field"], q["text"], kind=q["kind"])

    def _stock_hint(self, pid, field, v) -> Optional[Tuple[float, str]]:
        """For a pieces-per-unit conflict: which option makes the file's stock equal S/4HANA's?"""
        if field != "piecesPerPackingUnit" or pid not in self.match:
            return None
        plant = self.m.site["plant"].value
        s4q = self.s4.stock_in_plant(self.match[pid].number, str(plant)) if plant else None
        pu = self.m.products[pid]["packingUnit"].value
        qty = self._file_qty_by_unit(pid).get(pu)
        if not s4q or not qty:
            return None
        fits = [o["value"] for o in v.options if abs(qty * o["value"] - s4q) < 1e-6]
        if len(fits) == 1:
            return fits[0], (f"S/4HANA's own stock ({_fmt(s4q)} pieces) matches {_fmt(qty)} "
                             f"{units.commercial(pu)} x {_fmt(fits[0])}")
        return None
