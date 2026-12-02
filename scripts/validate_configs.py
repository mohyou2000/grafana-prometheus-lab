#!/usr/bin/env python3
"""Validate the lab's YAML configs without needing promtool or Docker.

Checks that prometheus.yml, the alert rules, the provisioning files and
docker-compose.yml all parse as YAML and carry the keys this lab expects.
Not a replacement for `promtool check config` on a real box, but it catches
broken YAML and missing sections before you commit.

    python3 scripts/validate_configs.py

Lab / learning project.
"""

import glob
import os
import sys

import yaml

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

failures = []
checks = 0


def check(description, ok):
    global checks
    checks += 1
    status = "ok  " if ok else "FAIL"
    print("[{}] {}".format(status, description))
    if not ok:
        failures.append(description)


def load_yaml(path):
    full = os.path.join(REPO_ROOT, path)
    if not os.path.exists(full):
        check("{} exists".format(path), False)
        return None
    try:
        with open(full) as handle:
            return yaml.safe_load(handle)
    except yaml.YAMLError as exc:
        check("{} parses as YAML ({})".format(path, exc), False)
        return None


def main():
    prometheus = load_yaml("prometheus.yml")
    if prometheus is not None:
        check("prometheus.yml parses as YAML", True)
        check(
            "prometheus.yml has scrape_configs",
            isinstance(prometheus.get("scrape_configs"), list)
            and len(prometheus["scrape_configs"]) > 0,
        )
        check(
            "prometheus.yml loads alerting/*.yml rules",
            any("alerting" in str(p) for p in prometheus.get("rule_files", [])),
        )

    rule_files = sorted(glob.glob(os.path.join(REPO_ROOT, "alerting", "*.yml")))
    check("at least one alert rule file exists", len(rule_files) > 0)
    for path in rule_files:
        rel = os.path.relpath(path, REPO_ROOT)
        data = load_yaml(rel)
        if data is None:
            continue
        check("{} parses as YAML".format(rel), True)
        groups = data.get("groups", [])
        check("{} has rule groups".format(rel), len(groups) > 0)
        for group in groups:
            rules = group.get("rules", [])
            check(
                "group '{}' has rules".format(group.get("name", "?")),
                len(rules) > 0,
            )
            for rule in rules:
                check(
                    "rule '{}' has expr and alert name".format(rule.get("alert", "?")),
                    bool(rule.get("alert")) and bool(rule.get("expr")),
                )

    datasource = load_yaml("provisioning/datasources/prometheus.yml")
    if datasource is not None:
        check("provisioning/datasources/prometheus.yml parses as YAML", True)
        check(
            "datasource provisioning defines a Prometheus source",
            any(
                d.get("type") == "prometheus"
                for d in datasource.get("datasources", [])
            ),
        )

    compose = load_yaml("docker-compose.yml")
    if compose is not None:
        check("docker-compose.yml parses as YAML", True)
        services = compose.get("services", {})
        for expected in ("prometheus", "grafana"):
            check("docker-compose.yml has a {} service".format(expected), expected in services)

    print()
    if failures:
        print("{} of {} checks failed".format(len(failures), checks))
        sys.exit(1)
    print("All {} checks passed".format(checks))


if __name__ == "__main__":
    main()
