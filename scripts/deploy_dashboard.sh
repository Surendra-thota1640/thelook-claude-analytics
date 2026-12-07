#!/usr/bin/env bash
# Deploy the certified-KPI AI/BI dashboard (dashboards/thelook_certified_kpis.lvdash.json).
#
# The dashboard reads the generated Metric Views (make metric-views) and references
# metrics only by name, via MEASURE(); it holds no metric logic of its own (ADR 0004).
#
# First run creates the dashboard under /Workspace/Users/<you>/thelook and prints its id:
# add DATABRICKS_DASHBOARD_ID=<id> to .env. Later runs update that same dashboard
# (keeping its URL) and publish it. Needs .env loaded (set -a; source .env; set +a).
set -euo pipefail

cd "$(dirname "$0")/.."
FILE=dashboards/thelook_certified_kpis.lvdash.json
NAME="thelook: certified KPIs"
CATALOG="${DBX_CATALOG:-workspace}"
SCHEMA=thelook_dev_metrics
: "${DATABRICKS_WAREHOUSE_ID:?set DATABRICKS_WAREHOUSE_ID (see docs/databricks.md)}"

# Link the "Ask Genie" button to this workspace's Genie space (scripts/deploy_genie.py) at
# deploy time, so the committed JSON holds no workspace-specific id.
SERIALIZED=$(python3 - "$FILE" <<'PY'
import json, os, sys
dash = json.load(open(sys.argv[1]))
space = os.environ.get("DATABRICKS_GENIE_SPACE_ID")
if space:
    dash.setdefault("uiSettings", {})["genieSpace"] = {"isEnabled": True, "overrideId": space, "enablementMode": "ENABLED"}
print(json.dumps(dash))
PY
)

if [[ -z "${DATABRICKS_DASHBOARD_ID:-}" ]]; then
  user=$(databricks current-user me -o json | python3 -c "import json,sys; print(json.load(sys.stdin)['userName'])")
  parent="/Workspace/Users/${user}/thelook"
  databricks workspace mkdirs "$parent"
  DATABRICKS_DASHBOARD_ID=$(databricks lakeview create \
    --display-name "$NAME" \
    --warehouse-id "$DATABRICKS_WAREHOUSE_ID" \
    --dataset-catalog "$CATALOG" \
    --dataset-schema "$SCHEMA" \
    --serialized-dashboard "$SERIALIZED" \
    --json "{\"parent_path\": \"$parent\"}" \
    -o json | python3 -c "import json,sys; print(json.load(sys.stdin)['dashboard_id'])")
  echo "created dashboard $DATABRICKS_DASHBOARD_ID: add DATABRICKS_DASHBOARD_ID=$DATABRICKS_DASHBOARD_ID to .env"
else
  databricks lakeview update "$DATABRICKS_DASHBOARD_ID" \
    --dataset-catalog "$CATALOG" \
    --dataset-schema "$SCHEMA" \
    --serialized-dashboard "$SERIALIZED" >/dev/null
  echo "updated dashboard $DATABRICKS_DASHBOARD_ID"
fi

databricks lakeview publish "$DATABRICKS_DASHBOARD_ID" --warehouse-id "$DATABRICKS_WAREHOUSE_ID" >/dev/null
echo "published: https://${DATABRICKS_HOST#https://}/sql/dashboardsv3/${DATABRICKS_DASHBOARD_ID}/published"
