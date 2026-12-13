"""Command line: build a warehouse model from customer files.

    python -m agent007 build FILE [FILE ...] [--chat answers.json] [--template NAME_OR_PATH] [--out model.json]
"""
from __future__ import annotations

import argparse
import json
import sys

from .builder import build_model, load_template


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="agent007")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the warehouse model from customer files")
    b.add_argument("files", nargs="+")
    b.add_argument("--chat", help="JSON file with the guided-chat answers")
    b.add_argument("--template", default="small_beverage_wholesaler")
    b.add_argument("--out", help="write the model as JSON to this file")
    args = ap.parse_args(argv)

    chat = json.load(open(args.chat, encoding="utf-8")) if args.chat else None
    model = build_model(args.files, load_template(args.template), chat)
    data = model.to_dict()
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    s = data["summary"]
    print(f"Model: {len(model.products)} products, {len(model.bins)} bins, {len(model.stock)} stock lines")
    print(f"Values: {s['ok']} ok, {s['assumed']} assumed, {s['missing']} missing, {s['conflict']} conflict")
    for note in model.file_notes:
        print(f"  note: {note}")
    print(f"Open questions ({len(model.questions)}):")
    for q in model.questions:
        print(f"  {q.id} [{q.about}] {q.text}")
    if args.out:
        print(f"Written: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
