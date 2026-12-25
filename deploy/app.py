"""SZL Vertical Services — six governed engines behind one operational fabric.

The service combines deterministic vertical calculations, canonical formula
bindings, Living Anatomy contracts, session-scoped Second-Brain memory, bounded
official-source connectors, source-bound builds, model and kernel routing,
hash-addressed receipts, and six domain-native command experiences.

Killinchu is the single public cyber-physical resilience and maritime product.
The legacy ``/vessels`` route remains only as a compatibility surface. Sentra is
an independently testable capability plane behind Killinchu ``/defend``; Aegis
is a portfolio label, IMMUNE remains migration-gated, and neither is another
public Space. PURIQ resolves to Finance without duplicate execution authority.
"""
from __future__ import annotations

import html
import json
import secrets
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from szl_verticals.core import (
    ENGINES,
    OptionalSessionScope,
    RUNTIME_SOURCE_IDENTITY_FIELDS,
    SOURCE_REPOSITORY,
    VERSION,
    build_info as _build_info,
)
from szl_verticals.counsel import counsel
from szl_verticals.finance import finance
from szl_verticals.frontier_contracts import frontier_contracts
from szl_verticals.frontier import frontier
from szl_verticals.http_bounds import BodyBoundError, error_payload, maybe_parse_json, read_bounded_body
from szl_verticals.intelligence import intelligence
from szl_verticals.killinchu import killinchu
from szl_verticals.killinchu_runtime_contract import (
    architecture as _szl_killinchu_architecture,
    compatibility_headers as _szl_killinchu_headers,
    lobe as _szl_killinchu_lobe,
)
from szl_verticals.lyte import lyte
from szl_verticals.operational import STORE, operational, vertical_readiness
from szl_verticals.presentation import NATIVE_ICON_HTML, NATIVE_INTERFACE_CSS, NATIVE_TOKENS_CSS
from szl_verticals.sentra import SENTRA_KEY_SOURCE, sentra
from szl_verticals.showcase import showcase
from szl_verticals.holo3d import HOLO3D_CSS, HOLO3D_JS, HOLO3D_PANEL_HTML
from szl_verticals.holo_engine import ENGINE_ROUTE, ENGINE_SHA256, load_pinned_engine
from szl_verticals.terra import terra
from szl_verticals.vessels import vessels

RUNTIME_INSTANCE_ID = secrets.token_hex(32)

app = FastAPI(
    title="SZL Vertical Services",
    version=VERSION,
    description=(
        "Six governed Python engines with Living Anatomy, formula bindings, "
        "Second-Brain memory, bounded official-source connectors, source-bound "
        "model and kernel routing, Hatun review, and differentiated command rooms."
    ),
)


@app.middleware("http")
async def inbound_body_bounds(request: Request, call_next):
    """Cap inbound bytes and reject illegal JSON before route parsers run."""
    if request.method in {"POST", "PUT", "PATCH"}:
        try:
            body = await read_bounded_body(request)
            maybe_parse_json(request.headers, body)
        except BodyBoundError as exc:
            return JSONResponse(error_payload(exc), status_code=exc.status_code)
        request._body = body
    return await call_next(request)


