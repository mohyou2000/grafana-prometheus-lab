#!/usr/bin/env python3
"""Audit Prometheus alert rules for the mistakes that make them noisy or silent.

Reads rule files and reports each finding with file and line, in two levels:

  error    the rule cannot work as written, or nothing evaluates it: no alert
           name, no expression, both alert and record, a rule file that
           prometheus.yml never loads
  warning  the rule works but is likely to be noisy or to notify badly: no
           `for`, a `for` shorter than two scrapes, a critical alert that
           waits more than an hour, no severity label or an unexpected one,
           no summary annotation, an annotation that prints a label the
           expression does not produce, a threshold outside 0-100 on a
           percentage expression, two alerts sharing a name or an expression
           in one group

    python3 scripts/audit_alerts.py                        # alerting/*.yml
    python3 scripts/audit_alerts.py path/to/rules.yml --strict
    python3 scripts/audit_alerts.py --json

Exit codes: 0 nothing to fix, 1 findings that fail the run (warnings only
count with --strict), 2 no rule files to audit.

The expression analysis reads PromQL as text: it looks for by/without/on
clauses and label matchers, which covers the usual rules. It is not a PromQL
parser, so an unusual expression can still slip past a check.

Lab / learning project. Standard library plus PyYAML.
"""

import argparse
import glob
import json
import os
import re
import sys

import yaml

SEVERITIES = {"info", "warning", "critical"}
CRITICAL_PATIENCE = 3600  # seconds a critical alert may wait before it is worth a look

DURATION_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|s|m|h|d|w|y)")
DURATION_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800,
                  "y": 31536000}
LABEL_REF = re.compile(r"\$labels\.([A-Za-z_][A-Za-z0-9_]*)")
AGGREGATION = re.compile(r"\b(by|without|on|ignoring|group_left|group_right)\s*\(([^)]*)\)")
SELECTOR = re.compile(r"\{([^}]*)\}")
MATCHER_LABEL = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*(=~|!~|!=|=)")
COMPARISON = re.compile(r"(>=|<=|==|!=|>|<)\s*(-?\d+(?:\.\d+)?)")
PERCENT = re.compile(r"\*\s*100\b")
ALWAYS_FIRING = re.compile(r"^\s*vector\s*\(")


