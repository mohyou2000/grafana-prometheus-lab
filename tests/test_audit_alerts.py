#!/usr/bin/env python3
"""Offline test of scripts/audit_alerts.py.

Runs the audit CLI against the rule fixtures: one file that trips every check,
one that must stay quiet, one that is not valid YAML, plus the repo's own
alerting/host-alerts.yml. Covers the exit codes, --strict and the JSON
output, and imports parse_duration directly for the duration cases the CLI
cannot reach. Run from the repo root:

    python3 tests/test_audit_alerts.py
"""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "audit_alerts.py")
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "rules")
NOISY = os.path.join(FIXTURES, "noisy-rules.yml")
CLEAN = os.path.join(FIXTURES, "clean-rules.yml")
BROKEN = os.path.join(FIXTURES, "broken", "broken-rules.yml")

failures = []


def check(description, ok):
    print("[{}] {}".format("ok  " if ok else "FAIL", description))
    if not ok:
        failures.append(description)


def run(*argv):
    return subprocess.run([sys.executable, SCRIPT] + list(argv),
                          capture_output=True, text=True, cwd=ROOT)


def write_prometheus(directory, scrape_interval, patterns):
    path = os.path.join(directory, "prometheus.yml")
    with open(path, "w") as handle:
        handle.write("global:\n  scrape_interval: {}\nrule_files:\n".format(scrape_interval))
        for pattern in patterns:
            handle.write('  - "{}"\n'.format(pattern))
    return path


def main():
    with tempfile.TemporaryDirectory() as workdir:
        # A config that loads both fixture files at the lab's 15s scrape interval.
        prometheus = write_prometheus(workdir, "15s", [os.path.join(FIXTURES, "*.yml")])

        proc = run(CLEAN, "--prometheus", prometheus)
        check("a clean rule file exits 0", proc.returncode == 0)
        check("a clean rule file reports no findings", "No findings" in proc.stdout)

        proc = run(NOISY, "--prometheus", prometheus)
        check("the noisy fixture exits 1", proc.returncode == 1)
        expected = [
            ("FlappyCPU", "no for, so one bad sample is enough to fire"),
            ("NoSeverity", "no severity label"),
            ("OddSeverity", "severity 'page' is not one of"),
            ("NoSummary", "no summary annotation"),
            ("SingleScrape", "under two scrapes at 15s"),
            ("CriticalTooSlow", "critical alert waits 2h before firing"),
            ("WrongLabel", "prints $labels.mountpoint, which the expression does not produce"),
            ("ImpossiblePercent", "threshold >150 is outside 0-100"),
            ("UnreadableFor", "cannot read for: '10 minutes'"),
            ("Duplicate", "second alert with this name in group 'noisy'"),
            ("SameExpression", "same expression as 'Duplicate' in group 'noisy'"),
            ("BothKinds", "rule has both alert and record"),
            ("NoExpression", "alert has no expression"),
        ]
        for alert, message in expected:
            check("{}: {}".format(alert, message), message in proc.stdout and alert in proc.stdout)
        check("the always-firing watchdog is left alone", "Watchdog" not in proc.stdout)
        check("the summary counts 2 errors and 11 warnings",
              "2 error(s), 11 warning(s)" in proc.stdout)
        check("findings carry the line of the alert name",
              "noisy-rules.yml:6: warning: FlappyCPU" in proc.stdout
              and "noisy-rules.yml:83: warning: Duplicate" in proc.stdout)

        proc = run(NOISY, "--prometheus", prometheus, "--json")
        try:
            report = json.loads(proc.stdout)
        except ValueError:
            report = {}
        check("--json prints a report", report.get("files") == 1)
        check("--json counts match the text run",
              report.get("counts") == {"error": 2, "warning": 11})
        check("--json findings carry file, line, level, alert and message",
              all({"file", "line", "level", "alert", "message"} <= set(item)
                  for item in report.get("findings", [])))

        # A rule file the config never loads is an error, because nothing evaluates it.
        only_clean = write_prometheus(workdir, "15s", [CLEAN])
        proc = run(NOISY, "--prometheus", only_clean)
        check("a rule file prometheus.yml does not load is an error",
              "not matched by rule_files in prometheus.yml" in proc.stdout
              and "error" in proc.stdout)
        proc = run(CLEAN, "--prometheus", only_clean)
        check("a rule file the config loads passes that check",
              "rule_files" not in proc.stdout)

        proc = run(BROKEN, "--prometheus", prometheus)
        check("a file that is not valid YAML exits 1", proc.returncode == 1)
        check("a file that is not valid YAML says so", "does not parse as YAML" in proc.stdout)

        # --strict turns warnings into a failing run.
        warning_only = os.path.join(workdir, "warning-only.yml")
        with open(warning_only, "w") as handle:
            handle.write(
                "groups:\n"
                "  - name: one-warning\n"
                "    rules:\n"
                "      - alert: NoFor\n"
                "        expr: node_load1 > 4\n"
                "        labels:\n"
                "          severity: warning\n"
                "        annotations:\n"
                "          summary: \"Load high on {{ $labels.instance }}\"\n")
        strict_config = write_prometheus(workdir, "15s", [warning_only])
        proc = run(warning_only, "--prometheus", strict_config)
        check("warnings alone exit 0 without --strict", proc.returncode == 0)
        proc = run(warning_only, "--prometheus", strict_config, "--strict")
        check("warnings alone exit 1 with --strict", proc.returncode == 1)

        # With nothing to audit in the current directory the run says so instead of
        # reporting a clean pass.
        proc = subprocess.run([sys.executable, SCRIPT], capture_output=True, text=True,
                              cwd=workdir)
        check("no rule files to audit exits 2", proc.returncode == 2)
        check("no rule files to audit says so", "no rule files to audit" in proc.stderr)

    # The rules that ship in this repo have to pass their own audit.
    proc = run()
    check("the repo's own alert rules pass the audit", proc.returncode == 0 and "No findings" in proc.stdout)

    # Duration parsing, including the forms the rule files cannot show.
    spec = importlib.util.spec_from_file_location("audit_alerts", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for text, seconds in [("30s", 30.0), ("2m", 120.0), ("1h30m", 5400.0), ("1d", 86400.0),
                          ("500ms", 0.5), ("10 minutes", None), ("", None), ("5", None)]:
        check("parse_duration({!r}) is {}".format(text, seconds),
              module.parse_duration(text) == seconds)

    print()
    if failures:
        print("{} check(s) failed".format(len(failures)))
        sys.exit(1)
    print("All audit checks passed")


if __name__ == "__main__":
    main()
