"""Build the warehouse model from customer files, a template and chat answers.

Milestone 1: customer files, a template and chat answers. Every value gets a source label and a
status; anything unknown becomes an open question instead of a silent guess.
Milestone 2: SAP S/4HANA data (products, units, plants, stock) is merged in, disagreements become
conflicts, and the customer's answers are applied on the next build (see reconcile.py).
"""
from __future__ import annotations

import json
from collections import OrderedDict, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from . import units
from .ingest import Cell, Sheet, parse_date, parse_number, read_file
from .locations import BIN_NAME_RULE, Location, format_bin, parse_location
from .model import (ASSUMED, CONFLICT, MISSING, OK, Question, Record, Value, WarehouseModel,
                    assumed, missing, ok)
from .reconcile import Reconciler
from .s4 import S4Data

TEMPLATE_DIR = Path(__file__).parent / "templates"


def load_template(name_or_path: str = "small_beverage_wholesaler") -> dict:
    p = Path(name_or_path)
    if not p.exists():
        p = TEMPLATE_DIR / f"{name_or_path}.json"
    return json.loads(p.read_text(encoding="utf-8"))


def _words_in(text: Optional[str], words: Iterable[str]) -> bool:
    if not text:
        return False
    t = str(text).lower()
    return any(w in t for w in words)


def _str(cell: Optional[Cell]) -> Optional[str]:
    if cell is None or cell.value is None:
        return None
    v = cell.value
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip() or None


