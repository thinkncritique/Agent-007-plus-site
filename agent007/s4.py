"""Read master data and stock from SAP S/4HANA (read only).

LGM itself gets products, business partners, units and batches from S/4HANA by replication;
they are display-only in LGM. Agent 007+ therefore reads the same S/4HANA data *before* the
setup, so the warehouse model uses the product numbers, units and plants LGM will see.

Two sources with the same interface:

  MockS4(folder)   - OData V2 JSON files (s4_products.json, s4_stock.json, s4_plants.json),
                     used for tests and the demo. Built by make_s4_mock.py.
  ODataS4(url,...) - a real system via the standard APIs (HTTP GET only, never writes):
                       API_PRODUCT_SRV / A_Product   (expanded: descriptions, units, plant, storage)
                       API_MATERIAL_STOCK_SRV / A_MatlStkInAcctMod
                     NOT TESTED against a real system yet (no system access in the project).

Field names come from the SAP Business Accelerator Hub documentation of these APIs. Plant
data in the mock is a simplified shape (marked VERIFY): a real system would use an
organisational-data API or the LGM organisational-model export.
"""
from __future__ import annotations

import base64
import json
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from . import units

# S/4HANA internal / commercial unit codes seen in API responses -> ISO codes
S4_UNIT_TO_ISO = {"PC": "PCE", "ST": "PCE", "EA": "EA", "CR": "CR", "KI": "CR", "CRT": "CR",
                  "TRY": "PU", "BOX": "BX", "CS": "CS", "PAL": "PF", "BAG": "BG", "KG": "KGM"}


def s4_unit_iso(code: Optional[str]) -> Optional[str]:
    if not code:
        return None
    return S4_UNIT_TO_ISO.get(code.upper()) or units.to_iso(code)


def _num(text) -> Optional[float]:
    try:
        n = float(text)
    except (TypeError, ValueError):
        return None
    return n


@dataclass
class S4Unit:
    iso: str
    code: str               # as S/4HANA returned it
    base_per_unit: float    # how many base units one of this unit contains


@dataclass
class S4Product:
    number: str                         # S/4HANA product number = LGM product
    old_id: Optional[str]               # ProductOldID: often the customer's legacy item number
    description: Optional[str]
    gtin: Optional[str]
    base_unit: Optional[str]            # ISO
    gross_weight_per_base: Optional[float]
    weight_unit: Optional[str]
    units: Dict[str, S4Unit] = field(default_factory=dict)  # by ISO, without the base unit
    temperature_condition: Optional[str] = None
    total_shelf_life_days: Optional[int] = None
    plants: List[str] = field(default_factory=list)
    deleted: bool = False
    uri: str = ""

    def ref(self) -> str:
        return f"S/4HANA product {self.number}"


@dataclass
class S4Plant:
    plant: str
    name: Optional[str]
    city: Optional[str]
    storage_locations: Dict[str, str] = field(default_factory=dict)


@dataclass
class S4Data:
    system: str
    products: Dict[str, S4Product]
    plants: Dict[str, S4Plant]
    stock: Dict[tuple, float]  # (product, plant, storage location) -> quantity in base unit

    def by_old_id(self) -> Dict[str, S4Product]:
        return {p.old_id.upper(): p for p in self.products.values() if p.old_id}

    def stock_in_plant(self, product: str, plant: str) -> Optional[float]:
        rows = [q for (p, pl, _sl), q in self.stock.items() if p == product and pl == plant]
        return sum(rows) if rows else None


# ---------- parsing OData V2 payloads ----------

def _results(payload) -> list:
    d = payload.get("d", payload)
    if isinstance(d, dict) and "results" in d:
        return d["results"]
    return d if isinstance(d, list) else [d]


