---
title: SZL Vertical Services
emoji: ⚙️
colorFrom: gray
colorTo: blue
sdk: docker
app_port: 7860
pinned: true
license: apache-2.0
short_description: Source-bound FastAPI fabric for six SZL verticals.
---

<!-- szl:header v1 -->
[![org: szl-holdings](https://img.shields.io/badge/org-szl--holdings-black)](https://github.com/szl-holdings)
[![doctrine](https://img.shields.io/badge/doctrine-control%20before%20action%20%C2%B7%20evidence%20after-blue)](https://a-11-oy.com)

**Control before action. Evidence after.**

Part of the [szl-holdings](https://github.com/szl-holdings) estate ·
Product: [a-11-oy.com](https://a-11-oy.com) ·
Proof: [a11oy.net](https://a11oy.net)
<!-- /szl:header -->

<!-- Native identity: szl-brand@4309f6fce89179331b0b3ed8c99494e76c5be256; Orbit v2 icon sha256 6e2b7d72a3af3d9602b79de41df0194ede6496a9661f057108ec224c0efc92e6. -->
<p><a href="https://github.com/szl-holdings"><img src="https://raw.githubusercontent.com/szl-holdings/szl-brand/4309f6fce89179331b0b3ed8c99494e76c5be256/kit/logos/orbit-v2/suite/szl-icon-32.svg" alt="SZL Holdings — Orbit v2" width="32" height="32" /></a></p>

<p><small>Orbit v2 artwork © SZL Holdings · <a href="https://github.com/szl-holdings/szl-brand/blob/4309f6fce89179331b0b3ed8c99494e76c5be256/kit/LICENSE">CC BY 4.0</a>. The SZL name and mark remain trademarks; source-code and data licenses remain as declared.</small></p>

# SZL Vertical Services

Inspect the shared operational services and source-bound evidence used by the domain applications.

**Artifact:** Shared domain service application · **Stage:** Per-route evidence and admission

[Explore in Command Lab](https://huggingface.co/spaces/SZLHOLDINGS/szl-command-lab) · [Build](https://github.com/szl-holdings/vertical-services) · [Evidence](https://github.com/szl-holdings/vertical-services/blob/88f465c10034f1e5c3bbd806fb36297bdf1e2861/README.md)

## Scope and data boundary

The repository is a source-bound FastAPI operational fabric for six canonical SZL verticals. Its clinical status is UNKNOWN: the excerpt does not establish that it is non-clinical, and it states no boundary for patient data, PHI, or synthetic-only use.

## Before you use it

- The default persistence mode is EPHEMERAL\_FILE; process readiness does not establish durable storage.
- Missing sources, unbound models and incompatible revisions remain unavailable.
- Advisory scores and unsigned replies do not certify a decision; inspect the exact route’s readiness and evidence.

## Run locally and verify

Python 3.12 or newer (CI uses 3.12.14; the Space image uses 3.14). Runtime and
test dependencies install from hash-locked files:

## What this is NOT

- It is not durable storage by default: persistence defaults to `EPHEMERAL_FILE`, and process readiness does not establish durable storage.
- It is not a guarantee of availability: missing sources, unbound models, and incompatible revisions remain unavailable.
- It is not decision certification: advisory scores and unsigned replies do not certify a decision; the exact route's readiness and evidence require inspection.
- It is not ready while a source revision is unbound or a signing key is absent: `/readyz` fails closed with HTTP 503, and `/healthz` reports `source-unavailable` while the revision is unbound.

```bash
python -m venv .venv && . .venv/bin/activate
python -m pip install --require-hashes -r requirements.txt -r requirements-test.txt
SENTRA_SIGNING_KEY=local-test-key SZL_STATE_PATH=/tmp/vs-test.sqlite3 python -m pytest tests -q
python -I -P frontier/app.py --self-test && python -m pytest -q frontier/tests
SENTRA_SIGNING_KEY=local-test-key SZL_SOURCE_REVISION="$(git rev-parse HEAD)" \
  SZL_STATE_PATH=/tmp/vs-local.sqlite3 python -m uvicorn app:app --app-dir deploy --port 7860
curl -s http://127.0.0.1:7860/readyz
```

`/readyz` fails closed with HTTP 503 until a source revision is bound and a
signing key is present, and `/healthz` reports `source-unavailable` while the
revision is unbound. Use a throwaway key locally; the production key exists only
as a Space secret. To change a pin, edit `requirements.in`, `requirements-test.in`
or `requirements/ci/*.in` and regenerate its lock with the `uv pip compile`
command recorded in that lock's header.

<details>
<summary>Technical details and original evidence</summary>

The retained source below is exact and may contain historical observations. Its dates, use restrictions, licenses and evidence boundaries continue to apply.

<!-- SZL-PRESERVED-TECHNICAL-BODY:START -->

# SZL Vertical Services

A source-bound FastAPI operational fabric for six canonical SZL verticals.

> **Canonical defense authority:** Killinchu is the sole public cyber-physical
> resilience product. The `sentra` and `vessels` engines remain independently
> testable compatibility lobes named **Defend/Aegis** and **Maritime/Vessels**;
> they do not retain standalone product authority. See
> [`docs/KILLINCHU_RUNTIME_CONVERGENCE.md`](https://github.com/szl-holdings/vertical-services/blob/main/docs/KILLINCHU_RUNTIME_CONVERGENCE.md).

| Route | Canonical vertical | Business engine | Required official source |
|---|---|---|---|
| `/sentra` | Sentra | Nine deny-by-default policy gates and HMAC-SHA256 verdict receipts | CISA Known Exploited Vulnerabilities |
| `/lyte` | Lyte | Metric ingestion, percentiles, summaries, and drift scoring | GitHub Actions execution telemetry |
| `/killinchu` | Killinchu | Defense policy plus maritime track and voyage-risk calculations | NOAA / U.S. Coast Guard 2025 AIS metadata |
| `/finance` | PURIQ Finance | Volatility, drawdown, momentum, signals, and filing evidence | SEC EDGAR submissions |
| `/terra` | Terra | Price-per-square-foot, cap-rate, comps, and parcel evidence | NYC PLUTO |
| `/counsel` | PRISM Counsel | Matters, obligations, docket ranking, public authority, and receipt chains | Federal Register |

## Vessels consolidation

Vessels is **not** an independent vertical. Its maritime engine remains available
at `/vessels` only as a compatibility route. The canonical product, source,
public Space, second brain, formula binding, and operational route are Killinchu:

- source: `szl-holdings/killinchu`
- public product: `SZLHOLDINGS/killinchu`
- canonical runtime: `/killinchu`
- maritime organ: `/killinchu/v1/maritime/*`
- defense policy organ: `/killinchu/v1/defense/evaluate`

## Common backend contract

Every vertical exposes the same governed surfaces:

- `/api/verticals/{vertical}/anatomy` — nine ordered Living Anatomy organs;
- `/api/verticals/{vertical}/formulas` — named math and implementation bindings;
- `/api/verticals/{vertical}/connectors` — fixed official-source connector catalog;
- `/api/verticals/{vertical}/second-brain` — session-scoped observation memory;
- `/api/verticals/{vertical}/readyz` — exact readiness requirements and evidence;
- `/api/verticals/{vertical}/connectors/{connector}/fetch` — bounded live observation.

The nine organs are **Sense → Normalize → Context → Formula → Policy → Decide →
Verify → Remember → Receipt**. Every observation carries a source URL, fetch
time, payload SHA-256, normalized signal, truth label, and deterministic receipt.

## Formula fabric

Vertical-specific operational math remains close to the code that executes it:
Sentra gate conjunctions, Lyte percentile and z-shift calculations, Killinchu
Haversine/dark-gap/implied-speed/risk formulas, PURIQ log-return/volatility/
drawdown/momentum formulas, Terra PPSF/cap-rate/comp dispersion, and Counsel
deadline/priority/exposure/hash-chain formulas.

The shared Lambda roll-up follows the weighted-geometric-mean shape published in
`szl-holdings/szl-formulas`. It is labeled **ADVISORY** everywhere. Lambda
uniqueness remains **Conjecture 1 (open)** and is never represented as proven
trust.

## Real-data connector boundary

Callers choose a connector identifier and bounded parameters; they can never
supply a URL. The runtime:

- resolves only fixed HTTPS destinations;
- rejects redirects and unknown parameters;
- enforces response byte and timeout budgets;
- keeps API keys in headers or redacted query parameters;
- never returns credential values;
- normalizes provider payloads into vertical signals;
- stores only bounded normalized summaries and receipt metadata;
- uses explicit `REPORTED`, `MODELED`, `MEASURED`, or `UNAVAILABLE` labels.

Required keyless sources are CISA KEV, GitHub Actions, NOAA InPort AIS metadata,
SEC EDGAR, NYC PLUTO, and the Federal Register. NVD enrichment is optional.
Congress.gov is optional and remains `AUTH_REQUIRED` until `CONGRESS_API_KEY` is
configured.

The Lyte GitHub Actions connector prefers the official REST API. An optional
`GITHUB_READ_TOKEN` raises its API quota when bound to a credential with only
Actions read access to the allowlisted repositories. If no token is bound and
GitHub rejects the REST request with HTTP 403 or 429, Lyte reads GitHub's public
Actions list for the same repository. That degraded path records the page URL
and the SHA-256 of the exact HTML response, labels its representation, and
fails closed if the page no longer carries attributable runs. Branch and status
filters never fall back to the unfiltered page. A configured but invalid token
also fails rather than silently switching sources.

NOAA AIS is official historical planning data. It is **not** described as a
real-time vessel feed. A licensed or authorized live AIS transport must be
connected separately before Killinchu may claim live vessel positions.

## State and durability

Business working sets remain isolated process memory behind a caller-held
`X-SZL-Session` token. Official-source observations are written to a bounded
SQLite ledger under the hashed session scope.

The default SQLite file is labeled `EPHEMERAL_FILE`. The runtime emits
`PERSISTENT_CONFIGURED` only when an operator explicitly sets both:

```text
SZL_STATE_PATH=/mounted/persistent/path/vertical-services.sqlite3
SZL_STATE_DURABILITY=persistent
```

That label is a configuration assertion, not an automatic claim that a hosting
plan supplies durable storage. Verified readiness additionally requires a
provider restart with a changed process-instance identity, recovery of a random
caller-scoped marker through the brief API, and a self-contained SQLite snapshot
retrieved through the private provider bucket. The snapshot and current database
must both retain the exact hashed scope and marker and pass `integrity_check`.

`tools/prove_space_durability.py` performs that sequence after exact-source
publication. It uploads a unique immutable post-restart snapshot and the mounted
snapshot copy, writes an HMAC-SHA256 restart receipt, and requires the server to
independently validate the receipt, source, mount, bucket, snapshot bytes and
current ledger. `SZL_DURABILITY_PROOF_SIGNING_KEY` is a write-only HMAC secret;
it is not an Ed25519 or cross-language receipt claim. The receipt's authenticated
SHA-256 digest is loaded from the durable receipt on demand, avoiding a second
environment-injection restart. Normal ledger writes after the proof do not
invalidate its immutable recovered snapshot. Readiness also executes and rolls
back a real SQLite write transaction to detect a later read-only mount.

The publication workflow deliberately omits `/readyz` from pre-proof smoke and
runs this proof before scoped official-source probes. Anonymous `/readyz` is
configuration-only and never claims production readiness; the scoped probe must
separately observe every required source before production admission.

## Live contract

- `/` — responsive user, developer, operator, and investor front door
- `/healthz` — liveness, canonical engine catalog, and state modes
- `/readyz` — fail-closed estate readiness
- `/api/build-info` — exact source/runtime identity with `build.state=OBSERVED`
- `/api/source` — compatibility route for the same source/runtime identity
- `/.well-known/szl-source.json` — well-known route for the same identity
- `/api/catalog` — canonical runtime and operational-fabric routes
- `/docs` — OpenAPI explorer

The three machine-readable identity documents and `/healthz` carry the same
top-level source repository, observed source revision, runtime source repository,
runtime source revision, disabled-effector boundary, and required-human-approval
boundary. The provider repository remains separately identified by `hf_repository`.
An unbound or disagreeing revision is reported as `UNAVAILABLE` rather than guessed.

## Verification and deployment

The finance intelligence page also offers a bounded `khipu-gguf-public`
observation workflow. It is a separate binding to the exact Khipu GGUF artifact,
not an activation of the original `khipu-1.5b`, `receipt-agent`, or `a11oy-mini`
aliases. Those aliases remain unavailable until their serving and qualification
requirements are satisfied.

The original Khipu model's declared 2/6 abstention gate and A11oy Mini's declared
`publication_eligible: false` are enforced by the planner. Supplying a valid
endpoint, exact revision and credential cannot override either release block.
Their immutable qualification sources are included in the model profile; lifting
a block requires a reviewed source change backed by new qualification evidence.

With explicit public-demo consent, the workflow fetches Coinbase and Treasury
observations into the session ledger, validates both typed summaries, and sends
only a locally compiled public spot-reference sentence to the pinned demo.
Caller objective, context, axes, and arbitrary ledger text are not sent. The
service's 32-token limit remains unchanged. A reply must finish with `stop`,
match that exact sentence, contain one choice, and pass model/request/output
and execution-record consistency checks. Incomplete text, changed values,
forecasts, and extra prose are withheld. The publication probe enforces the same
completed-observation requirement.

`observation_match_verified` covers only the locally compiled public value.
The source observation remains unverified, the provider reply is unsigned,
and the workflow does not establish general model quality, authorship, or an SLA.

`tests/test_deploy_app.py` and `tests/test_operational_fabric.py` cover the
business engines, Vessels consolidation, Living Anatomy, formula bindings,
session isolation, official-source normalization, caching, response hashing,
credential failure, and arbitrary-URL rejection.

`.github/workflows/hf-space.yml` then:

1. compiles and runs all deterministic tests;
2. validates each vertical in a six-way parallel matrix;
3. builds and smokes the Docker image;
4. preserves or creates the write-only Sentra/Killinchu signing key;
5. publishes the exact protected-main revision to
   `SZLHOLDINGS/vertical-services`;
6. restarts the Space and attests the source-bound runtime; and
7. exercises every required official source through the deployed service,
   uploading a secret-free live connector receipt.

The live probe retains a `FAIL` receipt when a request exhausts its three
attempts. It records the attempted route, HTTP status or transport error class,
and SHA-256 of at most the first 4096 response bytes. Earlier observations remain
in the receipt; unattempted routes are not counted as observed. Request headers,
request bodies, URL credentials and query strings, response text, and exception
messages are excluded from this failure evidence. Retry delays and the nonzero
failure exit remain unchanged. A failed connector probe does not undo a verified
publication or establish that the other connectors are operational.

Public runtime: `SZLHOLDINGS/vertical-services`.

<!-- SZL-PRESERVED-TECHNICAL-BODY:END -->

</details>

Estate on Hugging Face: models, datasets and Spaces are published under the [SZLHOLDINGS](https://huggingface.co/SZLHOLDINGS) org.