class Builder:
    def __init__(self, template: dict, chat: Optional[dict] = None, s4: Optional[S4Data] = None):
        self.t = template
        self.chat = chat or {}
        self.s4 = s4
        self.naming = self.chat.get("binNaming") or template["binNaming"]
        site_src = "chat" if chat else "not given"
        self.model = WarehouseModel(site={
            "name": ok(self.chat["site"], site_src) if "site" in self.chat else missing(note="site name"),
            "warehouse": ok(self.chat["warehouse"], site_src) if "warehouse" in self.chat else missing(),
            "plant": ok(self.chat["plant"], site_src) if "plant" in self.chat else missing(),
            "template": ok(template["template"], "chosen template"),
            "binNaming": ok(self.naming, "chat" if "binNaming" in self.chat else "template"),
        })
        self.has_product_list = False
        self.area_of_aisle: Dict[str, str] = {}
        self._floor_seen: Dict[str, List[str]] = defaultdict(list)

    # ---------- areas ----------
    def build_areas(self):
        for a in self.chat.get("areas", []):
            src = "chat: " + (a.get("description") or a["id"])
            self.model.areas[a["id"]] = Record(a["id"], {
                "id": ok(a["id"], src),
                "description": ok(a.get("description"), src),
                "temperature": ok(a.get("temperature"), src) if a.get("temperature")
                else missing(note="temperature of this area"),
                "aisles": ok(a.get("aisles", []), src),
            })
            for aisle in a.get("aisles", []):
                self.area_of_aisle[aisle.upper()] = a["id"]
        if not self.model.areas and self.t.get("areas"):
            src = f"template {self.t['template']}"
            for a in self.t["areas"]:   # learned from an earlier go-live: assumed until confirmed
                self.model.areas[a["id"]] = Record(a["id"], {
                    "id": assumed(a["id"], src), "description": assumed(a.get("description"), src),
                    "temperature": assumed(a.get("temperature"), src), "aisles": assumed(a.get("aisles", []), src)})
                for aisle in a.get("aisles", []):
                    self.area_of_aisle[aisle.upper()] = a["id"]
        if not self.model.areas:
            d = self.t["defaultArea"]
            self.model.areas[d["id"]] = Record(d["id"], {
                "id": assumed(d["id"], "template default"),
                "description": assumed(d["description"], "template default"),
                "temperature": assumed(d["temperature"], "template default"),
                "aisles": missing(note="which aisles belong to this area"),
            })

    # ---------- products ----------
    def _product(self, pid: str) -> Record:
        if pid not in self.model.products:
            self.model.products[pid] = Record(pid, {"id": None})  # filled by caller
        return self.model.products[pid]

    def _set_if_absent(self, rec: Record, name: str, value: Optional[Value]):
        if value is None:
            return
        cur = rec.fields.get(name)
        if cur is None or cur.status == MISSING:
            rec.fields[name] = value

    def _product_fields_from_row(self, rec: Record, row: Dict[str, Cell]):
        for col, name in (("description", "description"), ("category", "category"),
                          ("supplier", "supplier")):
            c = row.get(col)
            if _str(c):
                self._set_if_absent(rec, name, ok(_str(c), c.source))
        c = row.get("unit")
        if _str(c):
            iso = units.to_iso(_str(c))
            if iso:
                note = None if _str(c).upper() == units.commercial(iso) else f"'{_str(c)}' read as {units.commercial(iso)} (ISO {iso})"
                self._set_if_absent(rec, "packingUnit", ok(iso, c.source, note))
            else:
                self._set_if_absent(rec, "packingUnit", missing(c.source, f"unknown unit '{_str(c)}'"))
        c = row.get("pieces_per_unit")
        if c is not None and c.value is not None:
            n, _, note = parse_number(c.value)
            if n:
                self._set_if_absent(rec, "piecesPerPackingUnit", ok(n, c.source, note))
        c = row.get("weight_per_unit")
        if c is not None and c.value is not None:
            n, _, note = parse_number(c.value)
            if n:
                self._set_if_absent(rec, "grossWeightPerPackingUnitKg", ok(n, c.source, note))
        c = row.get("storage_condition")
        if _str(c):
            text = _str(c)
            cond = "chilled" if _words_in(text, ["chill", "kühl", "kuehl", "2-8", "2–8", "cold"]) else \
                   "frozen" if _words_in(text, ["frozen", "tiefkühl", "-18"]) else "ambient"
            self._set_if_absent(rec, "storageCondition", ok(cond, c.source, f"written as '{text}'"))

    def build_products(self, sheets: List[Sheet]):
        for sh in sheets:
            if sh.role != "products":
                continue
            self.has_product_list = True
            for row in sh.rows:
                pid = _str(row.get("item_no"))
                if not pid:
                    continue
                rec = self._product(pid)
                rec.fields["id"] = ok(pid, row["item_no"].source)
                rec.fields["inProductList"] = ok(True, row["item_no"].source)
                self._product_fields_from_row(rec, row)

    # ---------- bins and stock ----------
    def _location_of(self, row: Dict[str, Cell]) -> (Location, str):
        if row.get("location") is not None and row["location"].value is not None:
            return parse_location(row["location"].value), row["location"].source
        a, lv, sl = (row.get(k) for k in ("aisle", "level", "slot"))
        src = next((c.source for c in (a, lv, sl) if c is not None), "no location columns")
        loc = Location(raw=" / ".join(str(_str(c)) for c in (a, lv, sl)))
        loc.aisle = _str(a).upper() if _str(a) else None
        loc.level = _str(lv)
        loc.slot = _str(sl)
        if loc.aisle and loc.level is None and loc.slot is None:
            loc.kind = "floor"
            loc.notes.append("no level or slot given: floor storage")
        elif loc.aisle:
            loc.kind = "bin"
            for c, name in ((lv, "level"), (sl, "slot")):
                if c is not None and isinstance(c.value, (int, float)):
                    width = 2
                    if len(str(int(c.value))) < width:
                        loc.notes.append(f"{name} stored as the number {int(c.value)}; leading zero restored")
                if c is None or c.value is None:
                    loc.notes.append(f"{name} missing")
        else:
            loc.notes.append("no aisle given")
        return loc, src

    def _bin_for(self, loc: Location, src: str) -> Optional[Value]:
        if loc.kind == "floor" and loc.aisle:
            name = f"{loc.aisle}-{self.t.get('floorBinSuffix', 'FLOOR')}"
            self._ensure_bin(name, loc, src, floor=True)
            return assumed(name, f"rule: one floor bin for area '{loc.raw}' ({src})",
                           "floor storage has no shelf; bin name proposed")
        if loc.kind != "bin":
            return missing(src, "; ".join(loc.notes) or f"could not read '{loc.raw}'")
        name = format_bin(self.naming, loc.aisle, loc.level, loc.slot)
        if name is None:
            return missing(src, "; ".join(loc.notes))
        self._ensure_bin(name, loc, src)
        note = "; ".join(loc.notes) or None
        return ok(name, f"{src} ('{loc.raw}')", note)

    def _ensure_bin(self, name: str, loc: Location, src: str, floor: bool = False):
        if name in self.model.bins:
            return
        f: Dict[str, Value] = {}
        f["id"] = ok(name, f"rule: naming {self.naming} applied to '{loc.raw}' ({src})")
        if not BIN_NAME_RULE.match(name):
            f["id"] = Value(name, f["id"].source, MISSING,
                            "LGM allows only A-Z, 0-9, '-' and '_' (max 40 characters)")
        f["aisle"] = ok(loc.aisle, src)
        if floor:
            f["level"] = ok(None, src, "floor storage")
            f["stack"] = ok(None, src, "floor storage")
        else:
            f["level"] = ok(loc.level, src)
            f["stack"] = ok(loc.slot, src, "customer's 'slot' = LGM 'stack'")
        area = self.area_of_aisle.get((loc.aisle or "").upper())
        if area:
            f["storageArea"] = ok(area, f"chat: aisle {loc.aisle} belongs to {area}")
        elif loc.zone_hint == "chilled":
            chill = next((a for a, r in self.model.areas.items()
                          if r["temperature"].value == "chilled"), None)
            f["storageArea"] = assumed(chill or "CHILL", f"rule: written as cold room in '{loc.raw}'")
        else:
            d = self.t["defaultArea"]["id"]
            f["storageArea"] = assumed(d, "template default", f"aisle {loc.aisle} not assigned to an area")
        bd = self.t["binDefaults"]
        if floor:
            f["maxWeight"] = ok(None, "rule: floor storage has no shelf load limit")
            f["weightUnit"] = ok(None, "rule: floor storage")
        else:
            learned = self.t.get("maxWeightByAisle", {}).get(loc.aisle)
            f["maxWeight"] = assumed(learned, f"template {self.t['template']}") if learned is not None \
                else assumed(bd["maxWeight"], "template default")
            f["weightUnit"] = assumed(bd["weightUnit"], "template default")
        self.model.bins[name] = Record(name, f)

    def build_stock(self, sheets: List[Sheet]):
        for sh in sheets:
            if sh.role not in ("stock", "stock_no_location"):
                continue
            for row in sh.rows:
                pid = _str(row.get("item_no"))
                id_value = None
                if pid:
                    id_value = ok(pid, row["item_no"].source)
                elif _str(row.get("description")):
                    pid = _str(row["description"])
                    id_value = assumed(pid, row["description"].source,
                                       "no item number in the file; the name is used as key")
                    row = dict(row, item_no=row["description"])
                if not pid:
                    continue
                rec = self._product(pid)
                if rec.fields.get("id") is None:
                    rec.fields["id"] = id_value
                    if self.has_product_list:
                        rec.fields["inProductList"] = missing(
                            row["item_no"].source, "in the stock list but not in the product list")
                self._product_fields_from_row(rec, row)

                loc, loc_src = self._location_of(row)
                f: Dict[str, Value] = {"product": ok(pid, row["item_no"].source)}
                f["bin"] = self._bin_for(loc, loc_src)

                qcell = row.get("quantity")
                qty, unit_text, qnote = parse_number(qcell.value if qcell else None)
                f["quantity"] = ok(qty, qcell.source, qnote) if qty is not None else \
                    missing(qcell.source if qcell else "no quantity column", qnote)

                ucell = row.get("unit")
                unit_word = unit_text or _str(ucell)
                iso = units.to_iso(unit_word)
                usrc = qcell.source if unit_text else (ucell.source if ucell else "no unit column")
                f["unit"] = ok(iso, usrc, f"written as '{unit_word}'") if iso else \
                    missing(usrc, f"unknown unit '{unit_word}'")

                dcell = row.get("use_by")
                if dcell is not None and dcell.value is not None:
                    d, dnote = parse_date(dcell.value)
                    f["bestBefore"] = ok(d, dcell.source, dnote) if d else missing(dcell.source, dnote)
                else:
                    f["bestBefore"] = Value(None, dcell.source if dcell else "no date column", OK,
                                            "no date given")
                key = f"{pid}@{f['bin'].value or loc.raw}"
                self.model.stock.append(Record(key, f))

    # ---------- completing products ----------
    def complete_products(self):
        chilled_words = self.t.get("chilledCategoryWords", [])
        perishable_words = self.t.get("perishableCategoryWords", [])
        base = self.t["productDefaults"]["baseUnit"]
        for pid, rec in self.model.products.items():
            f = rec.fields
            text = " ".join(str(v.value) for k, v in f.items()
                            if k in ("description", "category") and v and v.value)
            f.setdefault("description", missing(note="no description"))
            f.setdefault("baseUnit", assumed(base, "template default", "assumed sold per piece"))
            f.setdefault("packingUnit", missing(note="unit not given"))
            if "piecesPerPackingUnit" not in f:
                if f["packingUnit"].value == "PCE":
                    f["piecesPerPackingUnit"] = ok(1.0, "rule: counted in pieces")
                else:
                    f["piecesPerPackingUnit"] = missing(note="how many pieces are in one packing unit")
            if "grossWeightPerPackingUnitKg" not in f:
                f["grossWeightPerPackingUnitKg"] = missing(note="weight of one packing unit")
            if "storageCondition" not in f:
                stored_chilled = any(
                    s["product"].value == pid and s["bin"].value in self.model.bins and
                    self.model.areas.get(self.model.bins[s["bin"].value]["storageArea"].value) is not None and
                    self.model.areas[self.model.bins[s["bin"].value]["storageArea"].value]["temperature"].value == "chilled"
                    for s in self.model.stock)
                if stored_chilled:
                    f["storageCondition"] = assumed("chilled", "rule: stored in a chilled area")
                elif _words_in(text, chilled_words):
                    f["storageCondition"] = missing(
                        note="dairy product, likely chilled - not stated in any file")
                else:
                    f["storageCondition"] = assumed("ambient", "template default")
            dates = [s["bestBefore"] for s in self.model.stock
                     if s["product"].value == pid and s["bestBefore"].value is not None]
            if "bestBeforeTracking" in f:
                pass   # already known (S/4HANA shelf life or an answer)
            elif dates:
                f["bestBeforeTracking"] = assumed(True, f"rule: best-before dates in {dates[0].source}")
            elif _words_in(text, perishable_words):
                f["bestBeforeTracking"] = missing(note="perishable product, no best-before date in files")
            else:
                f["bestBeforeTracking"] = assumed(False, "rule: no dates in files")

            # stock lines of this product: pieces
        for s in self.model.stock:
            p = self.model.products[s["product"].value]
            ppu = p["piecesPerPackingUnit"]
            q = s["quantity"]
            if s["unit"].value == "PCE" and q.value is not None:
                s.fields["pieces"] = ok(q.value, "calculated: counted in pieces")
            elif CONFLICT in (ppu.status, p["packingUnit"].status):
                s.fields["pieces"] = missing(note="blocked: pieces per packing unit is in conflict")
            elif q.value is not None and ppu.value:
                same_unit = s["unit"].value == p["packingUnit"].value
                s.fields["pieces"] = ok(q.value * ppu.value, "calculated: quantity x pieces per unit") if same_unit \
                    else missing(note="stock unit differs from packing unit")
            else:
                s.fields["pieces"] = missing(note="blocked: needs pieces per packing unit")
            if s["bestBefore"].value is None and p["bestBeforeTracking"].status == MISSING:
                s.fields["bestBefore"] = missing(s["bestBefore"].source, "perishable product without date")

    # ---------- questions ----------
    def build_questions(self, rec: Optional[Reconciler] = None):
        qs: List[Question] = []
        n = 0
        matched = rec.match if rec else {}

        def add(about, field, text, suggestion=None, kind="missing", fix_in=None):
            nonlocal n
            n += 1
            qs.append(Question(f"Q{n}", about, field, text, suggestion, kind, fix_in))

        if rec:
            rec.conflict_questions(add)

        unit_name = lambda iso: (units.UNITS[iso].name.lower() if iso in units.UNITS else "packing unit")
        for pid, p in self.model.products.items():
            desc = p["description"].value or pid
            pu = unit_name(p["packingUnit"].value)
            if p.get("inProductList") and p["inProductList"].status == MISSING and pid not in matched:
                add(f"product {pid}", "inProductList",
                    f"{pid} is in your stock file but not in your product list. What is it?")
            need_pcs = p["piecesPerPackingUnit"].status == MISSING and p["packingUnit"].status != CONFLICT
            need_kg = p["grossWeightPerPackingUnitKg"].status == MISSING and pid not in matched
            if need_pcs and need_kg:
                add(f"product {pid}", "piecesPerPackingUnit, grossWeightPerPackingUnitKg",
                    f"How many pieces are in one {pu} of {desc}, and what does a full {pu} weigh in kg?")
            elif need_pcs:
                add(f"product {pid}", "piecesPerPackingUnit",
                    f"How many pieces are in one {pu} of {desc}?")
            elif need_kg:
                add(f"product {pid}", "grossWeightPerPackingUnitKg",
                    f"What does one full {pu} of {desc} weigh, in kg?")
            if p["storageCondition"].status == MISSING:
                add(f"product {pid}", "storageCondition",
                    f"Does {desc} need chilled storage?", "chilled, 2-8 °C")
            if p["bestBeforeTracking"].status == MISSING:
                add(f"product {pid}", "bestBeforeTracking",
                    f"Do you track best-before dates for {desc}?", "yes")
            if p["packingUnit"].status == MISSING:
                add(f"product {pid}", "packingUnit", f"Which unit do you count {desc} in? ({p['packingUnit'].note})")

        for s in self.model.stock:
            if s["bin"].status == MISSING:
                add(f"stock {s.key}", "bin",
                    f"Where exactly is {s['product'].value} stored? {s['bin'].note}")
            elif s["bin"].status == ASSUMED:
                add(f"stock {s.key}", "bin",
                    f"{s['product'].value} is on a floor area without a shelf. Use the bin '{s['bin'].value}'?",
                    s["bin"].value, "assumed")
            if s["quantity"].status == MISSING:
                add(f"stock {s.key}", "quantity", f"How much {s['product'].value} is stored here?")

        # grouped confirmations for template defaults
        grouped = defaultdict(list)
        for b in self.model.bins.values():
            if b["maxWeight"].status == ASSUMED:
                grouped[("maxWeight", b["aisle"].value)].append(b.key)
            if b["storageArea"].status == ASSUMED:
                grouped[("storageArea", b["aisle"].value, b["storageArea"].value)].append(b.key)
        for key, bins in sorted(grouped.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
            if key[0] == "maxWeight":
                add(f"aisle {key[1]}", "maxWeight",
                    f"Can a slot in aisle {key[1]} hold {self.t['binDefaults']['maxWeight']} kg? "
                    f"(template default, {len(bins)} bins)", str(self.t['binDefaults']['maxWeight']), "assumed")
            else:
                add(f"aisle {key[1]}", "storageArea",
                    f"Which storage area does aisle {key[1]} belong to? Assumed {key[2]}.", key[2], "assumed")
        no_number = [pid for pid, p in self.model.products.items() if p["id"].status == ASSUMED]
        if no_number:
            add("products", "id",
                f"{len(no_number)} products have no item number in your file (e.g. {no_number[0]}). "
                "Which product numbers do they have in your SAP system?")
        ambient = [pid for pid, p in self.model.products.items()
                   if p["storageCondition"].status == ASSUMED and p["storageCondition"].value == "ambient"]
        if ambient:
            add("products", "storageCondition",
                f"These products are assumed to be stored at room temperature: {', '.join(ambient)}. Correct?",
                "yes", "assumed")
        # escalation: after the agreed number of customer rounds, open items go to the consultant
        rounds = self.t.get("maxCustomerRounds", 3)
        self.model.round = int(self.chat.get("round", 1))
        if self.model.round >= rounds:
            for q in qs:
                q.owner = "consultant"
        self.model.questions = qs

    def build(self, paths: Iterable) -> WarehouseModel:
        sheets: List[Sheet] = []
        for p in paths:
            got, notes = read_file(p)
            sheets.extend(got)
            self.model.file_notes.extend(notes)
            if not got:
                self.model.file_notes.append(f"{Path(p).name}: no table with recognisable columns found")
            for sh in got:
                if sh.unmapped:
                    self.model.file_notes.append(
                        f"{sh.file} / {sh.name or 'sheet'}: columns not used: {', '.join(sh.unmapped)}")
        self.build_areas()
        self.build_products(sheets)
        self.build_stock(sheets)
        rec = Reconciler(self, self.s4)
        rec.apply_exclusions()        # products the customer chose to leave out
        if self.s4:
            rec.site()
            rec.match_products()
        rec.merge_products()          # S/4HANA values and conflicts; answers to product questions
        if self.s4:
            rec.s4_only_products()
        rec.apply_layout_answers()    # answers about bins, stock lines, room temperature
        self.complete_products()
        rec.apply_confirmations()     # "yes, room temperature is right" and similar
        rec.check_temperature()
        if self.s4:
            rec.check_stock()
        self.build_questions(rec)
        rec.unused_answers()
        return self.model


def build_model(paths: Iterable, template: Optional[dict] = None, chat: Optional[dict] = None,
                s4: Optional[S4Data] = None) -> WarehouseModel:
    return Builder(template or load_template(), chat, s4).build(paths)