def parse_products(payload) -> Dict[str, S4Product]:
    out: Dict[str, S4Product] = {}
    for r in _results(payload):
        num = r["Product"]
        descs = _results(r.get("to_Description") or {"results": []})
        desc = next((d["ProductDescription"] for d in descs if d.get("Language") == "EN"), None) or \
            (descs[0]["ProductDescription"] if descs else None)
        base = s4_unit_iso(r.get("BaseUnit"))
        p = S4Product(
            number=num,
            old_id=(r.get("ProductOldID") or "").strip() or None,
            description=desc,
            gtin=(r.get("ProductStandardID") or "").strip() or None,
            base_unit=base,
            gross_weight_per_base=_num(r.get("GrossWeight")) or None,  # 0.000 = not maintained
            weight_unit=r.get("WeightUnit") or None,
            deleted=bool(r.get("IsMarkedForDeletion")),
            uri=(r.get("__metadata") or {}).get("uri", ""),
        )
        for u in _results(r.get("to_ProductUnitsOfMeasure") or {"results": []}):
            iso = s4_unit_iso(u.get("AlternativeUnit"))
            num_, den = _num(u.get("QuantityNumerator")), _num(u.get("QuantityDenominator")) or 1
            if iso and iso != base and num_:
                p.units[iso] = S4Unit(iso, u["AlternativeUnit"], num_ / den)
        st = r.get("to_ProductStorage") or {}
        p.temperature_condition = (st.get("TemperatureConditionInd") or "").strip() or None
        shelf = _num(st.get("TotalShelfLife"))
        p.total_shelf_life_days = int(shelf) if shelf is not None else None
        p.plants = [pl["Plant"] for pl in _results(r.get("to_Plant") or {"results": []})
                    if not pl.get("IsMarkedForDeletion")]
        out[num] = p
    return out


def parse_stock(payload) -> Dict[tuple, float]:
    out: Dict[tuple, float] = {}
    for r in _results(payload):
        if r.get("InventoryStockType", "01") != "01" or r.get("InventorySpecialStockType"):
            continue  # only unrestricted, non-special stock
        key = (r["Material"], r["Plant"], r.get("StorageLocation") or "")
        out[key] = out.get(key, 0.0) + (_num(r.get("MatlWrhsStkQtyInMatlBaseUnit")) or 0.0)
    return out


def parse_plants(payload) -> Dict[str, S4Plant]:
    out = {}
    for r in _results(payload):
        out[r["Plant"]] = S4Plant(r["Plant"], r.get("PlantName"), r.get("CityName"),
                                  {s["StorageLocation"]: s.get("StorageLocationName")
                                   for s in r.get("StorageLocations", [])})
    return out


# ---------- sources ----------

class MockS4:
    """OData V2 JSON files in one folder."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def _load(self, name):
        p = self.folder / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"d": {"results": []}}

    def read(self) -> S4Data:
        return S4Data(f"S/4HANA mock ({self.folder.name})",
                      parse_products(self._load("s4_products.json")),
                      parse_plants(self._load("s4_plants.json")),
                      parse_stock(self._load("s4_stock.json")))


class ODataS4:
    """A real S/4HANA system, read only (HTTP GET). Not tested against a real system yet."""

    PRODUCT_EXPAND = "to_Description,to_ProductUnitsOfMeasure,to_Plant,to_ProductStorage"

    def __init__(self, base_url: str, user: Optional[str] = None, password: Optional[str] = None,
                 plant: Optional[str] = None, timeout: int = 30):
        self.base = base_url.rstrip("/")
        self.auth = None
        if user:
            self.auth = "Basic " + base64.b64encode(f"{user}:{password or ''}".encode()).decode()
        self.plant = plant
        self.timeout = timeout

    def _get(self, service: str, entity: str, params: dict) -> dict:
        query = urllib.parse.urlencode({**params, "$format": "json"})
        req = urllib.request.Request(f"{self.base}/sap/opu/odata/sap/{service}/{entity}?{query}",
                                     method="GET", headers={"Accept": "application/json"})
        if self.auth:
            req.add_header("Authorization", self.auth)
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def read(self) -> S4Data:
        stock_params = {"$filter": f"Plant eq '{self.plant}'"} if self.plant else {}
        products = parse_products(self._get("API_PRODUCT_SRV", "A_Product", {"$expand": self.PRODUCT_EXPAND}))
        stock = parse_stock(self._get("API_MATERIAL_STOCK_SRV", "A_MatlStkInAcctMod", stock_params))
        # Plants: no plant API is read yet; the plants that products are maintained for are used.
        plants = {pl: S4Plant(pl, None, None) for p in products.values() for pl in p.plants}
        return S4Data(f"S/4HANA {self.base}", products, plants, stock)


def load_s4(spec: Optional[str], **kw) -> Optional[S4Data]:
    """spec = a folder with mock files, or an https:// base URL of a real system."""
    if not spec:
        return None
    if spec.startswith("http://") or spec.startswith("https://"):
        return ODataS4(spec, **kw).read()
    return MockS4(spec).read()
