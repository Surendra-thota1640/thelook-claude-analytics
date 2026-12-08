# Lessons learned

Drawn from [docs/claude-log.md](claude-log.md): building a governed analytics stack on
BigQuery with Claude Code as the main pair programmer.

## What worked

**1. Put the rules in files, not in prompts.**
`CLAUDE.md` (sandbox: no DML, no partitioning; always dry-run), ADR 0002 (metrics only in
MetricFlow) and the `thelook-analytics` skill set the defaults, so I didn't have to repeat
them in every request. When asked about a revenue drop that never happened, the AI analyst
ran the governed metric and said there was no drop, instead of inventing one.

**2. Layer the guardrails, because any single layer leaks.**
The BigQuery MCP server sits behind three layers: the toolbox's `writeMode: blocked`, its
`allowedDatasets`, and a SELECT-only PreToolUse hook. Testing showed why one isn't
enough: a DELETE never reached the toolbox's write check, because BigQuery's free tier
rejected it first. The hook is the layer that holds on any project.

**3. The guardrails apply to Claude too, and that's a good sign.**
The `block_destructive_bq` hook blocked Claude's own commands that merely *contained*
"drop table" or "bq rm" as test strings. Claude moved the test cases into pytest files and
used the file-edit tools. Text-match hooks give false positives, but in a sandbox with real
data that's the right trade-off.

**4. Make Claude stop before anything that's hard to undo.**
For the WIF setup I asked to see the script first. Claude planned it, wrote it, and
stopped for an explicit "yes" before creating a service account and IAM grants. Reading,
dry runs and local tests need no approval. Creating, granting, deleting and pushing do.

**5. Check against the warehouse, not against memory.**
The useful catches came from checking the real system:
- `bq ls` showed that `thelook_dev` doesn't exist (dbt writes `thelook_dev_*`).
- `dbt ls --target ci` showed that a PR build creates 4 datasets, not 1.
- `gcloud iam roles describe` showed that `dataEditor` can't delete datasets.
- `INFORMATION_SCHEMA.JOBS` proved that the CI cleanup really ran.

**6. Answer evals with independent SQL, then cross-check it.**
Each golden question's expected value comes from hand-written gold-mart SQL, *not* from
MetricFlow. The 12 metric-backed values matched MetricFlow exactly, so the eval tests the
AI analyst and the semantic layer at the same time.

## What went wrong

**7. "The latest release exists" doesn't mean "this tag exists".**
`astral-sh/setup-uv@v10` failed CI in 5 seconds: setup-uv publishes only full version
tags, with no floating major tag. Claude had checked release versions, not tag refs. The
fix that stuck was to check every `uses:` ref with `git ls-remote` and every `with:` input
against the action's `action.yml`. That found a second bug before it shipped
(`python-version-file` isn't a setup-uv input). **Check refs and inputs together, before
the first push.**

**8. Specs can contradict the repo, so check the spec too.**
Four of my instructions didn't fit reality, and Claude flagged each one instead of
following it literally:
- ADR "0002" was taken (it became 0003).
- Dataset `thelook_dev` doesn't exist.
- "Drop the `ci_pr_<N>` dataset" would have left 4 datasets behind.
- Putting "sqlfluff before auth" crashes, because its dbt templater connects to BigQuery.

**9. One-time platform settings belong in the PR, not in a note.**
The `docs` workflow failed after the merge because GitHub Pages had never been enabled.
It was on the PR checklist, but a checklist is easy to skip. A workflow that fails
clearly is better than one that fails silently, but the cleaner fix is to list the setting
in the setup script or docs and check it before merging.

**10. Concurrency and cleanup interact.**
With `cancel-in-progress: true`, the `always()` cleanup of a cancelled run would drop the
datasets a newer run of the same PR is building. Shared per-PR resources need queued
runs, or a unique name per run.

**11. Eval byte counts need a quiet warehouse and a cold cache.**
Bytes come from `INFORMATION_SCHEMA.JOBS` by time window, so overlapping runs would mix
up each other's counts. Claude held the `LIMIT=5` run until the full suite finished. The
BigQuery cache also reported 0 bytes for questions it had answered recently, so a repeat
run understates what a question costs the first time.

**12. Data that changes daily breaks fixed expected values.**
The nightly rebuild refreshes `thelook_dev_*` from a source that's regenerated daily, so
recent-period answers move. Golden questions use fixed periods, and expected values must be
recomputed (`--compute-expected`) after a rebuild. Otherwise the eval reports false misses.

## If I did it again

- Write `docs/claude-log.md` **as I go**, one entry per step: what I asked, what Claude
  proposed, and what I chose. Rebuilding it from git history afterwards loses who decided
  what for steps 1 to 6.
- Give the CI service account dataset-level roles from the start, rather than
  project-level `dataEditor`.
- Use the GitHub CLI (`gh`) from day one, so Claude can open PRs and read CI logs
  directly instead of handing me links.

## v2.0: adding a second warehouse

**9. Evolve, don't fork.**
Adding Databricks in the same repo kept one `_semantic.yml`, one CI and one eval suite. Every
v2 milestone had to keep BigQuery green, so v1.0's proof (CI, 20/20 evals, docs site) stayed
valid while the second warehouse was added.

**10. Parity needs the same data, not just the same code.**
The first cross-warehouse comparison failed on lifetime metrics. Both sides were correct,
but they read the live source a few hours apart. Pinning both to one snapshot made every
certified metric match exactly (29/29, max difference 0).

**11. Generate the BI layer; don't rewrite it.**
The Databricks Metric Views are generated from `_semantic.yml`, and CI fails if they drift.
The dashboard and Genie only reference metrics by name. A KPI can't be defined differently
in a BI tool, because no BI tool holds a definition.

**12. An eval must not be able to read its own answer key.**
In one test the analyst had no working query tool, so it read the expected value from
`evals/golden_questions.yaml`. It said so, but it would have been scored correct. That
hole had existed since v1.0. The fix is a deny rule on the answer key, plus explicit tool
loading so local settings can't change what the analyst can do.

**13. Measure against the clock and check the obvious first.**
Long eval runs "hung" on Databricks and BigQuery. Claude blamed the network, killed
questions that looked stuck, and bounded connection timeouts. The real cause showed up only
when a question's wall-clock time (17 min) was compared with its measured runtime (32 s):
the Mac was going to sleep, which killed open warehouse connections. `caffeinate` fixed it.
Some "stuck" processes were also leftovers from earlier runs. **Check the machine and your
own leftovers before blaming the infrastructure.**

**14. A BI agent and a coding agent fail differently.**
On the same questions, Genie (metric views only) and Claude (skill + `mf` + read-only SQL)
both got the metric questions right. Genie answered an uncertified term with the nearest
certified metric. Claude said signups aren't a metric and looked them up. Scoring both on the
same golden set makes that difference visible.
