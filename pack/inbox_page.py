"""A portable, script-free handover. Never insert raw notes or load anything remotely."""
from html import escape

from .inbox import INSPECT, facts, heading, label, next_step, shown
from .report import admin_warnings

STYLE = """
*{box-sizing:border-box}
:root{color-scheme:light;--ink:#152b3c;--fg:#405665;--paper:#fbfaf6;--line:#c0c6c2;--rust:#8b341f;--sea:#126557}
body{margin:0;background:var(--paper);color:var(--ink);font:1rem/1.53 system-ui,sans-serif;overflow-wrap:anywhere}
main,header,footer{max-width:64rem;margin:auto;padding:1.55rem clamp(1rem,5vw,3rem)}
header{border-top:.36rem solid var(--ink);padding-bottom:.6rem}
.mast,.status,dt{font-weight:680;letter-spacing:.045em;font-size:.81rem}
.mast{display:flex;flex-wrap:wrap;align-items:center;gap:.45rem .7rem;overflow-wrap:normal}
.mast svg{flex:none}
.mast span{flex:1 1 7em;border-left:1px solid var(--line);padding-left:.7rem;color:var(--fg)}
.scope{color:var(--fg);font-size:.92rem;margin:.5rem 0 0}
.top,.row{display:flex;align-items:baseline;justify-content:space-between;gap:.45rem 1rem;flex-wrap:wrap}
h1,h2{font-weight:540;line-height:1.1;margin:.25rem 0;letter-spacing:-.043em}
h1{font-weight:650;font-size:clamp(2.4rem,6.6vw,4.2rem)}
h2{font:1.78rem/1.13 Georgia,serif;letter-spacing:-.02em;margin:.55rem 0 1.15rem;max-width:34em}
.top p{font-variant-numeric:tabular-nums;font-weight:700;font-size:1.08rem}
p{margin:.5rem 0}.notice{font-weight:590;color:var(--rust)}
article{border-top:2px solid currentColor;padding:1rem 0 2.4rem;--accent:var(--rust)}
article.verified{--accent:var(--sea)}
.status{color:var(--accent);margin-top:0;letter-spacing:.02em}
time,.meta,footer,dt{color:var(--fg)}
.meta span{display:inline-block}
time,code,pre{font: .92rem/1.5 ui-monospace,monospace}
dl{display:grid;grid-template-columns:repeat(3,1fr);margin:0 0 .75rem;gap:0 1rem}
dl>div{border-top:1px solid var(--line);padding:.55rem 0}
dt{letter-spacing:0}dd{margin:0;font-size:1.08rem;font-weight:620}
summary,a{cursor:pointer;min-height:2.75rem;padding:.65rem 0;font-weight:690;text-decoration:underline;
text-decoration-thickness:1px;text-underline-offset:.2em;color:var(--ink)}
:focus-visible{outline:3px solid #2369a5;outline-offset:3px}
pre{margin:0;white-space:pre-wrap;overflow-wrap:anywhere;padding:1rem;background:#edf0ed;border-left:3px solid var(--accent)}
@media screen{pre .claim{display:inline-block;max-width:100%;vertical-align:top}}
footer{padding-top:.75rem;border-top:1px solid var(--line);font-size:.92rem}
@media (max-width:37rem){dl{display:block}dl>div{padding:.35rem 0}article{padding-bottom:1.5rem}
pre{font-size:.86rem;padding:.7rem}.top{gap:0}h2{font-size:1.5rem}}
@media print{body{background:white;font-size:10pt}main,header,footer{padding:.6rem 0}h1{font-size:24pt}h2{font-size:16pt}
article{break-inside:avoid;padding-bottom:.6rem}summary{display:none}pre{font-size:8pt;white-space:pre-wrap}
details::details-content{display:block;content-visibility:visible}}
"""


