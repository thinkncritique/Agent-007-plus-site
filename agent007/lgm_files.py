"""Milestone 3, steps six and seven: LGM import files, the load plan, and export comparison.

Step six splits the blueprint in two:
  - import files in LGM's spreadsheet templates, numbered in load order, and
  - a short manual entry list for what LGM cannot import (storage areas, packing stations,
    the express cut-off rule).
Step seven compares LGM's own exports with the blueprint after every step. Only a match opens
the next step ("first the cold room, then the shelf, then the bottle").

LGM has no public setup API, so a person runs every import. Agent 007+ never writes to LGM.

Column names: storage bins (template v2.2) and fixed bins (template v2.0) as seen in the LGM
playground; the organisational model as in its template. The stock upload template could not be
downloaded in the playground (not authorised), so its columns are an assumption: VERIFY. When the
real templates are given (--lgm-templates), the files are filled into them by column name instead.
Export formats follow the playground exports (e.g. "1010 (Warehouse created by E2E tests)",
"ID\\nDescription" in one cell).
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import openpyxl

from .model import WarehouseModel

BIN_COLUMNS = ["Storage Bin", "Description", "Warehouse", "Storage Area", "Aisle", "Stack", "Level",
               "X Coordinate", "Y Coordinate", "Z Coordinate", "Length", "Width", "Height", "Dimension Unit",
               "Maximum Weight", "Weight Unit", "Maximum Volume", "Volume Unit", "Pick Path Sequence"]
FIXED_BIN_COLUMNS = ["Warehouse", "Plant", "Product", "Storage Bin", "Minimum Quantity", "Maximum Quantity",
                     "Unit of Measure"]
STOCK_COLUMNS = ["Warehouse", "Storage Bin", "Product", "Quantity", "Unit of Measure", "Stock Type", "Plant",
                 "Storage Location", "Batch", "Best-Before Date"]  # VERIFY: template not downloadable
ORG_SHEETS = {  # sheet name -> (entity title, columns), as in the organisational model template
    "Sites": ("Sites", ["displayId", "name", "createdAt", "createdBy"]),
    "Warehouses": ("Warehouses", ["displayId", "name", "site_displayId", "createdAt", "createdBy"]),
    "StorageLocationToWarehouseAssig": ("StorageLocationToWarehouseAssignments",
                                        ["storageLocation_displayId", "warehouse_displayId",
                                         "storageLocation_plant_displayId", "createdAt", "createdBy"]),
}
TEXT_COLUMNS = {"Storage Bin", "Aisle", "Stack", "Level", "Product", "Plant", "Storage Location", "Stock Type",
                "Warehouse", "displayId", "warehouse_displayId", "storageLocation_displayId",
                "storageLocation_plant_displayId", "site_displayId"}


@dataclass
class Step:
    no: int
    kind: str              # import | manual
    title: str
    app: str
    file: Optional[str] = None
    entries: List[dict] = field(default_factory=list)
    verify: str = ""       # which export proves the step
    expected: int = 0

    def to_dict(self):
        return {"no": self.no, "kind": self.kind, "title": self.title, "app": self.app, "file": self.file,
                "entries": self.entries, "verify": self.verify, "expected": self.expected}


# ---------- what goes to LGM ----------

def rows_for(model: WarehouseModel) -> Dict[str, list]:
    s = model.site
    wh, plant = s["warehouse"].value, s["plant"].value
    sloc = s["storageLocation"].value if s.get("storageLocation") else None
    site_id = model.settings["siteId"].value
    org = {
        "Sites": [{"displayId": site_id, "name": s["name"].value}],
        "Warehouses": [{"displayId": wh, "name": s["name"].value, "site_displayId": site_id}],
        "StorageLocationToWarehouseAssig": [{"storageLocation_displayId": sloc, "warehouse_displayId": wh,
                                             "storageLocation_plant_displayId": plant}],
    }
    areas = [{"Warehouse": wh, "Storage Area ID": a.key, "Description": a["description"].value,
              "note": f"temperature: {a['temperature'].value} (LGM has no temperature field; keep it in the description)"}
             for a in model.areas.values()]
    bins = [{"Storage Bin": b.key, "Description": None, "Warehouse": wh, "Storage Area": b["storageArea"].value,
             "Aisle": b["aisle"].value, "Stack": b["stack"].value, "Level": b["level"].value,
             "Maximum Weight": b["maxWeight"].value, "Weight Unit": b["weightUnit"].value}
            for b in model.bins.values()]
    work_centers = [{"Warehouse": wh, "Work Center": w.key, "Description": w["description"].value,
                     "Buffer Bin": w["bufferBin"].value, "Processing Bin": w["processingBin"].value}
                    for w in model.work_centers.values()]
    fixed = [{"Warehouse": wh, "Plant": f["plant"].value, "Product": f["product"].value, "Storage Bin": f["bin"].value,
              "Minimum Quantity": f["minQuantity"].value, "Maximum Quantity": f["maxQuantity"].value,
              "Unit of Measure": None} for f in model.fixed_bins]
    stock = [{"Warehouse": wh, "Storage Bin": x["bin"].value, "Product": x["product"].value,
              "Quantity": x["quantity"].value, "Unit of Measure": x["unit"].value, "Stock Type": x["stockType"].value,
              "Plant": x["plant"].value, "Storage Location": x["storageLocation"].value, "Batch": None,
              "Best-Before Date": x["bestBefore"].value} for x in model.stock_upload]
    cut = model.settings.get("expressCutOff")
    rules = [{"Warehouse": wh, "Rule": "Express orders before the cut-off leave the same day",
              "Cut-off": cut.value, "note": "VERIFY: which rule set in Define Processing Rules / processing variant holds the cut-off"}] \
        if cut is not None and cut.value else []
    return {"org": org, "areas": areas, "bins": bins, "workCenters": work_centers, "fixed": fixed,
            "stock": stock, "rules": rules}


def load_plan(model: WarehouseModel) -> List[Step]:
    r = rows_for(model)
    steps = [
        Step(1, "import", "Organisational model: site, warehouse, storage location", "Import Organizational Model",
             "01_organizational_model.xlsx", verify="organizational model export (Warehouses)", expected=1),
        Step(2, "manual", "Storage areas (first the cold room)", "Manage Storage Areas",
             entries=r["areas"], verify="Manage Storage Areas export", expected=len(r["areas"])),
        Step(3, "import", "Storage bins (then the shelf)", "Manage Storage Bins > Import",
             "03_storage_bins.xlsx", verify="Manage Storage Bins export", expected=len(r["bins"])),
        Step(4, "manual", "Packing stations", "Manage Warehouse Layout > Packing Work Centers",
             entries=r["workCenters"], verify="Packing Work Centers export", expected=len(r["workCenters"])),
        Step(5, "import", "Fixed bin assignments (where each product is put away)",
             "Manage Fixed Bin Assignments > Import", "05_fixed_bin_assignments.xlsx",
             verify="Fixed Bin Assignments export", expected=len(r["fixed"])),
        Step(6, "import", "Stock (then the bottle)", "Upload Stock > Upload, Validate, Post (locally only)",
             "06_stock_upload.xlsx", verify="Manage Stock export (VERIFY format)", expected=len(r["stock"])),
    ]
    if r["rules"]:
        steps.append(Step(7, "manual", "Express cut-off rule", "Define Processing Rules",
                          entries=r["rules"], verify="confirmation by the person who entered it", expected=1))
    return steps


# ---------- writing ----------

def _sheet(ws, columns, rows, title=None):
    if title:
        ws.append([title] + [None] * (len(columns) - 1))
    ws.append(columns)
    for row in rows:
        ws.append([row.get(c) for c in columns])
    for idx, c in enumerate(columns, start=1):
        if c in TEXT_COLUMNS:
            for (cell,) in ws.iter_rows(min_row=2, min_col=idx, max_col=idx):
                if cell.value is not None:
                    cell.value = str(cell.value)
                cell.number_format = "@"   # text: Excel cannot drop the leading zero


def _fill_template(path: Path, rows: list, out: Path) -> bool:
    """Fill a real LGM template by column name. Returns False if the header was not found."""
    wb = openpyxl.load_workbook(path)
    for ws in wb.worksheets:
        for r in ws.iter_rows(min_row=1, max_row=15):
            names = [str(c.value).strip() if c.value else None for c in r]
            keys = set(rows[0]) if rows else set()
            if len(keys & set(n for n in names if n)) >= 3:
                start = r[0].row + 1
                for i, row in enumerate(rows):
                    for j, n in enumerate(names):
                        if n in row:
                            cell = ws.cell(start + i, j + 1, None if row[n] is None else
                                           (str(row[n]) if n in TEXT_COLUMNS else row[n]))
                            if n in TEXT_COLUMNS:
                                cell.number_format = "@"
                wb.save(out)
                return True
    return False


def write_import_files(model: WarehouseModel, out_dir, templates_dir=None) -> List[Step]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    r = rows_for(model)
    tdir = Path(templates_dir) if templates_dir else None
    used_templates = []

    def write(name, columns, rows, template_glob=None):
        if tdir and template_glob:
            for t in sorted(tdir.glob(template_glob)):
                if _fill_template(t, rows, out / name):
                    used_templates.append(f"{name} filled into {t.name}")
                    return
        wb = openpyxl.Workbook()
        _sheet(wb.active, columns, rows)
        wb.active.title = name.split("_", 1)[1].rsplit(".", 1)[0][:31]
        wb.save(out / name)

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sheet, (title, cols) in ORG_SHEETS.items():
        _sheet(wb.create_sheet(sheet), cols, r["org"][sheet], title)
    wb.save(out / "01_organizational_model.xlsx")
    write("03_storage_bins.xlsx", BIN_COLUMNS, r["bins"], "*[Bb]in*[Tt]emplate*.xlsx")
    write("05_fixed_bin_assignments.xlsx", FIXED_BIN_COLUMNS, r["fixed"], "*[Ff]ixed*.xlsx")
    write("06_stock_upload.xlsx", STOCK_COLUMNS, r["stock"], "*[Ss]tock*.xlsx")

    steps = load_plan(model)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Load plan"
    ws.append(["Step", "Type", "What", "LGM app", "File", "Check afterwards", "Expected"])
    for s in steps:
        ws.append([s.no, s.kind, s.title, s.app, s.file or "manual entry list", s.verify, s.expected])
    ws2 = wb.create_sheet("Manual entries")
    ws2.append(["Step", "LGM app", "Field", "Value"])
    for s in steps:
        if s.kind == "manual":
            for e in s.entries:
                for k, v in e.items():
                    ws2.append([s.no, s.app, k, v])
                ws2.append([])
    wb.save(out / "00_load_plan_and_manual_entries.xlsx")

    md = [f"# Load plan for warehouse {model.site['warehouse'].value}", "",
          "Run the steps in this order. After each step, export the list in LGM and let Agent 007+ compare it",
          "with the blueprint (`python -m agent007 verify`). Only a match opens the next step.", ""]
    for s in steps:
        md.append(f"## Step {s.no}: {s.title}")
        md.append(f"- LGM app: **{s.app}**")
        md.append(f"- {'File: `' + s.file + '`' if s.file else 'Enter by hand:'}")
        for e in s.entries:
            md.append("  - " + ", ".join(f"{k}: {v}" for k, v in e.items() if v is not None))
        md.append(f"- Check afterwards: {s.verify} (expected: {s.expected})")
        md.append("")
    if used_templates:
        md += ["Filled into the real LGM templates: " + "; ".join(used_templates), ""]
    (out / "00_load_plan.md").write_text("\n".join(md), encoding="utf-8")
    (out / "load_plan.json").write_text(json.dumps([s.to_dict() for s in steps], indent=2, ensure_ascii=False,
                                                   default=str), encoding="utf-8")
    return steps


# ---------- reading LGM exports ----------

def _first_line(v) -> Optional[str]:
    return None if v is None else str(v).split("\n")[0].strip()


def _code(v) -> Optional[str]:
    """'1010 (Warehouse created by E2E tests)' -> '1010';  'ID\\nDescription' -> 'ID'."""
    t = _first_line(v)
    return t.split(" (")[0].strip() if t else None


def _table(path: Path, key: str):
    """Rows of the first sheet whose header contains `key`, as dicts."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        for i, r in enumerate(rows[:10]):
            names = [str(c).strip() if c is not None else None for c in r]
            if key in names:
                return [dict(zip(names, x)) for x in rows[i + 1:]]
    return None


