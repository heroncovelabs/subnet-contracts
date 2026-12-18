# subnet-contracts

Versioned Bittensor subnet capability manifests, content-addressed artifact envelopes, and the shared deterministic **GovernanceDiff** public-evidence engine (Bittensor Finney governance snapshots, 5-D Public Record Accessibility Index, escaped static HTML reports, and Atom/RSS feeds).

Pure Python standard library (`>=3.10`), zero runtime dependencies, zero network calls required to diff and verify finalized records.

Maintained by **The Ormas team** (MIT license). You do not need to stake, hold tokens, or purchase credits to use these tools.

## Modules

- `subnet_contracts.envelope` — Content-addressed `ArtifactEnvelope` builder & verifier
- `subnet_contracts.manifest` — Versioned capability manifest validator, canonical SHA-256 digest, and structural diff
- `subnet_contracts.governance_diff` — Source-independent semantic diff engine (`SourceSnapshot`, `SemanticChange`, `diff_snapshots`)
- `subnet_contracts.finney_governance` — Bittensor Finney subnet hyperparameter & emission-weight snapshot adapter (`normalize_finney_snapshot`, `diff_finney_snapshots`)
- `subnet_contracts.accessibility_index` — 5-D Public Record Accessibility Index scorer (`compute_accessibility_profile`)
- `subnet_contracts.report_html` — Escaped static HTML & Atom/RSS feed generator (`render_governance_html`, `render_governance_atom`)
- `subnet_contracts.cli` — CLI entrypoint (`validate-envelope`, `diff-governance`, `render-report`)

## Quick Start

```bash
pytest -q
python -m subnet_contracts.cli --help
```
