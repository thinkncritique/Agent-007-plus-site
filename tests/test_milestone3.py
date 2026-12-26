"""Milestone 3: blueprint, checks, preview and approval, LGM files, export comparison,
smoke test, readiness report and sign-off - on the Weber Beverages sample (answer round 4)
with a SIMULATED LGM."""
import json
import shutil
from pathlib import Path

import openpyxl
import pytest

from agent007.blueprint import complete_blueprint, fingerprint
from agent007.builder import build_model, load_template
from agent007.checks import doors, run_checks
from agent007.lgm_files import compare, read_exports, simulate_exports, write_import_files
from agent007.model import Record, ok
from agent007.pipeline import GateClosed, Run, demo
from agent007.s4 import MockS4
from agent007.smoke import run_smoke

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "Tenant Data Inventory Templates" / "Claude Simulated Files" / "Inventory_split_location.xlsx"
S4_DIR = ROOT / "SAP S4 Hana Templates" / "Claude Simulated"


def chat(n):
    name = "chat_answers_weber.json" if n == 1 else f"chat_answers_weber_round{n}.json"
    return ROOT / "samples" / name


def blueprint(n=4):
    t, c = load_template(), json.loads(chat(n).read_text(encoding="utf-8"))
    m = build_model([FILE], t, c, MockS4(S4_DIR).read())
    return complete_blueprint(m, t, c)


@pytest.fixture(scope="module")
def bp():
    return blueprint(4)


@pytest.fixture
def run(tmp_path):
    return Run.create(tmp_path / "run", [FILE], chat(4), S4_DIR)


def check(model, cid):
    return next(c for c in run_checks(model) if c.id == cid)


# ---------- blueprint ----------

def test_blueprint_adds_what_lgm_needs(bp):
    assert {"GR", "PACK"} <= set(bp.areas) and "GR-01" in bp.bins
    assert bp.work_centers["PACK-01"]["bufferBin"].value == "PACK-01"
    assert bp.settings["expressCutOff"].value == "14:00"
    assert bp.settings["featureProduct"].value == "MM-400"
    fixed = {f["customerItem"].value: f["bin"].value for f in bp.fixed_bins}
    assert fixed["MM-400"] == "A-03-07" and fixed["CO-033"] == "B-02-04"   # picking area before overflow
    assert bp.bins["A-03-07"]["storageArea"].value == "CHILL"
    assert bp.bins["A-03-07"]["level"].value == "03"


def test_recount_answer_changes_the_stock_upload(bp):
    line = next(s for s in bp.stock_upload if s["product"].value == "4802")
    assert line["quantity"].value == 200 and line["quantity"].source == "chat answer"


def test_left_out_products_are_not_uploaded(bp):
    assert not [s for s in bp.stock_upload if s["product"].value in ("5501", "EMP-01")]


# ---------- doors one and two ----------

def test_round4_passes_both_doors(bp):
    assert doors(run_checks(bp)) == {"door1_complete": True, "door2_checks": True}


def test_round3_is_not_complete():
    m = blueprint(3)
    d1 = check(m, "D1")
    assert d1.status == "fail" and any("KM-100" in x for x in d1.items)


def test_bin_name_rule_and_leading_zero():
    m = blueprint(4)
    m.bins["a 3/7"] = Record("a 3/7", {k: ok(v, "test") for k, v in dict(
        id="a 3/7", storageArea="PICK", aisle="A", level="3", stack="7", maxWeight=50, weightUnit="KG").items()})
    assert "a 3/7" in check(m, "C01").items
    assert check(m, "C07").status == "fail"


def test_chilled_on_warm_shelf_is_caught_in_round1():
    t, c = load_template(), json.loads(chat(1).read_text(encoding="utf-8"))
    m = complete_blueprint(build_model([FILE], t, c, MockS4(S4_DIR).read()), t, c)
    assert any("MM-410" in x for x in check(m, "C08").items)


def test_cutoff_replay(bp):
    c = check(bp, "C14")
    assert c.status == "pass" and "13:30 leaves today" in c.note


