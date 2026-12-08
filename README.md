# thelook-claude-analytics

**Ask business questions in plain English and get governed, cost-checked answers, from
BigQuery or Databricks. KPIs are defined once in the semantic layer, so Claude, a dashboard
and Genie give the same number. The data stack and the AI analyst were built with Claude Code.**

[![ci](https://github.com/Surendra-thota1640/thelook-claude-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/Surendra-thota1640/thelook-claude-analytics/actions/workflows/ci.yml)
[![nightly](https://github.com/Surendra-thota1640/thelook-claude-analytics/actions/workflows/nightly.yml/badge.svg)](https://github.com/Surendra-thota1640/thelook-claude-analytics/actions/workflows/nightly.yml)

**v2.0** adds Databricks next to BigQuery: the same dbt project, the same certified metrics,
and an AI analyst that works on either warehouse
([ADR 0004](docs/adr/0004-warehouse-agnostic.md), [roadmap](docs/roadmap-v2.md)). v1.0
(BigQuery only) is tagged [`v1.0.0`](https://github.com/Surendra-thota1640/thelook-claude-analytics/tree/v1.0.0).

## Architecture

```mermaid
flowchart LR
    subgraph sources[Sources]
        pub[("bigquery-public-data<br/>thelook_ecommerce")]
        fx["Frankfurter API<br/>ECB FX rates"]
    end

    subgraph dbt["One dbt project · DBT_TARGET picks the warehouse"]
        stg["staging → silver → gold<br/>portable SQL, enforced contracts"]
        sem["_semantic.yml<br/>7 certified metrics (MetricFlow)"]
    end

    subgraph bq["BigQuery (dev)"]
        bqgold[("thelook_dev_*")]
    end

    subgraph dbx["Databricks Free (dbx)"]
        snap[("thelook_bronze<br/>pinned snapshot")]
        dbxgold[("workspace.thelook_dev_*")]
        mv["Metric Views<br/>generated from _semantic.yml"]
        dash["AI/BI dashboard"]
        genie["Genie space"]
    end

    subgraph claude["Claude Code AI analyst"]
        skill["thelook-analytics skill<br/>mf query · cost guard · read-only SQL"]
        evals["golden-question evals<br/>Claude and Genie, per warehouse"]
    end

    pub --> stg
    fx -->|fx_loader| stg
    pub -->|"dbx-mirror (snapshot)"| snap --> stg
    stg --> bqgold & dbxgold
    sem --> skill
    sem -->|make metric-views| mv --> dash & genie
    bqgold & dbxgold --> skill --> evals
    genie --> evals
    bqgold --> looker["Looker Studio"]
    sem -.->|"make parity: 29/29, max diff 0"| mv

    gha["GitHub Actions<br/>ci · nightly · docs"] -.->|"Workload Identity Federation<br/>(no keys)"| bq
```

- **Layers:** dbt builds staging → silver → gold (ADR [0001](docs/adr/0001-layer-naming.md)).
- **Metrics:** defined once in MetricFlow and never in prompts
  (ADR [0002](docs/adr/0002-semantic-layer.md)).
- **CI:** authenticates without service-account keys (ADR [0003](docs/adr/0003-keyless-ci.md)).
- **v2.0:** the same models and metrics run on Databricks via portable SQL macros, and the
  Databricks Metric Views are generated from the semantic layer, never written by hand
  (ADR [0004](docs/adr/0004-warehouse-agnostic.md)).

## Results

Same 20 golden questions, same expected answers on both warehouses:

| Who answers | Warehouse | Accuracy | Per question | Report |
|---|---|---|---|---|
| Claude (skill + `mf`) | BigQuery | **20/20** | 24 s, $0.21, 3.8 MB scanned | [eval-results](docs/eval-results.md) |
| Claude (skill + `mf`) | Databricks | **20/20** | 26 s, $0.20 | [eval-results-dbx](docs/eval-results-dbx.md) |
| Genie (metric views) | Databricks | **19/20** | 21 s | [eval-results-dbx-genie](docs/eval-results-dbx-genie.md) |

Genie only sees the certified metric views. It correctly declines a row-level lookup, but
answers "signups" with the new-customer count instead of saying signups aren't certified.

| Check | Value |
|---|---|
| Metric parity: MetricFlow on BigQuery vs Databricks vs Metric Views, pinned snapshot | **29/29**, max difference **0** ([report](docs/parity-results.md)) |
| Tests | **235**: 163 pytest + 72 dbt data tests |
| CI on a PR (lint, tests, metric-view drift check, full BigQuery build, cleanup) | **100 s** |
| Cost cap | 1 GB per query, checked before running on both warehouses |

Numbers are from 2026-12-07/08. v1.0 numbers and their sources are in
[claude-log](docs/claude-log.md#numbers).

## How the same answer is guaranteed

1. **One definition.** Each KPI lives only in `dbt/models/semantic/_semantic.yml`, marked
   `certified` with an owner.
2. **One project, two warehouses.** Portable SQL macros (`dbt/macros/portable.sql`) make
   the same models build on BigQuery and Databricks. Databricks reads a pinned snapshot of
   the same source.
3. **Generated, not copied.** `make metric-views` turns the semantic layer into Unity
   Catalog Metric Views. CI fails if they drift from `_semantic.yml`.
4. **Proved, not assumed.** `make parity` compares every certified metric across BigQuery,
   Databricks and the Metric Views (29/29, max difference 0). `make evals` asks Claude and
   Genie the same 20 questions on each warehouse.

## What Claude Code did vs what I decided

| Claude Code did | I decided |
|---|---|
| Wrote nearly all the SQL, Python, YAML, GitHub workflows and docs | The spec for each step, and what to build in what order |
| Planned risky changes and **stopped for approval** before creating cloud resources (service account, WIF, IAM), replacing Databricks tables or creating the Genie space | Approved each such action; e.g. **kept project-level `dataEditor`** after Claude flagged it as broader than needed |
| Found that the spec didn't match the repo: ADR 0002 was taken, there's no `thelook_dev` dataset, a PR build makes 4 datasets not 1, sqlfluff needs auth | Asked for MCP read-only access, the golden-question evals, keyless CI and per-PR datasets |
| Added a third read-only layer (a SELECT-only hook) after a DELETE test bypassed the toolbox's check | Asked to see the WIF script before it ran |
| v2: found that live data drift broke cross-warehouse parity, and proposed pinning both warehouses to one snapshot | **Evolved this repo into v2.0 instead of starting a new one**, to keep one set of metric definitions and the v1 proof |
| v2: found that the eval could read its own answer key (in v1.0 too) and closed it | Asked for Genie to be scored on the same questions, and kept its miss in the report |
| Made mistakes and corrected them: a CI action version that doesn't exist (v1); blamed eval "hangs" on the network before finding the Mac was going to sleep (v2) | Set the GitHub secrets, Pages and Databricks workspace; opened and merged every PR |

The full account is in [docs/claude-log.md](docs/claude-log.md). What I'd keep or change
is in [docs/lessons-learned.md](docs/lessons-learned.md).

## Quick start

You need `uv`, the `gcloud` CLI, Claude Code and access to the GCP project. For
Databricks, also the Databricks CLI and a workspace (setup in [docs/databricks.md](docs/databricks.md)).

```bash
git clone https://github.com/Surendra-thota1640/thelook-claude-analytics && cd thelook-claude-analytics
make setup toolbox                         # Python env, pre-commit hooks, MCP Toolbox binary
gcloud auth application-default login      # BigQuery access for dbt, MetricFlow and MCP
make build                                 # dbt build on BigQuery → thelook_dev_{staging,silver,gold,semantic}
claude "/thelook-analytics Which country had the highest revenue last quarter?"
```

The same question on Databricks:

```bash
set -a && source .env && set +a           # Databricks host, warehouse, profile (docs/databricks.md)
make mirror && make build DBT_TARGET=dbx  # snapshot to Databricks, then the same dbt project
make metric-views genie dashboard         # certified Metric Views, Genie space, AI/BI dashboard
DBT_TARGET=dbx claude "/thelook-analytics Which country had the highest revenue last quarter?"
```

Then: `make test`, `make parity`, `make evals` (`DBT_TARGET=dbx`, `ANALYST=genie`,
`LIMIT=5`), `make docs`. In a brand-new GCP project, load FX rates first (see the `ingest`
note in the `Makefile`).

## Links

- **dbt docs:** https://surendra-thota1640.github.io/thelook-claude-analytics/
- **Looker Studio report:** https://lookerstudio.google.com/reporting/8eef6ec1-0f7c-4302-8db8-1312a0455f12/page/xSwEG
- **Docs:**
  - [databricks](docs/databricks.md): Databricks setup, parity, Metric Views, dashboard, Genie, AI analyst
  - [roadmap-v2](docs/roadmap-v2.md): v2.0 milestones and what each delivered
  - [claude-setup](docs/claude-setup.md): agents, hooks, skill, MCP, evals
  - [ci](docs/ci.md): workflows and WIF
  - Results: [eval-results](docs/eval-results.md) · [eval-results-dbx](docs/eval-results-dbx.md) ·
    [eval-results-dbx-genie](docs/eval-results-dbx-genie.md) · [parity-results](docs/parity-results.md)
  - [claude-log](docs/claude-log.md) · [lessons-learned](docs/lessons-learned.md) · [ADRs](docs/adr/) ·
    [CHANGELOG](CHANGELOG.md)
