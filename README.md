# Grafana + Prometheus Lab

> Lab / learning project built on a personal test environment. Not production work and contains no employer data.

Grafana with a provisioned Prometheus datasource and a starter host-overview dashboard (CPU, memory, disk) fed by node_exporter.

```bash
docker compose up -d
```
Grafana: http://localhost:3000 (admin / admin, change on first login). Prometheus: http://localhost:9090.

Datasources and dashboards are provisioned from files, so the setup is reproducible and version-controlled.

## Alerting
Prometheus alert rules live in `alerting/host-alerts.yml` (instance down, high CPU/memory, disk filling, plus a watchdog heartbeat). Thresholds are loose lab values, tune before trusting.

`python3 scripts/validate_configs.py` sanity-checks prometheus.yml, the alert rules, provisioning and docker-compose.yml without needing Docker. Run it before committing config changes.

`python3 scripts/audit_alerts.py` goes further on the rules. It reports each finding with file and line: no `for`, a `for` under two scrapes, a critical alert that waits an hour, a missing or unexpected severity, a missing summary, an annotation that prints a label the expression dropped, a threshold outside 0-100 on a percentage expression, two alerts sharing a name or an expression, and a rule file prometheus.yml never loads. `--strict` fails the run on warnings and `--json` prints the findings for a pipeline. `docs/alert-tuning.md` says what each check is for and where a linter stops: thresholds and the cardinality of an expression are still a judgment call. `tests/test_audit_alerts.py` runs the audit against fixtures that trip every check (39 checks) and against this repo's own rules, which have to stay clean.

## Zabbix integration
The Grafana-Zabbix plugin (alexanderzobnin-zabbix-app) installs at startup via `GF_INSTALL_PLUGINS` in docker-compose.yml. `provisioning/datasources/zabbix.yml` wires it to your Zabbix API (set `ZABBIX_API_TOKEN` in the environment, never commit a real token). `dashboards/zabbix-noc-overview.json` is an original NOC dashboard: active-problems stat, monitored hosts, problem trend, and an ack-enabled problems table, with host group/host variables. Hand-written, inspired by the grafana/grafana-zabbix plugin docs, nothing copied. Config checks run with `python3 scripts/validate_configs.py`; start the stack with `docker compose up -d`.

