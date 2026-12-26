"""Milestone 3, door three: one page in plain language for the customer to approve.

No SAP words where a warehouse manager would not use them. It shows the site, one product's
journey (the screenplay's bottle), what the customer told us and what we assumed. Approval is
bound to the model's fingerprint: any later change needs a new approval.
"""
from __future__ import annotations

import datetime as dt
import html
from collections import Counter, defaultdict
from typing import List

from . import units
from .blueprint import fingerprint
from .checks import Check, minute_str
from .blueprint import parse_time
from .model import ASSUMED, WarehouseModel

LABELS = {
    "baseUnit": "Counted in pieces", "storageCondition": "Stored at room temperature",
    "bestBeforeTracking": "Best-before dates", "maxWeight": "Maximum weight per shelf place",
    "weightUnit": "Weight unit", "storageArea": "Storage area of a shelf", "bin": "Fixed shelf for putaway",
    "siteId": "Site number", "grossWeightPerPackingUnitKg": "Weight of a full packing unit",
    "id": "Name", "description": "Description", "temperature": "Temperature",
    "bufferBin": "Packing station place", "processingBin": "Packing station place",
    "s4Product": "Link to the SAP product", "expressCutOff": "Express cut-off",
}

e = lambda x: html.escape("" if x is None else str(x))


def assumed_groups(model: WarehouseModel) -> List[tuple]:
    """Yellow values grouped by what was assumed and why: (label, value, source, count, examples)."""
    groups = defaultdict(list)
    for where, name, v in model.all_values():
        if v.status == ASSUMED:
            source = v.source.split(" (")[0]
            value = "" if isinstance(v.value, list) else str(v.value)
            groups[(LABELS.get(name, name), source)].append((where, value))
    out = []
    for (label, source), items in groups.items():
        values = {val for _w, val in items}
        shown = values.pop() if len(values) == 1 else f"{len(values)} different values"
        same = len({v for _x, v in items}) == 1
        examples = [w if same else f"{w.split(' ')[-1].split('@')[0]} → {val}" for w, val in items[:3]]
        out.append((label, shown, source, len(items), examples))
    return sorted(out, key=lambda x: -x[3])


FIELD_WORDS = {
    "piecesPerPackingUnit": "pieces per packing unit", "grossWeightPerPackingUnitKg": "weight of a full unit (kg)",
    "storageCondition": "storage", "stockCheck": "stock count", "temperatureCheck": "move to area",
    "maxWeight": "maximum weight per shelf place (kg)", "s4Product": "SAP product", "include": "include",
    "bin": "shelf", "quantity": "quantity", "plant": "plant",
}


def plain_answer(text: str) -> str:
    """'product MM-400 / piecesPerPackingUnit = 20' -> 'MM-400: pieces per packing unit 20'."""
    try:
        about, rest = text.split(" / ", 1)
        field, value = rest.split(" = ", 1)
    except ValueError:
        return text
    who = about.split(" ", 1)[-1] if about.split(" ", 1)[0] in ("product", "stock") else about
    if field == "storageCondition" and about == "products":
        return f"other products at room temperature: {value}"
    return f"{who.split('@')[0] if '@' in who else who}: {FIELD_WORDS.get(field, field)} {value}"


def journey(model: WarehouseModel) -> List[str]:
    pid = model.settings["featureProduct"].value if model.settings.get("featureProduct") else None
    if not pid or pid not in model.products:
        return []
    p = model.products[pid]
    name = p["description"].value or pid
    fixed = next((f["bin"].value for f in model.fixed_bins if f["customerItem"].value == pid), None)
    area = model.areas.get(model.bins[fixed]["storageArea"].value) if fixed in model.bins else None
    gr = next((b for b, r in model.bins.items() if r["storageArea"].value == "GR"), None)
    ws = next(iter(model.work_centers.values()), None)
    cut = model.settings.get("expressCutOff")
    lines = [f"A delivery of <b>{e(name)}</b> arrives at the goods receipt place <b>{e(gr or '–')}</b>."]
    if fixed:
        lines.append(f"It is put away to its own shelf <b>{e(fixed)}</b> in <b>{e(area['description'].value if area else '')}</b>"
                     f" ({e(area['temperature'].value if area else '')}).")
    if cut is not None and cut.value:
        h, m = parse_time(cut.value)
        lines.append(f"An express order comes in at <b>{minute_str(h * 60 + m - 30)}</b>: it is picked from "
                     f"{e(fixed or 'its shelf')} and packed at <b>{e(ws['description'].value if ws else 'the packing station')}</b>.")
        lines.append(f"It leaves <b>today</b> with the {e(cut.value)} express. An order at "
                     f"{minute_str(h * 60 + m + 30)} leaves tomorrow.")
    elif ws:
        lines.append(f"An order is picked and packed at <b>{e(ws['description'].value)}</b>.")
    return lines


