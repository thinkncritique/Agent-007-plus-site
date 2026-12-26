"""Milestone 2: SAP S/4HANA data, conflicts and answer rounds.

The S/4HANA mock (SAP S4 Hana Templates/Claude Simulated) was built with planted differences
to the customer files. Each one must show up as a conflict or a question, and the answers in
the round-2 and round-3 samples must resolve them, until only the item that needs a change in
S/4HANA is left and goes to the consultant.
"""
import io
import json
from pathlib import Path

import pytest

from agent007 import s4 as s4mod
from agent007.builder import build_model, load_template
from agent007.model import ASSUMED, CONFLICT, MISSING, OK
from agent007.s4 import MockS4, ODataS4, s4_unit_iso

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "Tenant Data Inventory Templates" / "Claude Simulated Files"
S4_DIR = ROOT / "SAP S4 Hana Templates" / "Claude Simulated"


def chat(round_no=1):
    name = "chat_answers_weber.json" if round_no == 1 else f"chat_answers_weber_round{round_no}.json"
    return json.loads((ROOT / "samples" / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def s4():
    return MockS4(S4_DIR).read()


def build(name, s4data, round_no=1):
    return build_model([FIXTURES / name], load_template(), chat(round_no), s4data)


@pytest.fixture(scope="module")
def split(s4):
    return build("Inventory_split_location.xlsx", s4)


@pytest.fixture(scope="module")
def free_text(s4):
    return build("Inventory_free_text_location.xlsx", s4)


@pytest.fixture(scope="module")
def german(s4):
    return build("Lagerbestand_DE.xlsx", s4)


def question(model, about, field):
    return next((q for q in model.questions if q.about == about and q.field == field), None)


# ---------- reading S/4HANA ----------

def test_reads_mock(s4):
    assert len(s4.products) == 15 and "1010" in s4.plants
    p = s4.products["4711"]
    assert p.old_id == "CC-500" and p.base_unit == "PCE"
    assert p.units["CR"].base_per_unit == 24
    assert p.gross_weight_per_base is None          # 0.000 means not maintained
    assert s4.products["4712"].temperature_condition == "02"
    assert "PU" in s4.products["4901"].units      # TRY (tray) -> ISO PU
    assert s4.stock_in_plant("4711", "1010") == 120
    assert s4.products["5501"].plants == ["1710"]
    assert s4.plants["1010"].storage_locations == {"0001": "Main warehouse"}


def test_unit_codes():
    assert s4_unit_iso("PC") == "PCE" and s4_unit_iso("KI") == "CR" and s4_unit_iso("TRY") == "PU"


def test_odata_reads_only_with_get(monkeypatch):
    calls = []
    payloads = {"API_PRODUCT_SRV": (S4_DIR / "s4_products.json").read_bytes(),
                "API_MATERIAL_STOCK_SRV": (S4_DIR / "s4_stock.json").read_bytes()}

    def fake_urlopen(req, timeout=0):
        calls.append(req)
        body = next(v for k, v in payloads.items() if f"/{k}/" in req.full_url)
        return io.BytesIO(body)

    monkeypatch.setattr(s4mod.urllib.request, "urlopen", fake_urlopen)
    data = ODataS4("https://s4.example.com", user="U", password="P", plant="1010").read()
    assert len(data.products) == 15 and data.stock_in_plant("4711", "1010") == 120
    assert all(r.get_method() == "GET" for r in calls)
    assert "%24expand=to_Description" in calls[0].full_url and "%24format=json" in calls[0].full_url
    assert "Plant+eq+%271010%27" in calls[1].full_url
    assert calls[0].get_header("Authorization").startswith("Basic ")


# ---------- site ----------

def test_site_from_s4(split):
    assert split.site["plantName"].value == "Weber Beverages Saarbrücken"
    assert split.site["storageLocation"].value == "0001"


# ---------- products: match, fill, conflict ----------

def test_match_by_old_item_number(split):
    v = split.products["CC-500"]["s4Product"]
    assert v.value == "4711" and v.status == OK and "ProductOldID" in v.source


def test_pieces_per_crate_conflict_with_hint(split):
    v = split.products["CC-500"]["piecesPerPackingUnit"]
    assert v.status == CONFLICT and {o["value"] for o in v.options} == {20.0, 24.0}
    q = question(split, "product CC-500", "piecesPerPackingUnit")
    assert q.kind == "conflict" and q.fix_in == "S/4HANA" and q.suggestion == "20"
    assert "120 pieces" in q.text
    mm = [s for s in split.stock if s["product"].value == "CC-500"][0]
    assert mm["pieces"].status == MISSING and "conflict" in mm["pieces"].note


def test_value_missing_in_file_is_taken_from_s4(free_text):
    v = free_text.products["CC-510"]["piecesPerPackingUnit"]
    assert v.value == 20 and v.status == OK and v.source.startswith("S/4HANA product 4712")


def test_s4_value_behind_stock_difference(free_text):
    v = free_text.products["CC-500"]["stockCheck"]
    assert v.status == CONFLICT and [o["value"] for o in v.options] == [144.0, 120.0]
    assert "with 20 per CRT both counts would match" in v.note


def test_weights_within_tolerance_are_not_conflicts(split):
    v = split.products["WA-150"]["grossWeightPerPackingUnitKg"]
    assert v.status == OK and v.value == 10.4 and "fits S/4HANA" in v.note


def test_chilled_from_s4_and_shelf_life(split):
    p = split.products["CC-510"]
    assert p["storageCondition"].value == "chilled" and p["storageCondition"].status == OK
    assert p["bestBeforeTracking"].value is True and "shelf life" in p["bestBeforeTracking"].note
    assert p["description"].value == "Coca-Cola Zero Sugar 500 ml"      # not in the product list
    assert question(split, "product CC-510", "inProductList") is None


def test_chilled_product_on_ambient_shelf(split):
    s = next(s for s in split.stock if s["product"].value == "CC-510")
    assert s["temperatureCheck"].status == CONFLICT
    q = question(split, f"stock {s.key}", "temperatureCheck")
    assert q.suggestion == "CHILL" and "A-03-08" in q.text


def test_product_not_maintained_for_plant(split):
    v = split.products["KM-100"]["plant"]
    assert v.status == MISSING and "1710" in v.note
    assert split.products["KM-100"].get("stockCheck") is None   # asked once, not twice


def test_product_not_in_s4(split):
    assert split.products["EMP-01"]["s4Product"].status == MISSING
    q = question(split, "product EMP-01", "s4Product")
    assert q.fix_in == "S/4HANA" and q.suggestion == "leave out"


def test_stock_count_conflict(split):
    v = split.products["WA-151"]["stockCheck"]
    assert v.status == CONFLICT and [o["value"] for o in v.options] == [210.0, 200.0]
    assert split.products["WA-150"]["stockCheck"].status == OK


def test_name_only_match_is_assumed(split):
    v = split.products["AJ-100"]["s4Product"]
    assert v.value == "5002" and v.status == ASSUMED


def test_german_names_are_not_conflicts(german):
    assert german.products["WA-150"]["description"].status == OK
    assert german.products["WA-150"]["s4Description"].value == "Mineral water still 1.5 l"


def test_german_apple_juice_suggested_by_stock(german):
    v = german.products["AJ-100"]["s4Product"]
    assert v.status == MISSING and v.options[0]["value"] == "5002"
    q = question(german, "product AJ-100", "s4Product")
    assert q.suggestion == "5002" and "90 pieces" in q.text
    assert not german.s4_notes      # 5002 is offered as a candidate, not reported again


def test_packing_unit_conflict(german):
    v = german.products["WI-075"]["packingUnit"]
    assert v.status == CONFLICT and {o["value"] for o in v.options} == {"BX", "CS"}


# ---------- answer rounds ----------

def test_round2_applies_answers_and_asks_the_next_question(s4):
    m = build("Inventory_split_location.xlsx", s4, 2)
    assert m.round == 2 and "EMP-01" not in m.products
    mm = m.products["CC-500"]
    assert mm["piecesPerPackingUnit"].value == 20 and mm["piecesPerPackingUnit"].source == "chat answer"
    assert mm["stockCheck"].status == OK                   # 6 crates x 20 = 120 = S/4HANA
    assert m.products["WA-151"]["stockCheck"].value == 200
    assert m.bins["A-03-08"]["storageArea"].value == "CHILL"
    # now that CC-500 is known to be chilled, its shelf A-03-07 is the next problem
    q = question(m, "stock CC-500@A-03-07", "temperatureCheck")
    assert q is not None and q.owner == "customer"
    assert not [a for a in m.applied_answers if a.startswith("not used")]


def test_round3_hands_the_rest_to_the_consultant(s4):
    m = build("Inventory_split_location.xlsx", s4, 3)
    assert m.summary()["conflict"] == 0
    assert [(q.about, q.field) for q in m.questions] == [("product KM-100", "plant")]
    assert m.questions[0].owner == "consultant" and m.questions[0].fix_in == "S/4HANA"
    assert m.bins["A-03-07"]["storageArea"].value == "CHILL"


def test_without_s4_milestone1_is_unchanged():
    m = build_model([FIXTURES / "Inventory_split_location.xlsx"], load_template(), chat(1))
    assert "s4Product" not in m.products["CC-500"].fields
    assert m.summary()["conflict"] == 0
