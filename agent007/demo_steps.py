"""The guided demo: Weber Beverages from the first file to the consultant's signature.

Each step runs the real code and returns something the web page can show:
  {"title", "text", "summary", "table": {"head": [...], "rows": [[...]]}, "list": [...], "html"}
LGM is simulated (the import files are turned into the exports LGM would show).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Optional

from .builder import build_model, load_template
from .pipeline import Run
from .s4 import MockS4

FILE = "Inventory_split_location.xlsx"


class DemoSession:
    def __init__(self, files_dir, samples_dir, s4_dir, work_dir):
        self.files_dir, self.samples_dir = Path(files_dir), Path(samples_dir)
        self.s4_dir, self.work = Path(s4_dir), Path(work_dir)
        self.s4 = MockS4(self.s4_dir).read()
        self.run: Optional[Run] = None

    def chat(self, n):
        name = "chat_answers_weber.json" if n == 1 else f"chat_answers_weber_round{n}.json"
        return self.samples_dir / name

    def _round(self, n):
        c = json.loads(self.chat(n).read_text(encoding="utf-8"))
        m = build_model([self.files_dir / FILE], load_template(), c, self.s4)
        s = m.summary()
        return {
            "summary": f"{len(m.products)} products, {len(m.bins)} shelf places, {len(m.stock)} stock lines · "
                       f"{s['ok']} known, {s['assumed']} assumed, {s['missing']} missing, {s['conflict']} conflicts · "
                       f"{len(m.questions)} open questions",
            "table": {"head": ["#", "Type", "Who", "Question"],
                      "rows": [[q.id, q.kind, q.owner, q.text] for q in m.questions
                               if q.kind != "assumed" or len(m.questions) < 6][:10]},
            "list": [a for a in m.applied_answers if not a.startswith("not used")][:14],
        }

    def step(self, i: int) -> dict:
        f = STEPS[i]
        out = {"title": f[0], "text": f[1], "step": i + 1, "of": len(STEPS)}
        out.update(getattr(self, f[2])() or {})
        return out

    # ---------- steps ----------
    def intro(self):
        return {"summary": "Weber Beverages, Saarbrücken: a new drinks warehouse. Shelves up, cold room humming, "
                           "trucks booked – and in SAP the building does not exist yet."}

    def r1(self):
        return self._round(1)

    def r2(self):
        return self._round(2)

    def r3(self):
        return self._round(3)

    def r4(self):
        if self.work.exists():
            shutil.rmtree(self.work)
        self.run = Run.create(self.work, [self.files_dir / FILE], self.chat(4), self.s4_dir)
        res = self.run.plan()
        model, checks, _ = self.run.build()
        out = self._round(4)
        out["table"] = {"head": ["Check", "Result", "What"],
                        "rows": [[c.id, c.status, c.title + (f" – {c.note}" if c.note and c.id != "D2" else "")]
                                 for c in checks]}
        out["summary"] += f" · data complete: {res['door1_complete']}, checks passed: {res['door2_checks']}"
        return out

    def preview(self):
        return {"summary": "One page in plain language for Anna – no SAP words.",
                "html": self.run.path("preview.html").read_text(encoding="utf-8")}

    def approve(self):
        a = self.run.approve("Anna, Weber Beverages", "approved in the demo")
        return {"summary": f"Approved by {a['by']} for version {a['fingerprint']}. Any later change needs a new approval."}

    def export(self):
        steps = self.run.export()
        return {"summary": "Import files in SAP's own templates, numbered in load order, and a short list of what a "
                           "person types in by hand.",
                "table": {"head": ["Step", "Type", "What", "LGM app", "File / entries", "Expected"],
                          "rows": [[s["no"], s["kind"], s["title"], s["app"],
                                    s["file"] or "; ".join(", ".join(str(v) for k, v in e.items()
                                                                     if k in ("Storage Area ID", "Work Center", "Cut-off"))
                                                           for e in s["entries"]), s["expected"]] for s in steps]}}

    def _verify_table(self, res):
        return {"head": ["Step", "Result", "Found / planned", "Details"],
                "rows": [[s["step"], s["status"], f"{s['found']} / {s['expected']}",
                          "; ".join(["missing " + x for x in s["missing"][:3]] + s["different"][:3]) or (s["note"] or "")]
                         for s in res["plan"]]}

    def wrong_import(self):
        res = self.run.verify(self.run.simulate_lgm(drop_bin="A-03-07"))
        return {"summary": "Simulated: one shelf did not make it into LGM. Agent 007+ compares LGM's export with "
                           "the blueprint – step 3 does not match, so steps 4 to 7 stay locked.",
                "table": self._verify_table(res)}

    def right_import(self):
        res = self.run.verify(self.run.simulate_lgm())
        return {"summary": "The storage bin file is imported again. Every step matches – only the cut-off rule "
                           "waits for the person who entered it.", "table": self._verify_table(res)}

    def smoke(self):
        self.run.confirm("step7", "warehouse team (demo)", "cut-off rule entered (simulated)")
        self.run.confirm("liveSmoke", "warehouse team (demo)", "live test SIMULATED in the demo")
        sm = self.run.load("smoke.json")
        return {"summary": f"Smoke test on {sm['basis']}: {sm['status']}. The live checklist is confirmed by the "
                           "warehouse team (simulated in the demo).",
                "table": {"head": ["Test", "Result", "What happened"],
                          "rows": [[t["id"], t["status"], t["title"] + ": " + " → ".join(t["steps"])]
                                   for t in sm["tests"]]}}

    def report(self):
        rep = self.run.report()
        return {"summary": f"{rep['status']}: every gate is green. Conrad reads one page, not hundreds of rows.",
                "html": self.run.path("readiness_report.html").read_text(encoding="utf-8")}

    def signoff(self):
        rep = self.run.signoff("Consultant Conrad", "checked the yellow lines")
        t = self.run.load("site_template.json")
        return {"summary": f"{rep['status']}. The go-live is saved as template '{t['template']}' – "
                           "the next warehouse starts further ahead.",
                "html": self.run.path("readiness_report.html").read_text(encoding="utf-8")}


STEPS = [
    ("The mission", "Anna runs a new drinks warehouse. She knows crates, not SAP. Click Next to follow "
                    "Agent 007+ from her files to the go-live.", "intro"),
    ("1 · Anna's files + SAP S/4HANA", "Agent 007+ reads Anna's stock list and the product data in S/4HANA. "
     "Where they disagree – 20 or 24 bottles in a crate? – it asks instead of guessing.", "r1"),
    ("2 · Anna answers", "Anna answers in the chat. The model is rebuilt – and because the chocolate milk must be "
     "chilled, a new question appears: its shelf A-03-07 is not cooled.", "r2"),
    ("3 · Anna answers again", "Yes: A-03-07 becomes part of the cold room. One question is left, and only S/4HANA can "
     "fix it – after the agreed rounds it goes to the consultant.", "r3"),
    ("4 · The consultant decides", "Conrad leaves the fresh milk out until S/4HANA is extended. Nothing is red now; "
     "door one and door two open.", "r4"),
    ("5 · Door three: the preview", "Anna gets one page: her site, and one bottle moving step by step.", "preview"),
    ("6 · Anna approves", "This is the last moment when a change costs seconds instead of days.", "approve"),
    ("7 · The import files", "LGM has no setup API, so a person presses 'import'. Agent 007+ prepares everything "
     "in load order: first the cold room, then the shelf, then the bottle.", "export"),
    ("8 · Something goes wrong", "After every step, LGM's own export is compared with the blueprint.", "wrong_import"),
    ("9 · Fixed", "Only a match opens the next step.", "right_import"),
    ("10 · The smoke test", "A test delivery, an express order before and after the cut-off, and the stock "
     "compared with S/4HANA.", "smoke"),
    ("11 · The readiness report", "Everything on one page for the consultant.", "report"),
    ("12 · Sign-off: go-live", "Conrad checks the yellow lines and signs. Mission complete.", "signoff"),
]