EXPORT_KEYS = {  # kind -> (header that identifies the export, key column)
    "areas": ("Storage Area", "Storage Area"),
    "bins": ("Storage Bin", "Storage Bin"),
    "fixed": ("Minimum Product Quantity", "Product"),
    "workCenters": ("Work Center", "Work Center"),
    "stock": ("Quantity", "Product"),
}


def read_exports(folder) -> Dict[str, list]:
    """Find LGM exports in a folder by their columns. Returns kind -> list of row dicts."""
    found: Dict[str, list] = {}
    for p in sorted(Path(folder).glob("*.xlsx")):
        try:
            wb = openpyxl.load_workbook(p, read_only=True)
        except Exception:
            continue
        if "Warehouses" in wb.sheetnames:
            org = {}
            for sheet in ("Warehouses", "StorageLocationToWarehouseAssig"):
                if sheet in wb.sheetnames:
                    rows = list(wb[sheet].iter_rows(values_only=True))
                    cols = [str(c) if c else None for c in rows[1]] if len(rows) > 1 else []
                    org[sheet] = [dict(zip(cols, r)) for r in rows[2:] if any(x is not None for x in r)]
            found["org"] = [org]
            continue
        for kind, (marker, _key) in [("fixed", EXPORT_KEYS["fixed"]), ("workCenters", EXPORT_KEYS["workCenters"]),
                                     ("stock", EXPORT_KEYS["stock"]), ("bins", EXPORT_KEYS["bins"]),
                                     ("areas", EXPORT_KEYS["areas"])]:
            if kind in found:
                continue
            rows = _table(p, marker)
            if rows is not None:
                found[kind] = rows
                break
    return found


