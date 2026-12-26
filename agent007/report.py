"""Milestone 3, end: the readiness report and the consultant's sign-off.

One page the consultant reads instead of hundreds of rows: what was planned and what LGM
contains, which checks passed, the yellow assumptions to look at, the client's approval, the
load steps, the smoke test, and who signed. The consultant can only sign when every gate is
green; the signature is bound to the model's fingerprint.
"""
from __future__ import annotations

import html
from typing import List, Optional

from .blueprint import fingerprint
from .checks import Check, doors
from .model import WarehouseModel
from .preview import assumed_groups

e = lambda x: html.escape("" if x is None else str(x))


def gates(model, checks: List[Check], approval: Optional[dict], plan: Optional[List[dict]],
          smoke: Optional[dict], confirmations: Optional[dict]) -> List[dict]:
    fp = fingerprint(model)
    d = doors(checks)
    confirmations = confirmations or {}
    g = [
        {"gate": "Data complete (no red values)", "ok": d["door1_complete"]},
        {"gate": "All checks passed", "ok": d["door2_checks"]},
        {"gate": "Client approved this version",
         "ok": bool(approval and approval.get("fingerprint") == fp),
         "detail": (f"approved by {approval['by']} on {approval['at']}" if approval and approval.get("fingerprint") == fp
                    else "approved an older version: approve again" if approval else "not approved yet")},
        {"gate": "Every load step done and matched in LGM",
         "ok": bool(plan) and all(s["status"] == "match" for s in plan),
         "detail": "; ".join(f"step {s['step']}: {s['status']}" for s in plan if s["status"] != "match")
         if plan else "not verified yet"},
        {"gate": "Smoke test passed (on LGM's exports)",
         "ok": bool(smoke) and smoke["status"] == "pass" and smoke["basis"] == "LGM exports",
         "detail": None if not smoke else ("" if smoke["basis"] == "LGM exports" else "ran on the blueprint only")},
        {"gate": "Live test in LGM confirmed",
         "ok": bool(confirmations.get("liveSmoke")),
         "detail": (f"confirmed by {confirmations['liveSmoke']['by']} on {confirmations['liveSmoke']['at']}"
                    if confirmations.get("liveSmoke") else "checklist not confirmed yet")},
    ]
    return g


def build_report(model: WarehouseModel, checks: List[Check], approval=None, plan=None, smoke=None,
                 confirmations=None, signoff=None) -> dict:
    g = gates(model, checks, approval, plan, smoke, confirmations)
    ready = all(x["ok"] for x in g)
    fp = fingerprint(model)
    valid_sign = bool(signoff and signoff.get("fingerprint") == fp and ready)
    planned = {s["title"]: (s["expected"], s["found"]) for s in (plan or [])}
    return {
        "warehouse": model.site["warehouse"].value, "site": model.site["name"].value,
        "plant": model.site["plant"].value, "version": fp, "round": model.round,
        "ready": ready, "gates": g,
        "numbers": {k: {"planned": v[0], "inLGM": v[1]} for k, v in planned.items()},
        "summary": model.summary(),
        "checks": [c.to_dict() for c in checks],
        "yellow": [{"what": a, "value": b, "source": c, "count": n, "examples": ex}
                   for a, b, c, n, ex in assumed_groups(model)],
        "answers": model.applied_answers,
        "leftOut": [a for a in model.applied_answers if a.startswith("left out")],
        "approval": approval, "plan": plan, "smoke": smoke, "confirmations": confirmations or {},
        "signoff": signoff if valid_sign else None,
        "status": "SIGNED OFF – GO-LIVE" if valid_sign else ("READY FOR SIGN-OFF" if ready else "NOT READY"),
    }