# ---------- door three ----------

def test_approval_is_bound_to_the_version(run, tmp_path):
    run.plan()
    with pytest.raises(GateClosed):
        run.export()
    a = run.approve("Anna")
    assert a["fingerprint"] == fingerprint(run.build()[0])
    assert "Your new warehouse in SAP" in run.path("preview.html").read_text(encoding="utf-8")
    # a change after the approval needs a new approval
    c = json.loads(run.path("inputs/chat.json").read_text(encoding="utf-8"))
    c["expressCutOff"] = "15:00"
    run.path("inputs/chat.json").write_text(json.dumps(c), encoding="utf-8")
    with pytest.raises(GateClosed):
        Run(run.dir).export()


def test_cannot_approve_incomplete_data(tmp_path):
    r = Run.create(tmp_path / "r3", [FILE], chat(3), S4_DIR)
    with pytest.raises(GateClosed):
        r.approve("Anna")


# ---------- step six: files ----------

def test_import_files(bp, tmp_path):
    steps = write_import_files(bp, tmp_path)
    assert [s.no for s in steps] == [1, 2, 3, 4, 5, 6, 7]
    assert [s.kind for s in steps] == ["import", "manual", "import", "manual", "import", "import", "manual"]
    ws = openpyxl.load_workbook(tmp_path / "03_storage_bins.xlsx").active
    head = [c.value for c in ws[1]]
    assert head[:7] == ["Storage Bin", "Description", "Warehouse", "Storage Area", "Aisle", "Stack", "Level"]
    row = next(r for r in ws.iter_rows(min_row=2) if r[0].value == "A-03-07")
    assert row[6].value == "03" and row[6].number_format == "@" and row[3].value == "CHILL"
    org = openpyxl.load_workbook(tmp_path / "01_organizational_model.xlsx")
    assert org["Warehouses"]["A3"].value == "WB01"
    assert [c.value for c in org["StorageLocationToWarehouseAssig"][3]][:3] == ["0001", "WB01", "1010"]
    fixed = openpyxl.load_workbook(tmp_path / "05_fixed_bin_assignments.xlsx").active
    assert fixed.max_row - 1 == 14
    plan = (tmp_path / "00_load_plan.md").read_text(encoding="utf-8")
    assert "Manage Storage Areas" in plan and "CHILL" in plan


def test_real_template_is_filled_by_column_name(bp, tmp_path):
    tdir = tmp_path / "templates"
    tdir.mkdir()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Storage Bin Template v2.2"])
    ws.append(["Storage Bin", "Warehouse", "Storage Area", "Aisle", "Stack", "Level", "Maximum Weight"])
    wb.save(tdir / "StorageBinTemplate.xlsx")
    write_import_files(bp, tmp_path / "out", tdir)
    out = openpyxl.load_workbook(tmp_path / "out" / "03_storage_bins.xlsx").active
    assert out["A1"].value == "Storage Bin Template v2.2" and out["A3"].value is not None


# ---------- step seven: comparison ----------

def test_simulated_exports_match(bp, tmp_path):
    exp = simulate_exports(bp, tmp_path)
    res = compare(bp, read_exports(exp), {"step7": {"by": "x", "at": "now"}})
    assert all(s["status"] == "match" for s in res)
    assert res[2]["expected"] == res[2]["found"] == len(bp.bins)


def test_missing_bin_blocks_the_next_steps(bp, tmp_path):
    exp = simulate_exports(bp, tmp_path, drop_bin="A-03-07")
    res = compare(bp, read_exports(exp))
    assert res[2]["status"] == "mismatch" and res[2]["missing"] == ["A-03-07"]
    assert {s["status"] for s in res[3:]} == {"blocked"}