# ---------- comparing (step seven) ----------

def _norm(v) -> str:
    t = "" if v is None else str(v).strip().upper()
    if t.isdigit():
        return t.lstrip("0") or "0"
    return t


def compare(model: WarehouseModel, exports: Dict[str, list], confirmations: Optional[dict] = None) -> List[dict]:
    """Step-by-step comparison of LGM's exports with the blueprint. A failed step blocks the rest."""
    confirmations = confirmations or {}
    wh = str(model.site["warehouse"].value)
    r = rows_for(model)
    results, blocked = [], False
    for step in load_plan(model):
        res = {"step": step.no, "title": step.title, "expected": step.expected, "found": 0,
               "missing": [], "extra": [], "different": [], "status": "match", "note": None}
        if blocked:
            res.update(status="blocked", note="an earlier step does not match yet")
            results.append(res)
            continue
        if step.no == 1:
            org = (exports.get("org") or [None])[0]
            if org is None:
                res.update(status="no export", note="export the organisational model after the import")
            else:
                whs = {_code(x.get("displayId")) for x in org.get("Warehouses", [])}
                asg = {(_code(x.get("storageLocation_displayId")), _code(x.get("warehouse_displayId")),
                        _code(x.get("storageLocation_plant_displayId")))
                       for x in org.get("StorageLocationToWarehouseAssig", [])}
                want = r["org"]["StorageLocationToWarehouseAssig"][0]
                res["found"] = int(wh in whs)
                if wh not in whs:
                    res["missing"].append(f"warehouse {wh}")
                if (str(want["storageLocation_displayId"]), wh, str(want["storageLocation_plant_displayId"])) not in asg:
                    res["missing"].append(f"storage location {want['storageLocation_displayId']} of plant "
                                          f"{want['storageLocation_plant_displayId']} -> warehouse {wh}")
        elif step.no == 7:
            c = confirmations.get("step7")
            if c:
                res.update(found=1, note=f"confirmed by {c['by']} on {c['at']}")
            else:
                res.update(status="to confirm", note="no export: the person who enters the rule confirms it")
        else:
            kind = {2: "areas", 3: "bins", 4: "workCenters", 5: "fixed", 6: "stock"}[step.no]
            rows = exports.get(kind)
            if rows is None:
                res.update(status="no export", note=f"export needed: {step.verify}")
            else:
                mine = [x for x in rows if _code(x.get("Warehouse")) == wh] if any("Warehouse" in x for x in rows) else rows
                _compare_rows(kind, r, mine, res)
        if res["status"] == "match" and (res["missing"] or res["different"]):
            res["status"] = "mismatch"
        if res["status"] != "match":
            blocked = True
        results.append(res)
    return results


