# Alert tuning

A rule that fires every week for something nobody acts on is worse than no rule: it trains the person on call to ignore the channel. Tuning is mostly about removing the alerts that were never actionable, and the mechanical part of that is easy to check.

`scripts/audit_alerts.py` reads the rule files and reports what is likely to make them noisy or silent. It knows nothing about your services, so it reports shape, not judgment:

| Check | Level | Why it matters |
| --- | --- | --- |
| no `for` | warning | One bad scrape fires the alert. A single slow scrape or a restart is enough. |
| `for` under two scrape intervals | warning | The rule is decided by one sample, and the `for` value reads as if it were doing something. |
| critical alert waiting more than an hour | warning | Nobody is paged for something an hour old; either the severity or the `for` is wrong. |
| no `severity` label | warning | Routing, silences and dashboards all key off it. Without it the alert lands in the default route, if there is one. |
| `severity` outside info / warning / critical | warning | A typo in a label value is invisible until the alert fires and goes nowhere. |
| no `summary` annotation | warning | The notification has no headline, so it reads as a template dump. |
| annotation prints a label the expression does not produce | warning | The message renders a blank, for example `$labels.mountpoint` after an aggregation that dropped it. |
| threshold outside 0-100 on a percentage expression | warning | The comparison can never be true, so the alert can never fire. |
| duplicate alert name in a group | warning | Two alerts with one name are impossible to tell apart in a notification or a silence. |
| two rules with the same expression in a group | warning | Almost always a copy-paste leftover; one of them is not what you meant. |
| rule with both `alert` and `record` | error | Not a valid rule. |
| alert with no expression | error | Not a valid rule. |
| group with no rules | warning | An empty group is usually a rule someone commented out and never removed. |
| rule file `prometheus.yml` never loads | error | The rules exist on disk and nothing evaluates them, which looks exactly like everything being healthy. |

```bash
python3 scripts/audit_alerts.py                  # alerting/*.yml in this directory
python3 scripts/audit_alerts.py --strict         # warnings fail the run too
python3 scripts/audit_alerts.py --json           # machine-readable findings
```

Exit codes: `0` nothing to fix, `1` findings that fail the run, `2` nothing to audit. `--strict` in CI is what keeps a new rule from arriving with a missing `for`; without it, warnings are printed and the run passes.

## A worked example

A CPU alert written in a hurry:

```yaml
- alert: HighCPUUsage
  expr: 100 - (rate(node_cpu_seconds_total{mode="idle"}[5m]) * 100) > 90
  labels:
    severity: warning
  annotations:
    summary: "High CPU on {{ $labels.instance }}"
```

The audit reports one thing: no `for`, so a single slow scrape fires it. The second problem is one the audit cannot see. The expression is not aggregated, so it produces one series per CPU core and the alert fires once per core, all with the same summary text. That is a judgment about what a CPU alert should mean, so it is a decision to make in the rule:

```yaml
- alert: HighCPUUsage
  expr: 100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100) > 90
  for: 10m
  labels:
    severity: warning
  annotations:
    summary: "High CPU on {{ $labels.instance }}"
```

That is one alert per host, after ten minutes of it, and the summary names the host it came from. Whether 90% is the right threshold is a question about the service, and no linter can answer it.

## What the audit cannot see

- It reads PromQL as text: it looks for `by`/`without`/`on` clauses and label matchers. An unusual expression can slip past the label and percentage checks.
- It does not know metric semantics or cardinality, so it cannot tell a rule that fires per disk (useful) from one that fires per connection (thousands of alerts).
- It cannot tell you a threshold is wrong, that an alert duplicates a symptom already covered, or that nobody owns the alert.
- A clean run means the shape is right, not that the alerting is good.

Lab / learning project.
