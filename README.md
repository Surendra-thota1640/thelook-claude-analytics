# thelook-claude-analytics

**Ask business questions in plain English and get governed, dry-run-checked answers from
BigQuery. The data stack and the AI analyst were built with Claude Code.**

[![ci](https://github.com/Surendra-thota1640/thelook-claude-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/Surendra-thota1640/thelook-claude-analytics/actions/workflows/ci.yml)
[![nightly](https://github.com/Surendra-thota1640/thelook-claude-analytics/actions/workflows/nightly.yml/badge.svg)](https://github.com/Surendra-thota1640/thelook-claude-analytics/actions/workflows/nightly.yml)

## Architecture

```mermaid
flowchart LR
    subgraph sources[Sources]
        pub[("bigquery-public-data<br/>thelook_ecommerce")]
        fx["Frankfurter API<br/>ECB FX rates"]
    end

    subgraph bq["BigQuery · intricate-ward-516615-q8 · US"]
        bronze[("thelook_bronze<br/>fx_rates_raw")]
        stg["staging<br/>stg_* views"]
        silver["silver<br/>int_* tables"]
        gold["gold<br/>fct_* / dim_*<br/>enforced contracts"]
        sem["semantic<br/>MetricFlow metrics"]
    end

    subgraph copilot["Claude Code analytics copilot"]
        skill["thelook-analytics skill<br/>+ CLAUDE.md rules"]
        mcp["MCP Toolbox<br/>read-only, allowed datasets"]
        evals["golden-question evals<br/>claude -p"]
    end

    fx -->|fx_loader| bronze
    pub --> stg
    bronze --> stg
    stg --> silver --> gold --> sem
    sem -->|mf query| skill
    gold -->|SELECT lookups| mcp --> skill
    skill --> evals
    gold --> looker["Looker Studio report"]
    gold --> docs["dbt docs<br/>GitHub Pages"]

    gha["GitHub Actions<br/>ci · nightly · docs"] -.->|"Workload Identity Federation<br/>(no keys)"| bq
```

dbt builds staging → silver → gold (ADR [0001](docs/adr/0001-layer-naming.md)). Metrics
are defined once in MetricFlow and never in prompts (ADR
[0002](docs/adr/0002-semantic-layer.md)). CI authenticates without service-account keys
(ADR [0003](docs/adr/0003-keyless-ci.md)).

## Results

| Metric | Value |
|---|---|
| Eval accuracy (20 golden questions, 1% tolerance) | **20/20 (100%)** ([report](docs/eval-results.md)) |
| BigQuery per question | **3.9 MB** average (8.5 MB max; 1 GB hard cap) |
| Claude per question | 21 s and $0.21 average |
| Tests | **166**: 94 pytest + 72 dbt data tests |
| CI duration (PR: lint, tests, full dbt build, cleanup) | **96 s** |

Numbers are from 2026-12-03/04; see [claude-log](docs/claude-log.md#numbers) for sources.

## What Claude Code did vs what I decided

| Claude Code did | I decided |
|---|---|
| Wrote nearly all the SQL, Python, YAML, GitHub workflows and docs | The spec for each step, and what to build in what order |
| Planned risky changes and **stopped for approval** before creating cloud resources (service account, WIF, IAM) | Approved each such action; e.g. **kept project-level `dataEditor`** after Claude flagged it as broader than needed |
| Found that the spec didn't match the repo: ADR 0002 was taken, there's no `thelook_dev` dataset, a PR build makes 4 datasets not 1, sqlfluff needs auth | Asked for MCP read-only access, the golden-question evals, keyless CI and per-PR datasets |
| Added a third read-only layer (a SELECT-only hook) after a DELETE test bypassed the toolbox's check | Asked to see the WIF script before it ran |
| Cross-checked eval expected values against MetricFlow (12/12 matched) | Added `--limit` to the evals mid-stream |
| Made one mistake that broke CI (`setup-uv@v10` doesn't exist), then checked every action ref and input | Set the GitHub secrets and Pages, opened and merged every PR |

The full account, including what the record can't show for steps 1 to 6, is in
[docs/claude-log.md](docs/claude-log.md). What I'd keep or change is in
[docs/lessons-learned.md](docs/lessons-learned.md).

## Quick start

You need `uv`, the `gcloud` CLI, Claude Code and access to the GCP project.

```bash
git clone https://github.com/Surendra-thota1640/thelook-claude-analytics && cd thelook-claude-analytics
make setup toolbox                         # Python env, pre-commit hooks, MCP Toolbox binary
gcloud auth application-default login      # BigQuery access for dbt, MetricFlow and MCP
make build                                 # dbt build → thelook_dev_{staging,silver,gold,semantic}
claude "/thelook-analytics Which country had the highest revenue last quarter?"
```

Then: `make test`, `make evals` (or `make evals LIMIT=5`), `make docs`. In a brand-new
project, load FX rates first (see the `ingest` note in the `Makefile`).

## Links

- **dbt docs:** https://surendra-thota1640.github.io/thelook-claude-analytics/
- **Looker Studio report:** https://lookerstudio.google.com/reporting/8eef6ec1-0f7c-4302-8db8-1312a0455f12/page/xSwEG
- **Docs:**
  - [claude-setup](docs/claude-setup.md): agents, hooks, skill, MCP, evals
  - [ci](docs/ci.md): workflows and WIF
  - [eval-results](docs/eval-results.md)
  - [claude-log](docs/claude-log.md)
  - [lessons-learned](docs/lessons-learned.md)
  - [ADRs](docs/adr/)
