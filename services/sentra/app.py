"""Compatibility wrapper for the canonical Sentra policy engine.

The compatibility image keeps its historical routes but does not maintain a
second identity, policy, evidence, or verdict store implementation.
"""
from __future__ import annotations

import sys
from pathlib import Path

# The repository layout and the compatibility container layout differ.  Make
# the canonical package importable in both without copying a second policy.
_HERE = Path(__file__).resolve().parent
for _candidate in (_HERE / "deploy", _HERE.parent / "deploy", _HERE.parent.parent / "deploy"):
    if (_candidate / "szl_verticals").is_dir():
        sys.path.insert(0, str(_candidate))
        break

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse

from szl_verticals.core import PrincipalScope, SessionScope
from szl_verticals.sentra import (
    DESTRUCTIVE_ACTIONS,
    READ_ACTIONS,
    SENTRA_POLICY_REVISION,
    EvaluateRequest,
    evaluate_for_vertical,
    sentra_health,
    sentra_verdicts,
)

app = FastAPI(title="Sentra compatibility — canonical policy engine")


DASH = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CHAPAQ</title>
<style>
:root{--bg:#07090c;--panel:#10151c;--line:#243041;--ink:#e8eef6;--mute:#8ea0b5;--deny:#ff4d4f;--allow:#3dd68c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 ui-sans-serif,system-ui}
header{padding:28px 32px 16px;border-bottom:1px solid var(--line);background:linear-gradient(#1a0c0c,#07090c)}
h1{margin:0;font:700 42px/1 ui-monospace,monospace;letter-spacing:.08em;text-transform:uppercase}
.sub{color:var(--mute);margin-top:8px}main{display:grid;grid-template-columns:1fr 1fr;gap:20px;padding:24px 32px}
@media(max-width:900px){main{grid-template-columns:1fr}}.card{background:var(--panel);border:1px solid var(--line);padding:18px}
textarea,input,button,pre{font:13px/1.4 ui-monospace,monospace}textarea,input{width:100%;min-height:44px;background:#05070a;color:var(--ink);border:1px solid var(--line);padding:10px}
textarea{min-height:140px}button{margin-top:10px;background:var(--deny);color:#fff;border:0;padding:10px 16px;cursor:pointer;font-weight:700}
.gates{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-top:12px}.g{border:1px solid var(--line);padding:8px;font-size:12px}
.pass{border-color:#1f6f4a;color:var(--allow)}.fail{border-color:#7a1f24;color:var(--deny)}pre{white-space:pre-wrap;color:#c9d4e3}
.badge{display:inline-block;padding:2px 8px;border:1px solid var(--line);color:var(--mute);font-size:11px}
</style></head><body>
<header><div class="badge">SZLHOLDINGS / sentra</div><h1>CHAPAQ</h1>
<p class="sub">Canonical deny-by-default read-review engine. Signed verdicts. No auto-remediation.</p></header>
<main><section class="card"><h2>Evaluate</h2>
<label for="session">X-SZL-Session token</label><input id="session" autocomplete="off">
<textarea id="r">{"action":"read","resource":"prod/api","evidence_sha256":[]}</textarea>
<button onclick="go()">Run gates</button><div class="gates" id="gates"></div></section>
<section class="card"><h2>Verdict receipt</h2><pre id="o">waiting</pre></section></main>
<script>
async function go(){
  const j = await (await fetch('/v1/evaluate',{method:'POST',headers:{'content-type':'application/json','X-SZL-Session':document.getElementById('session').value},body:r.value})).json();
  o.textContent = JSON.stringify(j,null,2);
  gates.innerHTML = (j.gates_traversed||[]).map(g=>`<div class="g ${g.passed?'pass':'fail'}">${g.gate}<br>${g.state}</div>`).join('');
}
</script></body></html>
"""


@app.get("/", response_class=HTMLResponse)
def root():
    return DASH


@app.get("/healthz")
def healthz():
    return {"ok": True, "product": "Sentra", "display_name": "CHAPAQ", **sentra_health()}


@app.post("/v1/evaluate")
def evaluate(
    req: EvaluateRequest,
    session: SessionScope,
    principal: PrincipalScope,
):
    return evaluate_for_vertical(req, session, principal, "sentra")


@app.get("/v1/verdicts")
def verdicts(
    session: SessionScope,
    principal: PrincipalScope,
    limit: int = Query(50, ge=1, le=200),
):
    return sentra_verdicts(session, principal, limit)


@app.get("/v1/policies")
def policies():
    return {
        "policies": {
            "revision": SENTRA_POLICY_REVISION,
            "read_actions": sorted(READ_ACTIONS),
            "destructive_actions_require_offline_approval": sorted(DESTRUCTIVE_ACTIONS),
            "decision_scope": "READ_ONLY_REVIEW_ONLY",
            "authorization": "NOT_GRANTED",
        },
        "truth": "MEASURED",
    }
