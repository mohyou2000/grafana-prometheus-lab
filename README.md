# Grafana + Prometheus Lab

> Lab / learning project built on a personal test environment. Not production work and contains no employer data.

Grafana with a provisioned Prometheus datasource and a starter host-overview dashboard (CPU, memory, disk) fed by node_exporter.

```bash
docker compose up -d
```
Grafana: http://localhost:3000 (admin / admin, change on first login). Prometheus: http://localhost:9090.

Datasources and dashboards are provisioned from files, so the setup is reproducible and version-controlled.
