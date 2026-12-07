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

## Zabbix integration
The Grafana-Zabbix plugin (alexanderzobnin-zabbix-app) installs at startup via `GF_INSTALL_PLUGINS` in docker-compose.yml. `provisioning/datasources/zabbix.yml` wires it to your Zabbix API (set `ZABBIX_API_TOKEN` in the environment, never commit a real token). `dashboards/zabbix-noc-overview.json` is an original NOC dashboard: active-problems stat, monitored hosts, problem trend, and an ack-enabled problems table, with host group/host variables. Hand-written, inspired by the grafana/grafana-zabbix plugin docs, nothing copied. Config checks run with `python3 scripts/validate_configs.py`; start the stack with `docker compose up -d`.