def render_preview(model: WarehouseModel, checks: List[Check]) -> str:
    s = model.site
    areas = Counter(b["storageArea"].value for b in model.bins.values())
    pieces = sum(x["quantity"].value or 0 for x in model.stock_upload)
    left_out = [a for a in model.applied_answers if a.startswith("left out")]
    told = [plain_answer(a.split(": ", 1)[1]) for a in model.applied_answers if a.startswith("applied")]
    warn = [c for c in checks if c.status == "warn" and c.id != "D2"]
    fails = [c for c in checks if c.status == "fail"]
    area_rows = "".join(
        f"<tr><td>{e(a.key)}</td><td>{e(a['description'].value)}</td><td>{e(a['temperature'].value)}</td>"
        f"<td>{areas.get(a.key, 0)}</td></tr>" for a in model.areas.values())
    yellow = "".join(f"<li>{e(lbl)}: <b>{e(val)}</b> <span class='m'>({e(src)}; {n}×, e.g. {e(', '.join(ex))})</span></li>"
                     for lbl, val, src, n, ex in assumed_groups(model)[:12])
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Preview: warehouse {e(s['warehouse'].value)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:820px;margin:24px auto;color:#1d2433;font-size:14px;line-height:1.45}}
h1{{font-size:22px;margin:0}}h2{{font-size:15px;margin:18px 0 6px}}table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #e3e6ec;padding:4px 6px;text-align:left}}.m{{color:#6b7280;font-size:12px}}
.box{{border:2px solid #1e3a8a;border-radius:8px;padding:10px 14px;margin-top:14px}}.bad{{color:#8a1f1f}}
ol li{{margin-bottom:4px}}</style></head><body>
<h1>Your new warehouse in SAP – please check</h1>
<p class="m">{e(s['name'].value)} · warehouse {e(s['warehouse'].value)} · plant {e(s['plant'].value)}
{('· ' + e(s['plantName'].value)) if s.get('plantName') else ''} · version {fingerprint(model)} · {dt.date.today().isoformat()}</p>
<h2>What will be set up</h2>
<p>{len(model.areas)} areas, {sum(1 for b in model.bins.values() if b['level'].value is not None)} shelf places
plus {sum(1 for b in model.bins.values() if b['level'].value is None)} floor and work places,
{len(model.products)} products, {len(model.stock_upload)} stock places with {int(pieces)} pieces,
{len(model.work_centers)} packing station(s){', express cut-off ' + e(model.settings['expressCutOff'].value) if model.settings.get('expressCutOff') and model.settings['expressCutOff'].value else ''}.</p>
<table><tr><th>Area</th><th>What it is</th><th>Temperature</th><th>Places</th></tr>{area_rows}</table>
<h2>One product, step by step</h2><ol>{''.join(f'<li>{x}</li>' for x in journey(model))}</ol>
<h2>What you told us</h2><p>{e('; '.join(told)) or 'no answers yet'}</p>
{('<h2>Left out</h2><p>' + '<br>'.join(e(x) for x in left_out) + '</p>') if left_out else ''}
<h2>What we assumed – please check</h2><ul>{yellow or '<li>nothing</li>'}</ul>
{('<p class="m">Also worth a look: ' + e('; '.join(c.title + ' (' + ', '.join(c.items[:3]) + ')' for c in warn)) + '</p>') if warn else ''}
{('<p class="bad"><b>Not ready to approve:</b> ' + e('; '.join(c.title for c in fails)) + '</p>') if fails else ''}
<div class="box"><b>Your decision</b><br>Approve · Ask for changes · Let me talk to a person<br>
<span class="m">This is the last moment when a change costs seconds instead of days. The approval is valid for version {fingerprint(model)} only.</span></div>
</body></html>"""