def _compare_rows(kind, planned, rows, res):
    if kind == "areas":
        want = {a["Storage Area ID"] for a in planned["areas"]}
        got = {_code(x.get("Storage Area")) for x in rows if x.get("Storage Area")}
    elif kind == "workCenters":
        want = {w["Work Center"]: w for w in planned["workCenters"]}
        got_rows = {_code(x.get("Work Center")): x for x in rows if x.get("Work Center")}
        for k, w in want.items():
            g = got_rows.get(k)
            if g:
                for f in ("Buffer Bin", "Processing Bin"):
                    if _norm(g.get(f)) != _norm(w[f]):
                        res["different"].append(f"{k}: {f} is {g.get(f)}, planned {w[f]}")
        want, got = set(want), set(got_rows)
    elif kind == "bins":
        want_rows = {b["Storage Bin"]: b for b in planned["bins"]}
        got_rows = {_code(x.get("Storage Bin")): x for x in rows if x.get("Storage Bin")}
        lost_zero = 0
        for k, b in want_rows.items():
            g = got_rows.get(k)
            if not g:
                continue
            if _code(g.get("Storage Area")) != b["Storage Area"]:
                res["different"].append(f"{k}: storage area {_code(g.get('Storage Area'))}, planned {b['Storage Area']}")
            for f in ("Aisle", "Stack", "Level"):
                if _norm(g.get(f)) != _norm(b[f]):
                    res["different"].append(f"{k}: {f} {g.get(f)}, planned {b[f]}")
                elif b[f] is not None and str(g.get(f)) != str(b[f]):
                    lost_zero += 1
        if lost_zero:
            res["note"] = f"{lost_zero} values lost their leading zero in LGM (same number, shown without zero)"
        want, got = set(want_rows), set(got_rows)
    elif kind == "fixed":
        want = {(str(f["Product"]), f["Storage Bin"]) for f in planned["fixed"]}
        got = {(_code(x.get("Product")), _code(x.get("Storage Bin"))) for x in rows if x.get("Product")}
    else:  # stock
        want_q = {(str(s["Product"]), s["Storage Bin"]): s["Quantity"] for s in planned["stock"]}
        got_q = {}
        for x in rows:
            if x.get("Product"):
                k = (_code(x.get("Product")), _code(x.get("Storage Bin")))
                got_q[k] = got_q.get(k, 0) + float(x.get("Quantity") or 0)
        for k, q in want_q.items():
            if k in got_q and abs(got_q[k] - float(q or 0)) > 1e-6:
                res["different"].append(f"{k[0]} on {k[1]}: {got_q[k]:g} in LGM, planned {q:g}")
        want, got = set(want_q), set(got_q)
    res["found"] = len(want & got)
    res["missing"] += sorted(" / ".join(k) if isinstance(k, tuple) else k for k in want - got)
    res["extra"] = sorted(" / ".join(k) if isinstance(k, tuple) else str(k) for k in got - want)[:20]