def test_exports_from_other_warehouses_are_ignored(bp, tmp_path):
    exp = simulate_exports(bp, tmp_path)
    p = exp / "Storage_Bins_SIMULATED.xlsx"
    wb = openpyxl.load_workbook(p)
    wb.active.append(["X-99-99\nother", "OTHER", "1010 (Warehouse created by E2E tests)", "9", "9", "9"])
    wb.save(p)
    res = compare(bp, read_exports(exp))
    assert res[2]["status"] == "match" and not res[2]["extra"]


# ---------- step eight: smoke test ----------

def test_smoke_test_on_exports(bp, tmp_path):
    sm = run_smoke(bp, read_exports(simulate_exports(bp, tmp_path)))
    assert sm["basis"] == "LGM exports" and sm["status"] == "pass"
    s1 = sm["tests"][0]
    assert "GR-01" in s1["steps"][0] and "A-03-07" in s1["steps"][1] and "fits" in s1["steps"][2]
    assert len(sm["liveChecklist"]) == 4


def test_smoke_test_catches_a_warm_shelf(bp, tmp_path):
    ex = read_exports(simulate_exports(bp, tmp_path))
    for row in ex["bins"]:
        if row.get("Storage Bin") == "A-03-07":
            row["Storage Area"] = "PICK"
    sm = run_smoke(bp, ex)
    assert sm["tests"][0]["status"] == "fail" and "DOES NOT FIT" in sm["tests"][0]["steps"][2]


# ---------- readiness report and sign-off ----------

def test_signoff_only_when_every_gate_is_green(run):
    run.plan()
    run.approve("Anna")
    run.export()
    run.verify(run.simulate_lgm())
    with pytest.raises(GateClosed) as e:
        run.signoff("Conrad")
    assert "Live test" in str(e.value)
    run.confirm("step7", "Team")
    run.confirm("liveSmoke", "Team")
    rep = run.report()
    assert rep["status"] == "READY FOR SIGN-OFF" and all(g["ok"] for g in rep["gates"])
    rep = run.signoff("Conrad", "checked the yellow lines")
    assert rep["status"] == "SIGNED OFF – GO-LIVE" and rep["signoff"]["by"] == "Conrad"
    html = run.path("readiness_report.html").read_text(encoding="utf-8")
    assert "Signed off by <b>Conrad</b>" in html and "yellow lines" in html


def test_go_live_becomes_a_template(run, tmp_path):
    demo_dir = tmp_path / "demo"
    demo(demo_dir, ROOT)
    t = json.loads((demo_dir / "site_template.json").read_text(encoding="utf-8"))
    assert t["template"] == "site_WB01" and t["maxWeightByAisle"]["D"] == 800
    assert {a["id"] for a in t["areas"]} >= {"PICK", "CHILL"}
    # the next warehouse: no chat about areas, the template brings them (assumed until confirmed)
    m = build_model([FILE], t, {"site": "Weber, second site", "warehouse": "WB02", "plant": "1010"})
    assert m.areas["CHILL"]["id"].status == "assumed"
    assert m.bins["K1-01-02"]["storageArea"].value == "CHILL"
    assert m.bins["D-01-10"]["maxWeight"].value == 800


def test_demo_runs_to_sign_off(tmp_path):
    log = demo(tmp_path / "d", ROOT)
    assert log["report_before_signoff"] == "READY FOR SIGN-OFF"
    assert log["signoff"] == "SIGNED OFF – GO-LIVE"


def test_guided_demo_steps(tmp_path):
    from agent007.demo_steps import STEPS, DemoSession
    d = DemoSession(ROOT / "Tenant Data Inventory Templates" / "Claude Simulated Files", ROOT / "samples", S4_DIR,
                    tmp_path / "demo")
    results = [d.step(i) for i in range(len(STEPS))]
    assert [r["step"] for r in results] == list(range(1, len(STEPS) + 1))
    assert "3 conflicts" in results[1]["summary"]
    assert results[8]["table"]["rows"][2][1] == "mismatch"
    assert {row[1] for row in results[9]["table"]["rows"][:6]} == {"match"}
    assert results[-1]["summary"].startswith("SIGNED OFF") and "<html" in results[-1]["html"]