@app.middleware("http")
async def response_hardening(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Resource-Policy"] = "same-site"
    if request.url.path not in {"/", ENGINE_ROUTE}:
        response.headers["Cache-Control"] = "no-store"
    return response


_HOLO_ENGINE = load_pinned_engine()


@app.get(ENGINE_ROUTE, include_in_schema=False)
def holo_engine() -> Response:
    """Serve the pinned shared 3D engine; withhold it if the bytes do not match the pin."""
    if _HOLO_ENGINE is None:
        raise HTTPException(status_code=404, detail="engine unavailable")
    return Response(
        content=_HOLO_ENGINE,
        media_type="text/javascript",
        headers={"Cache-Control": "public, max-age=31536000, immutable", "ETag": f'"sha256-{ENGINE_SHA256}"'},
    )


@app.middleware("http")
async def killinchu_product_identity(request: Request, call_next):
    """Label compatibility responses without changing domain payloads."""
    response = await call_next(request)
    for key, value in _szl_killinchu_headers(request.url.path).items():
        response.headers[key] = value
    return response


for router in (
    sentra,
    lyte,
    vessels,
    killinchu,
    finance,
    terra,
    counsel,
    operational,
    frontier_contracts,
    frontier,
    intelligence,
    showcase,
):
    app.include_router(router)


CATALOG = {
    "sentra": {
        "purpose": (
            "Killinchu Defend capability: evidence-linked attack paths, "
            "deny-by-default gates, bounded response review, and signed verdicts"
        ),
        "public_home": "SZLHOLDINGS/killinchu",
        "public_route": "https://szlholdings-killinchu.hf.space/defend",
        "product_state": "CAPABILITY_PLANE",
        "experience": "/experience/defend",
        "intelligence": "/intelligence/defend",
        "aliases": ["aegis", "defend"],
    },
    "lyte": {
        "purpose": (
            "business-observability metrics, delivery health, percentiles, "
            "drift, and economic-outcome context"
        ),
        "public_home": "SZLHOLDINGS/lyte",
        "experience": "/experience/lyte",
        "intelligence": "/intelligence/lyte",
        "aliases": ["business-observability"],
    },
    "killinchu": {
        "purpose": "defense policy and maritime track-risk command",
        "public_home": "SZLHOLDINGS/killinchu",
        "experience": "/experience/killinchu",
        "intelligence": "/intelligence/killinchu",
        "status": "CANONICAL",
        "vessels": "CONSOLIDATED",
        "aliases": ["vessels"],
    },
    "finance": {
        "purpose": (
            "PURIQ market-series analytics, SEC evidence, public rates, crypto "
            "spot references, and read-only prediction-market intelligence"
        ),
        "public_home": "SZLHOLDINGS/finance",
        "experience": "/experience/puriq",
        "intelligence": "/intelligence/puriq",
        "aliases": ["puriq", "markets"],
    },
    "terra": {
        "purpose": (
            "property calculations, parcel evidence, and public building-"
            "condition research"
        ),
        "public_home": "SZLHOLDINGS/terra",
        "experience": "/experience/terra",
        "intelligence": "/intelligence/terra",
        "aliases": ["real-estate"],
    },
    "counsel": {
        "purpose": "matters, obligations, public legal authority, and receipt chains",
        "public_home": "SZLHOLDINGS/counsel",
        "experience": "/experience/prism",
        "intelligence": "/intelligence/prism",
        "aliases": ["prism"],
    },
}


def _source_ready(build: dict) -> bool:
    return (
        build["build"]["state"] == "OBSERVED"
        and build["source_binding"]["bindings_agree"] is True
    )


def _health_truth_label(source_ready: bool) -> str:
    return "MEASURED" if source_ready else "UNAVAILABLE"


@app.get("/healthz")
def root_health() -> dict:
    build = _build_info()
    source_ready = _source_ready(build)
    return {
        "ok": source_ready,
        "status": "ok" if source_ready else "source-unavailable",
        "service": "szl-vertical-services",
        "version": VERSION,
        # Random per-process identity for restart evidence; not a durable ID.
        "runtime_instance_id": RUNTIME_INSTANCE_ID,
        "engines": list(ENGINES),
        "routes": {engine: f"/{engine}/healthz" for engine in ENGINES},
        "compatibility_routes": {
            "/vessels": {
                "status": "DEPRECATED_COMPATIBILITY",
                "canonical": "/killinchu",
            },
            "/api/verticals/aegis": {
                "status": "PORTFOLIO_ALIAS",
                "canonical": "/api/verticals/sentra",
                "public_route": "https://szlholdings-killinchu.hf.space/defend",
            },
            "/api/verticals/defend": {
                "status": "CAPABILITY_ALIAS",
                "canonical": "/api/verticals/sentra",
                "public_route": "https://szlholdings-killinchu.hf.space/defend",
            },
            "/api/verticals/puriq": {
                "status": "PRODUCT_ALIAS",
                "canonical": "/api/verticals/finance",
            },
        },
        "build": build["build"],
        "sentra_signing_key_source": SENTRA_KEY_SOURCE,
        "state": {
            "business_working_sets": "SESSION_ISOLATED_PROCESS_MEMORY",
            "connector_observations": STORE.status(),
        },
        "session_header": "X-SZL-Session",
        "official_source_connectors_wired": True,
        "vertical_intelligence_wired": True,
        "model_provider_invocation_fail_closed": True,
        "caller_supplied_model_endpoints_allowed": False,
        "hatun_can_authorize": False,
        "effectors_enabled": False,
        "truth_label": _health_truth_label(source_ready),
        "source": SOURCE_REPOSITORY,
        **{field: build[field] for field in RUNTIME_SOURCE_IDENTITY_FIELDS},
    }


@app.get("/readyz")
def readiness(session: OptionalSessionScope) -> JSONResponse:
    # The anonymous infrastructure probe is a configuration gate, not a tenant
    # observation query. The scoped post-deployment probe separately requires
    # observations in every vertical before it can report production success.
    configuration_only = session is None
    verticals = {
        engine: vertical_readiness(
            engine,
            session_scope=session,
            configuration_only=configuration_only,
        )
        for engine in ENGINES
    }
    build = _build_info()
    ready = all(item["ready"] for item in verticals.values()) and _source_ready(build)
    payload = {
        "ready": ready,
        "service": "szl-vertical-services",
        "version": VERSION,
        "readiness_scope": "HASHED_CALLER_SESSION" if session else "CONFIGURATION_ONLY_NO_GLOBAL_COUNTS",
        "production_ready": False if configuration_only else ready,
        "session_observation_required": not configuration_only,
        "configuration_ready": all(
            item["configuration_ready"] for item in verticals.values()
        ),
        "verticals": {
            engine: {
                "ready": item["ready"],
                "status": item["status"],
                "configuration_ready": item["configuration_ready"],
                "production_ready": item["production_ready"],
                "readiness_mode": item["readiness_mode"],
                "requirements": item["requirements"],
                "live_data": item["live_data"],
                "durability_verification": item["durability_verification"],
            }
            for engine, item in verticals.items()
        },
        "build": build["build"],
        **{field: build[field] for field in RUNTIME_SOURCE_IDENTITY_FIELDS},
        "store": STORE.status(),
        "durability_verification": (
            "RESTART_RESTORE_VERIFIED_BY_SERVER"
            if all(item["requirements"]["durability_proof_recorded"] for item in verticals.values())
            else "PROOF_RECORDED_UNVERIFIED"
            if any(item["durability_proof_sha256"] for item in verticals.values())
            else "RESTART_RESTORE_NOT_RUN"
        ),
        "intelligence_plan_ready": True,
        "inference_requires_operator_model_binding": True,
        "truth_label": _health_truth_label(ready),
    }
    return JSONResponse(payload, status_code=200 if ready else 503)


@app.get("/api/build-info")
def build_info() -> dict:
    return _build_info()


@app.get("/api/source")
@app.get("/.well-known/szl-source.json")
def source_document() -> dict:
    return _build_info()


@app.get("/api/catalog")
def catalog() -> dict:
    return {
        "service": "szl-vertical-services",
        "version": VERSION,
        "engines": CATALOG,
        "product_authority": _szl_killinchu_architecture(),
        "vessels_independent_vertical": False,
        "vessels_canonical_home": "SZLHOLDINGS/killinchu",
        "aegis_canonical_runtime": "killinchu:defend",
        "sentra_independent_public_vertical": False,
        "sentra_public_route": "https://szlholdings-killinchu.hf.space/defend",
        "immune_canonical_runtime": "MIGRATION_REQUIRED",
        "puriq_canonical_runtime": "finance",
        "operational_fabric": {
            "catalog": "/api/verticals",
            "search": "/api/verticals/search",
            "frontier": "/api/verticals/{vertical}/frontier",
            "experience": "/experience/{vertical}",
            "intelligence_room": "/intelligence/{vertical}",
            "intelligence_profile": "/api/verticals/{vertical}/intelligence",
            "intelligence_plan": "/api/verticals/{vertical}/intelligence/plan",
            "intelligence_invoke": "/api/verticals/{vertical}/intelligence/invoke",
            "anatomy": "/api/verticals/{vertical}/anatomy",
            "formulas": "/api/verticals/{vertical}/formulas",
            "connectors": "/api/verticals/{vertical}/connectors",
            "second_brain": "/api/verticals/{vertical}/second-brain",
            "telemetry": "/api/verticals/{vertical}/telemetry",
            "telemetry_search": "/api/verticals/{vertical}/telemetry/search",
            "hatun_review": "/api/verticals/{vertical}/hatun/evaluate",
            "readiness": "/api/verticals/{vertical}/readyz",
            "fetch": "/api/verticals/{vertical}/connectors/{connector_id}/fetch",
            "identity_replay": "/killinchu/v1/identity/replay",
            "terra_coverage": "/terra/v1/coverage/evaluate",
            "provenance_contract": "/api/provenance/contract",
            "lyte_profiling": "/lyte/v1/profiling/evidence",
            "finance_adapter": "/finance/v1/adapter/authorize",
        },
        "state": {
            "business_working_sets": "SESSION_ISOLATED_PROCESS_MEMORY",
            "connector_observations": STORE.status(),
        },
        "session_header": "X-SZL-Session",
        "official_source_connectors_wired": True,
        "live_observations_require_explicit_fetch": True,
        "caller_supplied_urls_allowed": False,
        "caller_supplied_model_endpoints_allowed": False,
        "effectors_enabled": False,
        "truth_label": "MEASURED",
        "fashion_rule": "take the job, never proprietary code",
        "fashion": "/api/fashion",
    }


def _fashion_contract_path() -> Path:
    here = Path(__file__).resolve()
    candidates = (
        here.parent / "contracts" / "fashion-lineage.v1.json",
        here.parents[1] / "contracts" / "fashion-lineage.v1.json",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("fashion-lineage.v1.json missing from image and repo")


_FASHION_PATH = _fashion_contract_path()


@app.get("/api/fashion")
def fashion_lineage() -> dict:
    payload = json.loads(_FASHION_PATH.read_text(encoding="utf-8"))
    payload["served_from"] = "contracts/fashion-lineage.v1.json"
    return payload


def _landing_page() -> str:
    cards = []
    names = {
        "sentra": "Killinchu Defend",
        "lyte": "Lyte",
        "killinchu": "Killinchu",
        "finance": "PURIQ Finance",
        "terra": "Terra",
        "counsel": "Prism Counsel",
    }
    for engine in ENGINES:
        info = CATALOG[engine]
        badge = (
            " · VESSELS CONSOLIDATED HERE"
            if engine == "killinchu"
            else " · CAPABILITY PLANE INSIDE KILLINCHU"
            if engine == "sentra"
            else ""
        )
        aliases = " · ".join(info.get("aliases", []))
        cards.append(
            f"""<article class="card"><div class="eyebrow">{html.escape(engine.upper())}{badge}</div>
            <h2>{html.escape(names[engine])}</h2>
            <p>{html.escape(info['purpose'])}</p>
            <small>{html.escape(aliases)}</small>
            <nav class="actions" aria-label="{html.escape(names[engine])} resources"><a class="primary-action" href="{html.escape(info['experience'])}">Workspace</a>
            <a href="{html.escape(info['intelligence'])}">Evidence</a>
            <a href="/{engine}/healthz">Health</a>
            <a href="/api/verticals/{engine}/formulas">Math</a></nav></article>"""
        )
    build = _build_info()
    revision = build["build"]["revision"]
    revision_short = revision[:12] if revision != "UNAVAILABLE" else revision
    store = STORE.status()
    source_ready = _source_ready(build)
    contract_chip = "<strong>REACHABLE</strong>" if source_ready else "UNAVAILABLE"
    return f"""<!doctype html><html lang="en" data-native-view="index" data-szl-public-experience-v3="true"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>SZL Vertical Services</title><style>
{NATIVE_TOKENS_CSS}
:root{{color-scheme:dark;--bg:#05070a;--panel:#0d1219;--line:#263241;--ink:#f4f7fb;--muted:#98a6b8;--accent:#7dd3fc;--good:#6ee7b7}}
*{{box-sizing:border-box;min-inline-size:0}}body{{margin:0;background:radial-gradient(circle at 80% 0,#10273a 0,transparent 30%),var(--bg);color:var(--ink);font:15px/1.55 system-ui,sans-serif}}:where(h1,h2,p,small,span,footer,.brand,.eyebrow,a){{overflow-wrap:anywhere}}
a{{color:inherit;min-height:44px;display:inline-flex;align-items:center}}a:focus-visible{{outline:3px solid var(--accent);outline-offset:3px}}
.shell{{width:min(1180px,100%);margin:auto;padding:clamp(18px,4vw,56px);container-type:inline-size}}.top{{display:flex;justify-content:space-between;gap:8px 24px;flex-wrap:wrap;align-items:center}}.navigation{{display:flex;gap:8px 20px;flex-wrap:wrap}}.skip{{position:absolute;transform:translateY(-160%);padding:12px;background:var(--panel);z-index:2}}.skip:focus{{transform:none}}
.brand,.eyebrow,.mono{{font:700 11px/1.4 ui-monospace,monospace;letter-spacing:.12em;text-transform:uppercase}}.brand,.eyebrow{{color:var(--accent)}}
h1{{font-size:clamp(40px,8cqi,88px);line-height:1;letter-spacing:-.055em;margin:40px 0 24px;max-width:13ch;text-wrap:balance}}.lede{{font-size:clamp(17px,2cqi,22px);max-width:65ch;color:var(--muted)}}
.proof{{display:flex;gap:8px;flex-wrap:wrap;margin:28px 0 42px}}.pill{{border:1px solid var(--line);border-radius:999px;padding:8px 12px;color:var(--muted)}}.pill strong{{color:var(--good)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:14px;scroll-margin-top:20px}}.card{{background:linear-gradient(145deg,rgba(255,255,255,.035),transparent),var(--panel);border:1px solid var(--line);border-radius:16px;padding:20px;min-height:280px;display:flex;flex-direction:column}}
.card h2{{font-size:26px;margin:14px 0 8px}}.card p,.card small{{color:var(--muted);margin:0 0 14px}}.actions{{display:flex;gap:14px;flex-wrap:wrap;margin-top:auto}}.actions a{{text-decoration:none;border-bottom:1px solid var(--accent)}}
.boundary{{margin-top:18px;padding:18px;border:1px solid var(--line);border-radius:14px;color:var(--muted)}}footer{{margin-top:36px;color:var(--muted)}}
@media(pointer:coarse){{a{{min-height:48px}}}}@media(prefers-reduced-motion:reduce){{*,*::before,*::after{{scroll-behavior:auto!important;animation:none!important;transition:none!important}}}}
{NATIVE_INTERFACE_CSS}
{HOLO3D_CSS}
</style></head><body><a class="skip" href="#engines">Skip to engines</a><main class="shell"><header class="top"><div class="brand">{NATIVE_ICON_HTML}<span>SZL / VERTICAL SERVICES V{VERSION}</span></div><nav class="navigation" aria-label="Explore vertical services"><a href="#engines">Engines</a><a href="#evidence">Evidence</a><a href="/docs">API</a><a href="https://github.com/szl-holdings/vertical-services">Source</a></nav></header>
<h1>Six engines. One second brain.</h1><p class="lede">Explore domain calculations, public-source evidence and governed research. Open a workspace, inspect its contract, and check the source and readiness behind each result.</p>
<section class="proof" id="evidence" aria-label="Runtime evidence"><span class="pill">{contract_chip} Python runtime contract</span><span class="pill">source {html.escape(revision_short)}</span><span class="pill">store {html.escape(store['durability'])}</span><span class="pill">3 model routes</span><span class="pill">6 kernel contracts</span><span class="pill">effectors disabled</span></section>
<section class="grid" id="engines" aria-label="Six vertical engines">{''.join(cards)}</section><section class="boundary"><strong>Operational boundary:</strong> official-source connectors are fixed and bounded. Connector observations are hash-addressed and stored under a hashed session scope. Model invocation remains unavailable until an operator binds a fixed allowlisted endpoint, credential, protocol, and exact declared revision. Hatun can recommend review or abstention only. NOAA AIS is historical official planning data—not represented as a live vessel feed. Trading, legal advice, cyber effectors, person-level prospecting, and unattended consequential actions remain disabled.</section>
{HOLO3D_PANEL_HTML}
<footer class="mono">{SOURCE_REPOSITORY} · VERSION {VERSION} · <a href="/api/build-info">BUILD INFO</a> · <a href="/readyz">READINESS</a> · <a href="/api/intelligence">INTELLIGENCE CATALOG</a></footer></main>
<script>{HOLO3D_JS}</script></body></html>"""


@app.get("/killinchu/architecture", tags=["Killinchu"])
def killinchu_architecture() -> dict:
    """Read the canonical source contract; reachability is not model truth."""
    return _szl_killinchu_architecture()


@app.get("/killinchu/aegis/healthz", tags=["Killinchu"])
def killinchu_aegis_lobe() -> dict:
    return _szl_killinchu_lobe("aegis")


@app.get("/killinchu/vessels/healthz", tags=["Killinchu"])
def killinchu_vessels_lobe() -> dict:
    return _szl_killinchu_lobe("vessels")


@app.get("/", response_class=HTMLResponse)
def root() -> HTMLResponse:
    return HTMLResponse(_landing_page())