# ---------- a simulated LGM for the demo and the tests ----------

def simulate_exports(model: WarehouseModel, out_dir, drop_bin: Optional[str] = None,
                     upto_step: int = 7) -> Path:
    """Write the exports LGM would show after a correct import - SIMULATED, for the demo only.
    drop_bin leaves one bin out, to show what a mismatch looks like."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    r = rows_for(model)
    wh = f"{model.site['warehouse'].value} ({model.site['name'].value})"
    (out / "README.txt").write_text(
        "SIMULATED LGM exports, made by Agent 007+ from its own import files for the demo.\n"
        "They are not from a real LGM system. In a real setup, export these lists in LGM after each step.\n",
        encoding="utf-8")

    def export(name, cols, rows):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "SAPUI5 Export"
        ws.append(cols)
        ws.append([wh if c == "Warehouse" else None for c in cols])  # group row, as in LGM exports
        for x in rows:
            ws.append([x.get(c) for c in cols])
        wb.save(out / name)

    if upto_step >= 1:
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        for sheet, (title, cols) in ORG_SHEETS.items():
            if sheet != "Sites":
                _sheet(wb.create_sheet(sheet), cols, r["org"][sheet], title)
        wb.save(out / "OrganizationalModel_SIMULATED.xlsx")
    if upto_step >= 2:
        export("Storage_Areas_SIMULATED.xlsx", ["Storage Area", "Warehouse"],
               [{"Storage Area": f"{a['Storage Area ID']}\n{a['Description']}", "Warehouse": wh} for a in r["areas"]])
    if upto_step >= 3:
        export("Storage_Bins_SIMULATED.xlsx", ["Storage Bin", "Storage Area", "Warehouse", "Aisle", "Stack", "Level"],
               [dict(b, Warehouse=wh) for b in r["bins"] if b["Storage Bin"] != drop_bin])
    if upto_step >= 4:
        export("Packing_Work_Centers_SIMULATED.xlsx", ["Work Center", "Warehouse", "Buffer Bin", "Processing Bin",
                                                        "Default Print Queue"],
               [{"Work Center": f"{w['Work Center']}\n{w['Description']}", "Warehouse": wh,
                 "Buffer Bin": w["Buffer Bin"], "Processing Bin": w["Processing Bin"]} for w in r["workCenters"]])
    if upto_step >= 5:
        export("Assignments_SIMULATED.xlsx", ["Product", "Storage Bin", "Plant", "Minimum Product Quantity",
                                              "Maximum Product Quantity"],
               [{"Product": f"{f['Product']} ({f['Product']})", "Storage Bin": f["Storage Bin"],
                 "Plant": f"{f['Plant']} (Plant {f['Plant']})"} for f in r["fixed"]])
    if upto_step >= 6:
        export("Stock_SIMULATED.xlsx", ["Product", "Storage Bin", "Warehouse", "Quantity", "Unit", "Stock Type"],
               [{"Product": s["Product"], "Storage Bin": s["Storage Bin"], "Warehouse": wh, "Quantity": s["Quantity"],
                 "Unit": s["Unit of Measure"], "Stock Type": s["Stock Type"]} for s in r["stock"]])
    return out
