"""Milestone 1: the three simulated warehouse files must produce a labelled model
in which every planted problem shows up as missing/assumed or as an open question."""
import json
from pathlib import Path

import pytest

from agent007.builder import build_model, load_template
from agent007.ingest import parse_date, parse_number
from agent007.locations import format_bin, parse_location
from agent007.model import ASSUMED, MISSING, OK
from agent007.units import to_iso

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "Tenant Data Inventory Templates" / "Claude Simulated Files"
CHAT = json.loads((ROOT / "samples" / "chat_answers_weber.json").read_text(encoding="utf-8"))


def build(name):
    return build_model([FIXTURES / name], load_template(), CHAT)


@pytest.fixture(scope="module")
def free_text():
    return build("Inventory_free_text_location.xlsx")


@pytest.fixture(scope="module")
def split():
    return build("Inventory_split_location.xlsx")


@pytest.fixture(scope="module")
def german():
    return build("Lagerbestand_DE.xlsx")


def stock_of(model, pid):
    return [s for s in model.stock if s["product"].value == pid]


# ---------- building blocks ----------

@pytest.mark.parametrize("text,expected", [
    ("Aisle A, Shelf 3, Slot 7", "A-03-07"),
    ("A3/8", "A-03-08"),
    ("aisle B shelf 1 slot 1", "B-01-01"),
    ("B-2-4", "B-02-04"),
    ("Regal C - Ebene 1 - Fach 3", "C-01-03"),
    ("Aisel D, Shelf 1, Slot 10", "D-01-10"),
    ("Aisle D, Shelf 4, Slot 1 (overflow)", "D-04-01"),
])
def test_locations(text, expected):
    loc = parse_location(text)
    assert format_bin("{aisle}-{level:2}-{slot:2}", loc.aisle, loc.level, loc.slot) == expected


def test_location_typo_and_gaps():
    assert any("Aisel" in n for n in parse_location("Aisel D, Shelf 1, Slot 10").notes)
    cold = parse_location("Kühlraum K1, Fach 2")
    assert cold.aisle == "K1" and cold.level is None and cold.zone_hint == "chilled"
    assert parse_location("Floor area E").kind == "floor"


def test_numbers_dates_units():
    assert parse_number("9,0")[0] == 9.0
    assert parse_number("6 Kisten")[:2] == (6.0, "Kisten")
    assert parse_date("20.12.2026")[0].isoformat() == "2026-12-20"
    assert {to_iso(w) for w in ["Crate", "crate", "Crates", "Kasten", "Kiste", "KI", "CRT"]} == {"CR"}


# ---------- every value is labelled ----------

@pytest.mark.parametrize("name", ["Inventory_free_text_location.xlsx",
                                  "Inventory_split_location.xlsx", "Lagerbestand_DE.xlsx"])
def test_every_value_has_source_and_status(name):
    model = build(name)
    for where, field, v in model.all_values():
        assert v.source, f"{where}.{field} has no source"
        assert v.status in (OK, ASSUMED, MISSING), f"{where}.{field} bad status"
    assert len(model.products) == 16 and len(model.stock) == 17


@pytest.mark.parametrize("name", ["Inventory_free_text_location.xlsx",
                                  "Inventory_split_location.xlsx", "Lagerbestand_DE.xlsx"])
def test_room_temperature_is_only_assumed(name):
    """Nothing in the files says the cola is chilled: room temperature is an assumption the customer confirms."""
    model = build(name)
    v = model.products["CC-500"]["storageCondition"]
    assert v.status == ASSUMED and v.value == "ambient"
    q = next(q for q in model.questions if q.about == "products" and q.field == "storageCondition")
    assert "CC-500" in q.text


def test_dairy_is_never_guessed():
    """Fresh milk without a storage condition and not in the cold room: asked, never assumed."""
    model = build("Inventory_free_text_location.xlsx")
    assert model.products["KM-100"]["storageCondition"].status == MISSING


# ---------- free-text file ----------

def test_free_text_bins(free_text):
    bins = set(free_text.bins)
    assert {"A-03-07", "A-03-08", "B-02-04", "C-01-03", "C-02-01", "D-01-10", "D-04-01"} <= bins
    assert free_text.bins["A-03-07"]["storageArea"].value == "PICK"
    assert free_text.bins["D-01-10"]["storageArea"].value == "BULK"


def test_free_text_gaps(free_text):
    km = stock_of(free_text, "KM-100")[0]
    assert km["bin"].status == MISSING and "level missing" in km["bin"].note
    emp = stock_of(free_text, "EMP-01")[0]
    assert emp["bin"].status == ASSUMED and emp["bin"].value == "E-FLOOR"
    assert len(stock_of(free_text, "CO-033")) == 2 and "CO-033" in free_text.products
    assert free_text.products["CC-510"]["bestBeforeTracking"].status == ASSUMED   # no dates, not perishable
    assert free_text.products["CC-500"]["piecesPerPackingUnit"].status == MISSING


# ---------- split-columns file ----------

def test_split_missing_from_product_list(split):
    assert split.products["CC-510"]["inProductList"].status == MISSING
    assert split.products["CC-500"]["inProductList"].status == OK


def test_split_weight_and_leading_zero(split):
    assert split.products["CC-500"]["grossWeightPerPackingUnitKg"].status == MISSING
    a = stock_of(split, "CC-500")[0]["bin"]
    assert a.value == "A-03-07" and "leading zero" in (a.note or "")
    assert split.products["KM-100"]["storageCondition"].value == "chilled"
    pcs = stock_of(split, "WA-150")[0]["pieces"]
    assert pcs.status == OK and pcs.value == 240.0  # 40 crates x 6


# ---------- German file ----------

def test_german_formats(german):
    mm = stock_of(german, "CC-500")[0]
    assert mm["quantity"].value == 6.0 and mm["unit"].value == "CR"
    assert mm["bestBefore"].value.isoformat() == "2026-12-20"
    assert german.products["CC-500"]["grossWeightPerPackingUnitKg"].value == 10.8
    assert german.products["CC-500"]["description"].value == "Coca-Cola 0,5 l"
    assert stock_of(german, "CC-500")[0]["bin"].value == "A-03-07"
    assert german.products["KM-100"]["storageCondition"].value == "chilled"  # stored in cold room K1
