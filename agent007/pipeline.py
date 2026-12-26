"""Milestone 3: the whole route, one run folder per warehouse.

    plan     build the model and blueprint, run the checks, write the preview     (steps 1-3, doors 1-2)
    approve  the client approves the preview (bound to the version)              (door 3)
    export   import files in load order + manual entry list                      (step 6)
    verify   compare LGM's exports with the blueprint, step by step; smoke test  (steps 7-8)
    confirm  a person confirms a manual step or the live test in LGM
    report   the readiness report
    signoff  the consultant signs; the go-live is saved as a template           (step 8, and the arrow back)

Every command rebuilds the model from the same inputs (run.json), so a change in the inputs
shows up as a new version, and an approval or a signature for an old version no longer counts.
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path
from typing import Optional

from .blueprint import complete_blueprint, fingerprint
from .builder import build_model, load_template
from .checks import doors, run_checks
from .lgm_files import compare, read_exports, simulate_exports, write_import_files
from .preview import render_preview
from .report import build_report, render_report
from .s4 import load_s4
from .smoke import run_smoke


class GateClosed(Exception):
    """A step was asked for before the steps it depends on are done."""


def _now():
    return dt.datetime.now().replace(microsecond=0).isoformat(sep=" ")


class Run:
    def __init__(self, folder):
        self.dir = Path(folder)
        self.state = json.loads((self.dir / "run.json").read_text(encoding="utf-8"))
        self._built = None

    # ---------- state ----------
    @classmethod
    def create(cls, folder, files, chat=None, s4=None, template="small_beverage_wholesaler") -> "Run":
        d = Path(folder)
        d.mkdir(parents=True, exist_ok=True)
        inputs = d / "inputs"
        inputs.mkdir(exist_ok=True)
        copied = []
        for f in files:
            shutil.copy(f, inputs / Path(f).name)
            copied.append(f"inputs/{Path(f).name}")
        chat_path = None
        if chat:
            shutil.copy(chat, inputs / "chat.json")
            chat_path = "inputs/chat.json"
        s4_spec = None
        if s4 and not str(s4).startswith("http"):
            shutil.copytree(s4, inputs / "s4", dirs_exist_ok=True)
            s4_spec = "inputs/s4"
        elif s4:
            s4_spec = str(s4)
        state = {"files": copied, "chat": chat_path, "s4": s4_spec, "template": template, "created": _now()}
        (d / "run.json").write_text(json.dumps(state, indent=2), encoding="utf-8")
        return cls(d)

    def path(self, rel):
        return self.dir / rel

    def load(self, name, default=None):
        p = self.dir / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default

    def save(self, name, data):
        (self.dir / name).write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")

    def chat(self) -> dict:
        return json.loads(self.path(self.state["chat"]).read_text(encoding="utf-8")) if self.state.get("chat") else {}

    def build(self):
        if self._built is None:
            t = self.state["template"]
            tpl = load_template(str(self.path(t)) if self.path(t).exists() else t)
            spec = self.state.get("s4")
            s4 = load_s4(str(self.path(spec)) if spec and not spec.startswith("http") else spec)
            chat = self.chat()
            model = build_model([self.path(f) for f in self.state["files"]], tpl, chat, s4)
            complete_blueprint(model, tpl, chat)
            self._built = (model, run_checks(model), tpl)
        return self._built

    # ---------- steps ----------
    def plan(self) -> dict:
        model, checks, _ = self.build()
        self.save("model.json", model.to_dict())
        self.save("checks.json", [c.to_dict() for c in checks])
        self.path("preview.html").write_text(render_preview(model, checks), encoding="utf-8")
        return {"version": fingerprint(model), **doors(checks), "questions": len(model.questions)}

    def approve(self, by: str, comment: Optional[str] = None) -> dict:
        model, checks, _ = self.build()
        d = doors(checks)
        if not (d["door1_complete"] and d["door2_checks"]):
            raise GateClosed("the preview can only be approved when the data is complete and the checks pass")
        approval = {"by": by, "at": _now(), "fingerprint": fingerprint(model), "comment": comment}
        self.save("approval.json", approval)
        return approval

    def _approved(self, model):
        a = self.load("approval.json")
        if not a or a.get("fingerprint") != fingerprint(model):
            raise GateClosed("the client has not approved this version of the preview")
        return a

    def export(self, templates_dir=None) -> list:
        model, _checks, _ = self.build()
        self._approved(model)
        out = self.path("import")
        if out.exists():
            shutil.rmtree(out)
        steps = write_import_files(model, out, templates_dir)
        return [s.to_dict() for s in steps]

    def simulate_lgm(self, drop_bin=None, upto_step=7) -> Path:
        model, _c, _ = self.build()
        if not self.path("import").exists():
            raise GateClosed("export the import files first")
        out = self.path("lgm_exports_SIMULATED")
        if out.exists():
            shutil.rmtree(out)
        return simulate_exports(model, out, drop_bin, upto_step)

    def verify(self, exports_dir) -> dict:
        model, _c, _ = self.build()
        self._approved(model)
        exports = read_exports(exports_dir)
        plan = compare(model, exports, self.load("confirmations.json", {}))
        smoke = run_smoke(model, exports if all(s["status"] == "match" for s in plan) else None)
        self.state["exports"] = str(Path(exports_dir).resolve())
        self.save("run.json", self.state)
        self.save("verify.json", plan)
        self.save("smoke.json", smoke)
        return {"plan": plan, "smoke": smoke}

    def confirm(self, what: str, by: str, note: Optional[str] = None) -> dict:
        if what not in ("step7", "liveSmoke"):
            raise ValueError("confirm 'step7' (express cut-off rule) or 'liveSmoke' (live test in LGM)")
        c = self.load("confirmations.json", {})
        c[what] = {"by": by, "at": _now(), "note": note}
        self.save("confirmations.json", c)
        if self.state.get("exports"):
            self.verify(self.state["exports"])
        return c

    def report(self) -> dict:
        model, checks, _ = self.build()
        rep = build_report(model, checks, self.load("approval.json"), self.load("verify.json"),
                           self.load("smoke.json"), self.load("confirmations.json", {}), self.load("signoff.json"))
        self.save("readiness_report.json", rep)
        self.path("readiness_report.html").write_text(render_report(rep), encoding="utf-8")
        return rep

    def signoff(self, by: str, note: Optional[str] = None) -> dict:
        rep = self.report()
        if not rep["ready"]:
            open_gates = [g["gate"] for g in rep["gates"] if not g["ok"]]
            raise GateClosed("not ready for sign-off: " + "; ".join(open_gates))
        model, _c, tpl = self.build()
        self.save("signoff.json", {"by": by, "at": _now(), "fingerprint": fingerprint(model), "note": note})
        rep = self.report()
        self.save("site_template.json", site_template(model, tpl))
        return rep


def site_template(model, base: dict) -> dict:
    """The arrow from the end back to the beginning: this go-live as a template for the next one."""
    t = json.loads(json.dumps(base))
    s = model.site
    t["template"] = f"site_{s['warehouse'].value}"
    t["description"] = f"Learned from the go-live of warehouse {s['warehouse'].value} ({s['name'].value})."
    t["binNaming"] = s["binNaming"].value
    t["areas"] = [{"id": a.key, "description": a["description"].value, "temperature": a["temperature"].value,
                   "aisles": a["aisles"].value or []} for a in model.areas.values() if a["aisles"].value]
    weights = {}
    for b in model.bins.values():
        if b["maxWeight"].value is not None and b["maxWeight"].status == "ok":
            weights[b["aisle"].value] = b["maxWeight"].value
    t["maxWeightByAisle"] = weights
    t["packingStations"] = [{"id": w.key, "description": w["description"].value, "bufferBin": w["bufferBin"].value,
                             "processingBin": w["processingBin"].value} for w in model.work_centers.values()]
    if model.settings.get("expressCutOff") and model.settings["expressCutOff"].value:
        t["expressCutOff"] = model.settings["expressCutOff"].value
    t["learnedFrom"] = {"warehouse": s["warehouse"].value, "version": fingerprint(model), "at": _now()}
    return t


def demo(out_dir, root=None) -> dict:
    """The whole mission on the sample data with a SIMULATED LGM: Weber Beverages, answer round 4."""
    root = Path(root) if root else Path(__file__).resolve().parents[1]
    out = Path(out_dir)
    if out.exists():
        shutil.rmtree(out)
    run = Run.create(out, [root / "Tenant Data Inventory Templates" / "Claude Simulated Files" / "Inventory_split_location.xlsx"],
                     root / "samples" / "chat_answers_weber_round4.json",
                     root / "SAP S4 Hana Templates" / "Claude Simulated")
    log = {"plan": run.plan()}
    log["approve"] = run.approve("Anna, Weber Beverages (demo)", "approved in the demo")
    log["export"] = len(run.export())
    exports = run.simulate_lgm()
    run.verify(exports)
    run.confirm("step7", "warehouse team (demo)", "cut-off rule entered (simulated)")
    run.confirm("liveSmoke", "warehouse team (demo)", "live test SIMULATED in the demo - run it in LGM for real")
    log["report_before_signoff"] = run.report()["status"]
    log["signoff"] = run.signoff("Consultant Conrad (demo)")["status"]
    return log
