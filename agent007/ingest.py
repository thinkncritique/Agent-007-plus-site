"""Read warehouse managers' files (.xlsx, .csv) into rows with canonical column names.

Every value keeps a pointer to where it came from (file, sheet, row), so the model
can label its source.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import openpyxl

# canonical field -> header spellings seen in English and German files (lower case, no punctuation)
COLUMN_SYNONYMS: Dict[str, List[str]] = {
    "item_no": ["item no", "item number", "item", "sku", "stock keeping unit sku", "part number",
                "product id", "product", "artikelnr", "artikelnummer", "artikel", "material",
                "materialnummer"],
    "description": ["item name", "item description", "description", "product name",
                    "product description", "name", "bezeichnung", "artikelbezeichnung", "beschreibung"],
    "category": ["category", "item category", "product category", "warengruppe", "kategorie"],
    "supplier": ["supplier", "vendor", "purchased from", "lieferant"],
    "location": ["location", "stock location", "item location", "bin location", "storage location",
                 "shelf bin", "item shelf bin", "bin", "platz", "lagerplatz", "lagerort"],
    "area": ["area", "item area", "zone", "bereich", "lagerbereich"],
    "aisle": ["aisle", "regal", "gang", "rack"],
    "level": ["level", "shelf", "ebene"],
    "slot": ["slot", "fach", "position", "stack"],
    "quantity": ["qty in stock", "quantity on hand", "stock quantity", "current stock level", "qty",
                 "quantity", "menge", "bestand", "on hand"],
    "unit": ["unit", "uom", "unit of measure", "einheit", "me", "mengeneinheit"],
    "pieces_per_unit": ["pieces per unit", "pcs per unit", "units per case", "inhalt",
                        "stueck je einheit", "stück je einheit"],
    "weight_per_unit": ["gross weight per unit kg", "gross weight per unit", "weight per unit kg",
                        "weight kg", "weight", "gewicht je einheit kg", "gewicht je einheit",
                        "gewicht", "bruttogewicht"],
    "storage_condition": ["storage condition", "storage conditions", "temperature", "lagerbedingung",
                          "lagerbedingungen", "temperatur"],
    "use_by": ["use by date", "use by", "best before", "best before date", "expiry date",
               "expiration date", "expiry", "mhd", "mindesthaltbarkeitsdatum"],
    "reorder_level": ["reorder level", "reorder point", "meldebestand"],
    "note": ["notes", "note", "remarks", "comment", "bemerkung", "bemerkungen", "notiz"],
}


def _norm_header(text) -> str:
    s = unicodedata.normalize("NFC", str(text)).lower()
    s = re.sub(r"[().:/\\_\-]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_HEADER_LOOKUP = {}
for _field, _words in COLUMN_SYNONYMS.items():
    for _w in _words:
        _HEADER_LOOKUP.setdefault(_norm_header(_w), _field)


def map_header(text) -> Optional[str]:
    if text is None or str(text).strip() == "":
        return None
    return _HEADER_LOOKUP.get(_norm_header(text))


@dataclass
class Cell:
    value: object
    source: str  # e.g. "file:Stock.csv, row 2"


@dataclass
class Sheet:
    file: str
    name: str
    columns: Dict[str, str]  # canonical field -> original header
    unmapped: List[str]
    rows: List[Dict[str, Cell]] = field(default_factory=list)

    @property
    def role(self) -> str:
        cols = set(self.columns)
        if "quantity" in cols and ({"location", "aisle"} & cols):
            return "stock"
        if "quantity" in cols:
            return "stock_no_location"
        if "item_no" in cols:
            return "products"
        return "unknown"


def _source(file: str, sheet: Optional[str], row: int) -> str:
    where = f"{sheet} row {row}" if sheet else f"row {row}"
    return f"file:{file}, {where}"


def _find_header_row(rows: List[Tuple], max_scan: int = 15) -> Optional[int]:
    """Index of the first row with at least two recognised column names."""
    for i, row in enumerate(rows[:max_scan]):
        hits = {map_header(v) for v in row} - {None}
        if len(hits) >= 2:
            return i
    return None


def _sheet_from_rows(file: str, sheet_name: Optional[str], rows: List[Tuple],
                     first_row_number: int = 1) -> Optional[Sheet]:
    h = _find_header_row(rows)
    if h is None:
        return None
    headers = rows[h]
    columns: Dict[str, str] = {}
    index: Dict[int, str] = {}
    unmapped: List[str] = []
    for i, head in enumerate(headers):
        canon = map_header(head)
        if canon and canon not in columns:
            columns[canon] = str(head)
            index[i] = canon
        elif head not in (None, ""):
            unmapped.append(str(head))
    sheet = Sheet(file=file, name=sheet_name or "", columns=columns, unmapped=unmapped)
    for offset, row in enumerate(rows[h + 1:], start=h + 1):
        if all(v in (None, "") for v in row):
            continue
        if len({map_header(v) for v in row} - {None}) >= 2:
            continue  # a repeated header row inside the table
        rownum = first_row_number + offset
        rec = {}
        for i, canon in index.items():
            value = row[i] if i < len(row) else None
            if isinstance(value, str):
                value = unicodedata.normalize("NFC", value).strip()
                if value == "":
                    value = None
            rec[canon] = Cell(value, _source(file, sheet_name, rownum))
        sheet.rows.append(rec)
    return sheet


def read_xlsx(path: Path) -> List[Sheet]:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    sheets = []
    for ws in wb.worksheets:
        if ws.title.strip().lower() in {"readme", "read me", "instructions", "introduction"}:
            continue
        rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
        sheet = _sheet_from_rows(path.name, ws.title, rows)
        if sheet:
            sheets.append(sheet)
    return sheets


def read_csv_bytes(name: str, data: bytes) -> Tuple[List[Sheet], List[str]]:
    notes = []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
        notes.append(f"{name}: not UTF-8, read as Windows-1252 - check umlauts")
    dialect = csv.Sniffer().sniff(text[:2000], delimiters=";,\t")
    rows = [tuple(r) for r in csv.reader(io.StringIO(text), dialect)]
    sheet = _sheet_from_rows(name, None, rows)
    return ([sheet] if sheet else []), notes


def read_file(path) -> Tuple[List[Sheet], List[str]]:
    path = Path(path)
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        return read_xlsx(path), []
    if path.suffix.lower() in {".csv", ".txt"}:
        return read_csv_bytes(path.name, path.read_bytes())
    return [], [f"{path.name}: file type not supported yet"]


# ---------- value normalisation ----------

_NUM = re.compile(r"^\s*(-?\d[\d.,\s]*\d|-?\d)\s*(.*)$")


def parse_number(value) -> Tuple[Optional[float], Optional[str], Optional[str]]:
    """Returns (number, trailing text, note). Handles '9,0', '1.234,5', '10.4', '6 Kisten'."""
    if value is None:
        return None, None, None
    if isinstance(value, bool):
        return None, None, "not a number"
    if isinstance(value, (int, float)):
        return float(value), None, None
    m = _NUM.match(str(value))
    if not m:
        return None, None, f"'{value}' is not a number"
    num, rest = m.group(1).replace(" ", ""), m.group(2).strip() or None
    notes = []
    if "," in num and "." in num:
        # the separator that comes last is the decimal separator
        if num.rfind(",") > num.rfind("."):
            num = num.replace(".", "").replace(",", ".")
            notes.append(f"German number format in '{value}'")
        else:
            num = num.replace(",", "")
    elif "," in num:
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+", num):
            num = num.replace(",", "")
            notes.append(f"'{value}' read with a thousands separator - check")
        else:
            num = num.replace(",", ".")
            notes.append(f"decimal comma in '{value}'")
    elif num.count(".") > 1:
        num = num.replace(".", "")
        notes.append(f"'{value}' read with thousands separators - check")
    if rest:
        notes.append(f"unit typed into the number: '{value}'")
    try:
        return float(num), rest, "; ".join(notes) or None
    except ValueError:
        return None, None, f"'{value}' is not a number"


def parse_date(value) -> Tuple[Optional[dt.date], Optional[str]]:
    if value is None:
        return None, None
    if isinstance(value, dt.datetime):
        return value.date(), None
    if isinstance(value, dt.date):
        return value, None
    s = str(value).strip()
    for fmt, note in (("%Y-%m-%d", None), ("%d.%m.%Y", "German date text"),
                      ("%d.%m.%y", "German date text"), ("%d/%m/%Y", "date text")):
        try:
            return dt.datetime.strptime(s, fmt).date(), note
        except ValueError:
            continue
    return None, f"could not read date '{s}'"
