"""Command line.

Milestones 1-2: build a warehouse model from customer files (and S/4HANA).

    python -m agent007 build FILE [FILE ...] [--chat answers.json] [--template NAME_OR_PATH]
                             [--s4 FOLDER_OR_URL] [--out model.json]

Milestone 3, one run folder per warehouse:
    python -m agent007 plan RUN FILE [FILE ...] --chat answers.json [--s4 FOLDER_OR_URL]
    python -m agent007 approve RUN --by "Anna"
    python -m agent007 export RUN [--lgm-templates FOLDER]
    python -m agent007 simulate-lgm RUN [--drop-bin A-03-07]      (demo only: a simulated LGM)
    python -m agent007 verify RUN --exports FOLDER_WITH_LGM_EXPORTS
    python -m agent007 confirm RUN step7|liveSmoke --by NAME
    python -m agent007 report RUN
    python -m agent007 signoff RUN --by "Conrad"
    python -m agent007 demo RUN                                     (all steps on the sample data)

--s4 takes a folder with S/4HANA mock files (OData JSON) or the https:// address of a real
S/4HANA system (read only; user via --s4-user, password from the S4_PASSWORD variable).
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .builder import build_model, load_template
from .s4 import load_s4
from .pipeline import GateClosed, Run, demo


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agent007")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the warehouse model from customer files")
    b.add_argument("files", nargs="+")
    b.add_argument("--chat", help="JSON file with the guided-chat answers")
    b.add_argument("--template", default="small_beverage_wholesaler")
    b.add_argument("--s4", help="S/4HANA mock folder or https:// address of a real system")
    b.add_argument("--s4-user", help="user for a real S/4HANA system (password: S4_PASSWORD)")
    b.add_argument("--out", help="write the model as JSON to this file")
    p = sub.add_parser("plan", help="milestone 3: model, blueprint, checks and preview in a run folder")
    p.add_argument("run")
    p.add_argument("files", nargs="+")
    p.add_argument("--chat")
    p.add_argument("--s4")
    p.add_argument("--template", default="small_beverage_wholesaler")
    for name, helptext in (("approve", "the client approves the preview"), ("signoff", "the consultant signs off")):
        x = sub.add_parser(name, help=helptext)
        x.add_argument("run")
        x.add_argument("--by", required=True)
        x.add_argument("--note")
    x = sub.add_parser("export", help="import files and manual entry list in load order")
    x.add_argument("run")
    x.add_argument("--lgm-templates", help="folder with the real LGM templates to fill")
    x = sub.add_parser("simulate-lgm", help="DEMO ONLY: write the exports a simulated LGM would show")
    x.add_argument("run")
    x.add_argument("--drop-bin", help="leave one bin out to show a mismatch")
    x.add_argument("--upto-step", type=int, default=7)
    x = sub.add_parser("verify", help="compare LGM exports with the blueprint, then the smoke test")
    x.add_argument("run")
    x.add_argument("--exports", help="folder with the LGM exports (default: the simulated ones)")
    x = sub.add_parser("confirm", help="a person confirms the cut-off rule (step7) or the live test (liveSmoke)")
    x.add_argument("run")
    x.add_argument("what", choices=["step7", "liveSmoke"])
    x.add_argument("--by", required=True)
    x.add_argument("--note")
    x = sub.add_parser("report", help="write the readiness report")
    x.add_argument("run")
    x = sub.add_parser("demo", help="the whole mission on the sample data with a simulated LGM")
    x.add_argument("run")
    args = ap.parse_args(argv)
    if args.cmd != "build":
        try:
            return run_step(args)
        except GateClosed as e:
            print(f"Not yet: {e}")
            return 2

    chat = json.load(open(args.chat, encoding="utf-8")) if args.chat else None
    kw = {}
    if args.s4 and args.s4.startswith("http"):
        kw = {"user": args.s4_user, "password": os.environ.get("S4_PASSWORD"),
              "plant": (chat or {}).get("plant")}
    s4 = load_s4(args.s4, **kw)
    model = build_model(args.files, load_template(args.template), chat, s4)
    data = model.to_dict()
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    s = data["summary"]
    print(f"Model: {len(model.products)} products, {len(model.bins)} bins, {len(model.stock)} stock lines")
    print(f"Values: {s['ok']} ok, {s['assumed']} assumed, {s['missing']} missing, {s['conflict']} conflict")
    if s4:
        print(f"S/4HANA: {s4.system}, {len(s4.products)} products, plants {', '.join(s4.plants)}")
    for note in model.file_notes + model.s4_notes:
        print(f"  note: {note}")
    for a in model.applied_answers:
        print(f"  answer {a}")
    print(f"Open questions, round {model.round} ({len(model.questions)}):")
    for q in model.questions:
        tag = q.kind + (", to " + q.owner if q.owner != "customer" else "") + (", fix in " + q.fix_in if q.fix_in else "")
        print(f"  {q.id} [{tag}] {q.text}")
    if args.out:
        print(f"Written: {args.out}")
    return 0


def run_step(args) -> int:
    if args.cmd == "demo":
        log = demo(args.run)
        print(f"Demo run in {args.run}: {log['plan']['version']} -> {log['signoff']}")
        print(f"  open {args.run}/preview.html and {args.run}/readiness_report.html")
        return 0
    if args.cmd == "plan":
        run = Run.create(args.run, args.files, args.chat, args.s4, args.template)
        res = run.plan()
        model, checks, _ = run.build()
        print(f"Version {res['version']}: data complete {res['door1_complete']}, checks passed {res['door2_checks']}")
        for c in checks:
            if c.status != "pass":
                print(f"  {c.id} {c.status}: {c.title} {', '.join(c.items[:3])}")
        for q in model.questions:
            print(f"  {q.id} [{q.kind}, {q.owner}] {q.text}")
        print(f"Preview: {run.path('preview.html')}")
        return 0
    run = Run(args.run)
    if args.cmd == "approve":
        a = run.approve(args.by, args.note)
        print(f"Approved by {a['by']}: version {a['fingerprint']}")
    elif args.cmd == "export":
        for s in run.export(args.lgm_templates):
            print(f"  step {s['no']} [{s['kind']}] {s['title']}: {s['file'] or 'manual entry list'} ({s['expected']})")
        print(f"Files: {run.path('import')}")
    elif args.cmd == "simulate-lgm":
        print(f"SIMULATED LGM exports (demo only): {run.simulate_lgm(args.drop_bin, args.upto_step)}")
    elif args.cmd == "verify":
        res = run.verify(args.exports or run.path("lgm_exports_SIMULATED"))
        for s in res["plan"]:
            extra = "; ".join(s["missing"][:3] + s["different"][:3]) or (s["note"] or "")
            print(f"  step {s['step']} {s['status']}: {s['found']}/{s['expected']} {extra}")
        print(f"Smoke test ({res['smoke']['basis']}): {res['smoke']['status']}")
        for t in res["smoke"]["tests"]:
            print(f"  {t['id']} {t['status']}: {t['title']}")
    elif args.cmd == "confirm":
        run.confirm(args.what, args.by, args.note)
        print(f"Confirmed {args.what} by {args.by}")
    elif args.cmd in ("report", "signoff"):
        rep = run.report() if args.cmd == "report" else run.signoff(args.by, args.note)
        print(f"{rep['status']} (version {rep['version']})")
        for g in rep["gates"]:
            print(f"  {'OK ' if g['ok'] else 'NO '} {g['gate']} {g.get('detail') or ''}")
        print(f"Report: {run.path('readiness_report.html')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