def parse_duration(text):
    """Prometheus duration ('2m', '1h30m') in seconds, or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip()
    total = 0.0
    position = 0
    for match in DURATION_PART.finditer(text):
        if match.start() != position:
            return None
        total += float(match.group(1)) * DURATION_UNITS[match.group(2)]
        position = match.end()
    if position != len(text):
        return None
    return total


def produced_labels(expr):
    """Labels the alert can print, as far as the expression text shows.

    Returns (labels, aggregated). With aggregated False the expression passes
    series through untouched, so any label of the metric can appear and the
    check has nothing to say.
    """
    labels = set()
    aggregated = False
    for match in AGGREGATION.finditer(expr):
        aggregated = True
        labels.update(part.strip() for part in match.group(2).split(",") if part.strip())
    for match in SELECTOR.finditer(expr):
        for label in MATCHER_LABEL.finditer(match.group(1)):
            labels.add(label.group(1))
    return labels, aggregated


def finding(path, line, level, group, alert, message):
    return {"file": path, "line": line, "level": level, "group": group,
            "alert": alert, "message": message}


def audit_rule(rule, group_name, path, line, scrape_seconds):
    findings = []
    alert = rule.get("alert")
    record = rule.get("record")
    name = alert or record or "?"

    def add(level, message):
        findings.append(finding(path, line, level, group_name, name, message))

    if alert and record:
        add("error", "rule has both alert and record")
        return findings
    if not alert and not record:
        add("error", "rule has neither an alert name nor a record name")
        return findings
    if record:
        return findings  # recording rules are not alerts, nothing else applies

    expr = rule.get("expr")
    if not expr or not str(expr).strip():
        add("error", "alert has no expression")
        return findings
    expr = str(expr)

    duration = None
    if "for" in rule:
        duration = parse_duration(rule.get("for"))
        if duration is None:
            add("warning", "cannot read for: {!r}".format(rule.get("for")))
    elif not ALWAYS_FIRING.search(expr):
        add("warning", "no for, so one bad sample is enough to fire")

    if duration is not None:
        if scrape_seconds and duration < 2 * scrape_seconds:
            add("warning", "for {} is under two scrapes at {}, so it fires on a "
                           "single bad sample".format(rule.get("for"), _fmt_seconds(scrape_seconds)))
        severity = (rule.get("labels") or {}).get("severity")
        if severity == "critical" and duration >= CRITICAL_PATIENCE:
            add("warning", "critical alert waits {} before firing".format(rule.get("for")))

    labels = rule.get("labels") or {}
    severity = labels.get("severity")
    if not severity:
        add("warning", "no severity label, so routing cannot tell this alert apart")
    elif str(severity) not in SEVERITIES:
        add("warning", "severity {!r} is not one of {}".format(severity, ", ".join(sorted(SEVERITIES))))

    annotations = rule.get("annotations") or {}
    if not annotations.get("summary"):
        add("warning", "no summary annotation, so the notification has no headline")

    known, aggregated = produced_labels(expr)
    if aggregated:
        for key, text in sorted(annotations.items()):
            for label in LABEL_REF.findall(str(text)):
                if label not in known:
                    add("warning", "annotation '{}' prints $labels.{}, which the expression "
                                   "does not produce".format(key, label))

    if PERCENT.search(expr):
        comparisons = COMPARISON.findall(expr)
        if comparisons:
            operator, value = comparisons[-1]
            number = float(value)
            if number > 100 or number < 0:
                add("warning", "threshold {}{} is outside 0-100 on a percentage "
                               "expression".format(operator, value))
    return findings


def _fmt_seconds(seconds):
    if seconds % 3600 == 0:
        return "{}h".format(int(seconds // 3600))
    if seconds % 60 == 0:
        return "{}m".format(int(seconds // 60))
    return "{}s".format(int(seconds) if seconds == int(seconds) else seconds)


def rule_lines(text):
    """Map (group name, alert name) to the 1-based line of the alert name."""
    try:
        root = yaml.compose(text)
    except yaml.YAMLError:
        return {}
    lines = {}
    if not isinstance(root, yaml.MappingNode):
        return lines
    for key_node, value_node in root.value:
        if key_node.value != "groups" or not isinstance(value_node, yaml.SequenceNode):
            continue
        for group_node in value_node.value:
            if not isinstance(group_node, yaml.MappingNode):
                continue
            group_name = None
            rules_node = None
            for group_key, group_value in group_node.value:
                if group_key.value == "name":
                    group_name = group_value.value
                elif group_key.value == "rules":
                    rules_node = group_value
            if not isinstance(rules_node, yaml.SequenceNode):
                continue
            for rule_node in rules_node.value:
                if not isinstance(rule_node, yaml.MappingNode):
                    continue
                for rule_key, rule_value in rule_node.value:
                    if rule_key.value == "alert":
                        lines[(group_name, rule_value.value)] = rule_value.start_mark.line + 1
    return lines


def audit_file(path, scrape_seconds, loaded=None, display=None):
    display = display or path
    try:
        with open(path, errors="replace") as handle:
            text = handle.read()
    except OSError as exc:
        return [finding(display, 0, "error", None, None,
                        "cannot read the file: {}".format(exc.strerror or exc))]
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        flat = " ".join(str(exc).split())
        return [finding(display, 0, "error", None, None, "does not parse as YAML: {}".format(flat))]

    findings = []
    if loaded is not None and path not in loaded:
        findings.append(finding(display, 0, "error", None, None,
                                "not matched by rule_files in prometheus.yml, so nothing loads it"))
    if not isinstance(data, dict):
        findings.append(finding(display, 0, "error", None, None, "no rule document at the top level"))
        return findings
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        findings.append(finding(display, 0, "error", None, None, "no groups in the file"))
        return findings

    lines = rule_lines(text)
    for group in groups:
        if not isinstance(group, dict):
            findings.append(finding(display, 0, "error", None, None, "a group is not a mapping"))
            continue
        group_name = group.get("name")
        if not group_name:
            findings.append(finding(display, 0, "error", None, None, "a group has no name"))
        rules = group.get("rules")
        if not isinstance(rules, list) or not rules:
            findings.append(finding(display, 0, "warning", group_name, None,
                                    "group '{}' has no rules".format(group_name)))
            continue

        seen_names = {}
        seen_exprs = {}
        for rule in rules:
            if not isinstance(rule, dict):
                findings.append(finding(display, 0, "error", group_name, None,
                                        "a rule is not a mapping"))
                continue
            name = rule.get("alert") or rule.get("record")
            line = lines.get((group_name, name), 0)
            if name in seen_names:
                findings.append(finding(display, line, "warning", group_name, name,
                                        "second alert with this name in group '{}', so "
                                        "notifications cannot tell them apart".format(group_name)))
            seen_names[name] = True
            expr = str(rule.get("expr", "")).strip()
            if expr:
                if expr in seen_exprs:
                    findings.append(finding(display, line, "warning", group_name, name,
                                            "same expression as '{}' in group '{}', so one of "
                                            "the two is probably a leftover".format(
                                                seen_exprs[expr], group_name)))
                seen_exprs[expr] = name
            findings.extend(audit_rule(rule, group_name, display, line, scrape_seconds))
    return findings


def load_prometheus(path):
    """Scrape interval in seconds and the rule files the config loads, if it exists."""
    if not os.path.exists(path):
        return None, None
    try:
        with open(path, errors="replace") as handle:
            data = yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError):
        return None, None
    interval = parse_duration((data.get("global") or {}).get("scrape_interval", "1m"))
    patterns = data.get("rule_files") or []
    if not patterns:
        # No rule_files to compare against, so the loading check has nothing to say.
        return interval, None
    loaded = set()
    config_dir = os.path.dirname(os.path.abspath(path))
    for pattern in patterns:
        for match in glob.glob(os.path.join(config_dir, str(pattern))):
            loaded.add(os.path.abspath(match))
    return interval, loaded


def build_parser():
    parser = argparse.ArgumentParser(description="Audit Prometheus alert rules.")
    parser.add_argument("files", nargs="*", help="rule files (default: alerting/*.yml here)")
    parser.add_argument("--prometheus", default="prometheus.yml",
                        help="prometheus.yml to read the scrape interval and rule_files from")
    parser.add_argument("--strict", action="store_true", help="fail on warnings too")
    parser.add_argument("--json", action="store_true", help="print the findings as JSON")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    files = args.files or sorted(glob.glob(os.path.join(os.getcwd(), "alerting", "*.yml")))
    if not files:
        print("audit_alerts: no rule files to audit", file=sys.stderr)
        return 2

    scrape_seconds, loaded = load_prometheus(args.prometheus)
    findings = []
    for path in files:
        display = os.path.relpath(path, os.getcwd()) if os.path.isabs(path) else path
        absolute = os.path.abspath(path)
        findings.extend(audit_file(absolute, scrape_seconds or 60.0, loaded, display))

    findings.sort(key=lambda item: (item["file"], item["line"]))
    errors = [item for item in findings if item["level"] == "error"]
    warnings = [item for item in findings if item["level"] == "warning"]

    if args.json:
        print(json.dumps({"findings": findings,
                          "counts": {"error": len(errors), "warning": len(warnings)},
                          "files": len(files)}, indent=2))
    else:
        for item in findings:
            print("{}:{}: {}: {}{}".format(
                item["file"], item["line"], item["level"], item["alert"] + ": " if item["alert"] else "",
                item["message"]))
        if findings:
            print()
            print("{} finding(s) in {} file(s): {} error(s), {} warning(s)".format(
                len(findings), len(files), len(errors), len(warnings)))
        else:
            print("No findings in {} file(s)".format(len(files)))

    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