def render_report(rep: dict) -> str:
    color = "#27500a" if rep["ready"] else "#8a1f1f"
    gates_html = "".join(f"<tr><td>{'✅' if g['ok'] else '❌'}</td><td>{e(g['gate'])}</td>"
                         f"<td class='m'>{e(g.get('detail') or '')}</td></tr>" for g in rep["gates"])
    nums = "".join(f"<tr><td>{e(k)}</td><td>{v['planned']}</td><td>{v['inLGM']}</td>"
                   f"<td>{'✅' if v['planned'] == v['inLGM'] else '❌'}</td></tr>" for k, v in rep["numbers"].items())
    checks = "".join(f"<li>{'✅' if c['status'] == 'pass' else '⚠️' if c['status'] == 'warn' else '❌'} {e(c['id'])} "
                     f"{e(c['title'])}{(' – ' + e(', '.join(c['items'][:4]))) if c['items'] and c['id'] != 'D2' else ''}"
                     f"{(' <span class=m>(' + e(c['note']) + ')</span>') if c.get('note') else ''}</li>"
                     for c in rep["checks"])
    yellow = "".join(f"<tr><td>☐</td><td>{e(y['what'])}</td><td><b>{e(y['value'])}</b></td><td class='m'>{e(y['source'])}</td>"
                     f"<td>{y['count']}</td><td class='m'>{e(', '.join(y['examples']))}</td></tr>" for y in rep["yellow"])
    smoke = rep.get("smoke") or {}
    tests = "".join(f"<li>{'✅' if t['status'] == 'pass' else '➖' if t['status'] == 'skipped' else '❌'} "
                    f"{e(t['id'])} {e(t['title'])}<br><span class='m'>{e(' → '.join(t['steps']))}</span></li>"
                    for t in smoke.get("tests", []))
    live_c = rep["confirmations"].get("liveSmoke")
    live = "".join(f"<li>{'☑' if live_c else '☐'} {e(x)}</li>" for x in smoke.get("liveChecklist", []))
    left = "".join(f"<li>{e(x)}</li>" for x in rep["leftOut"])
    ap = rep.get("approval")
    so = rep.get("signoff")
    sign_html = (f"<p>Signed off by <b>{e(so['by'])}</b> on {e(so['at'])} for version {e(so['fingerprint'])}."
                 f"{(' Note: ' + e(so['note'])) if so.get('note') else ''}</p>") if so else \
        ("<p>Signature: ______________________ &nbsp; Date: __________</p>"
         "<p class='m'>Sign with <code>python -m agent007 signoff RUN_FOLDER --by NAME</code>. "
         "Possible only when every gate above is ✅.</p>")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Readiness report {e(rep['warehouse'])}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:900px;margin:20px auto;color:#1d2433;font-size:13px;line-height:1.4}}
h1{{font-size:20px;margin:0}}h2{{font-size:14px;margin:16px 0 4px;border-bottom:1px solid #e3e6ec}}
table{{border-collapse:collapse;width:100%}}td,th{{padding:3px 6px;text-align:left;border-bottom:1px solid #f0f1f4;vertical-align:top}}
.m{{color:#6b7280;font-size:12px}}.status{{font-size:18px;font-weight:700;color:{color};border:2px solid {color};
padding:6px 12px;border-radius:8px;display:inline-block;margin:8px 0}}ul{{margin:4px 0;padding-left:20px}}
.sign{{border:2px solid #1e3a8a;border-radius:8px;padding:8px 14px;margin-top:14px}}
@media print{{body{{margin:0}}}}</style></head><body>
<h1>Readiness report · warehouse {e(rep['warehouse'])}</h1>
<p class="m">{e(rep['site'])} · plant {e(rep['plant'])} · version {e(rep['version'])} · answer round {rep['round']}</p>
<div class="status">{e(rep['status'])}</div>
<h2>Gates</h2><table>{gates_html}</table>
<h2>Planned vs. found in LGM</h2><table><tr><th>Step</th><th>Planned</th><th>In LGM</th><th></th></tr>{nums or '<tr><td colspan=4>not verified yet</td></tr>'}</table>
<h2>Checks</h2><ul>{checks}</ul>
<h2>For the consultant: the yellow lines (assumed, not confirmed by the client)</h2>
<table><tr><th></th><th>What</th><th>Value</th><th>Why</th><th>#</th><th>e.g.</th></tr>{yellow or '<tr><td colspan=6>none</td></tr>'}</table>
{('<h2>Left out of this go-live</h2><ul>' + left + '</ul>') if left else ''}
<h2>Client approval</h2><p>{(e(ap['by']) + ' approved version ' + e(ap['fingerprint']) + ' on ' + e(ap['at'])) if ap else 'not approved yet'}</p>
<h2>Smoke test <span class="m">({e(smoke.get('basis', 'not run'))})</span></h2><ul>{tests or '<li>not run yet</li>'}</ul>
<h2>Live test in LGM</h2><ul>{live}</ul>
<p class="m">{(e('confirmed by ' + live_c['by'] + ' on ' + live_c['at'])) if live_c else 'not confirmed yet'}</p>
<div class="sign"><b>Consultant sign-off</b>{sign_html}</div>
</body></html>"""
