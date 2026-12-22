# Optional checks: metrics, alerts, and privacy

Both optional checks are off by default. Their status and coverage appear in
every `/v1/improve` response so a caller never mistakes silence for a pass.

## Semantic guard (R-33)

Metrics exposed on `/metrics`:

- `semantic_guard_status_total{status,model}` for `not_checked`, `advisory`,
  and `unavailable`.
- `semantic_guard_pairs_checked_total{model}`,
  `semantic_guard_flagged_total{model}`, and
  `semantic_guard_unassessed_total{model}`.
- `semantic_guard_timeouts_total{model}` and
  `semantic_guard_cap_hits_total{model,cap}`.

Structured logs carry only status, reason code, model, coverage counts, and
duration. They never include sentence text. Set `SEMANTIC_CHECK_ENABLED=1` and
the `SEMANTIC_*` configuration variables only after the endpoint, revision,
weight hash, licence, owner, and data-flow owner are recorded in the threat
model. External endpoints require approval and no-retention terms.

## Grammar and terminology pass (R-34)

Metrics exposed on `/metrics`:

- `grammar_check_status_total{status,tool,version}`.
- `grammar_check_findings_total{category,tool,version}`.
- `grammar_check_timeouts_total{tool,version}` and
  `grammar_check_cap_hits_total{tool,version}`.

Logs carry counts and tool metadata only. The built-in engine uses pinned
rule data hashed in `digest`; an optional LanguageTool sidecar must be a
local or in-cluster URL with egress denied. A missing tool, timeout, content
cap, or version/digest mismatch returns `unavailable`, never a pass.

## Alert rules

`deploy/observability/plain-language-desk-alerts.yaml` defines a
`PrometheusRule` for a sustained unavailable ratio in either optional check
and a timeout ratio. The dashboard panels show status counts, pairs checked,
flagged pairs, unassessed pairs, and sentence coverage for the semantic guard,
and checked/findings counts for grammar. Import the queries from the rule
expressions or keep equivalent panels in Grafana.