def _detail(status, text):
    """Keep a short negative answer together when it wraps past its column label."""
    content = escape(text)
    if status in ("stopped", "incomplete"):
        # Only fixed alert phrases. Never format a matching phrase in operator notes.
        for phrase in (
            "No closing fence recorded", "no pass recorded", "No temporary fence pass recorded",
            "No opening pass or turn recorded", "no turn recorded", "No restoration record",
            "No policy submission recorded", "No request recorded", "No record",
            "No retry record", "No close record", "no result recorded", "no attempt",
            "Not attempted by executor", "Not attempted after decline", "No executor dispatch recorded",
        ):
            content = content.replace(phrase, f'<span class="claim">{phrase}</span>')
    return content


def _entry(row, detail, selected):
    status = row["status"]
    is_selected = " <span>· Selected as default report</span>" if selected else ""
    when = row["last_event"]
    clock = '<span>Event time unknown</span>'
    if when:
        value = when.replace("T", " ").replace("Z", " UTC")
        clock = f'<time datetime="{escape(when)}">{escape(value)}</time>'
    values = (("T-1007 · Executor restart", "executor_restart"), ("Executor comment", "executor_comment"),
              ("T-1013 · Access", "policy"))
    cells = "".join(f"<div><dt>{name}</dt><dd>{escape(label(row, key).capitalize())}</dd></div>"
                    for name, key in values)
    warning = "".join(f'<p class="notice">{escape(msg)}</p>'
                      for msg in admin_warnings(row["operator_turn_admin"] or []))
    more = {"verified": "Read the six-ticket handover", "stopped": "Read the interruption alert",
            "incomplete": "Review the partial journal", "unavailable": "Check the evidence error"}[status]
    return f"""<article class="{escape(status)}">
<div class="row"><p class="status">{escape(facts(row))}</p>{clock}</div>
<p class="meta">Shift <code>{escape(row['path'])}</code>{is_selected}</p>
<h2>{escape(next_step(row))}</h2>
<dl>{cells}</dl>{warning}
<details><summary>{more}</summary><pre>{_detail(status, detail)}</pre></details>
</article>"""


def page(data, details, *, rehearsal=False):
    selected = data["selected"]
    warning = "" if selected else '<p class="notice">Selection unavailable. Check latest in the evidence root.</p>'
    if data.get("error"):
        warning += f'<p class="notice">{escape(data["error"])}</p>'
    advice = INSPECT if data["exit_code"] else "Each pack verified offline. Review the operator notes before acting."
    visible, omitted = shown(data)
    rows = "".join(_entry(r, details[r["shift"]], r["shift"] == selected) for r in visible)
    rows += f'<p class="meta">{escape(omitted)}</p>' if omitted else ""
    scope = "SYNTHETIC EXERCISE" if rehearsal else "LOCAL EVIDENCE"
    note = "Private snapshot · Row paths are relative to the evidence root"
    if rehearsal:
        note = "Sample handover · Simulated operator, approvals and policy records"
        advice = ("The latest shift passed. Should you restart the worker? "
                  "Read both records before taking over.")
        warning = """<details><summary>Check your decision</summary>
<p>Hold the restart. The stopped shift recorded a restart and a comment, both unverified.
Check the loaded policy first, then inspect the worker and ticket. The later shift ran
on fresh mock state. Its closing fence cannot settle the earlier gap.</p></details>"""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shift inbox · Nachtwache</title><style>{STYLE}</style></head>
<body><header><div class="mast">
<svg viewBox="0 0 40 30" width="38" height="29" aria-hidden="true">
<path d="M1 22a19 19 0 1 1 38 0Z" fill="#152b3c"/>
<path d="M9 22a11 11 0 1 1 22 0Z" fill="#ffbe72"/>
<path d="M4 26h32m-25 3h18" stroke="#152b3c" stroke-width="1.5"/></svg>
NACHTWACHE <span>{scope}</span></div>
<div class="top"><h1>Shift inbox</h1><p>{heading(data)}</p></div>
<p>{advice}</p>{warning}</header>
<main>{rows}</main>
<footer><p>{note} · Times refer to the last journal entry in each shift.
This page cannot show current service state or authorize a change.</p>
<p>Offline verification checks internal consistency. It cannot identify the reviewer
or detect a complete rewrite. A fence pass covers what it probes.</p></footer></body></html>"""
