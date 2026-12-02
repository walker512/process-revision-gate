"""Deterministic, offline revision and unit checks for reviewed evidence records."""

import argparse
from collections import defaultdict
from datetime import date
import json
import re
import sys

LIMIT = 1_048_576
MAX_ROWS = 4096
REV_KEYS = {"model", "revision", "from", "until"}
REC_KEYS = {"model", "revision", "parameter", "value", "unit", "source"}
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", re.ASCII)
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)


class Invalid(ValueError):
    """Malformed evidence cannot be audited."""


def parse_day(value):
    if not isinstance(value, str) or not DAY.fullmatch(value):
        raise Invalid("expected an ISO calendar date YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise Invalid("invalid calendar date") from exc


def identifier(value):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise Invalid("invalid model, revision or parameter identifier")
    return value


def label(value):
    if not isinstance(value, str) or not value or len(value) > 240 or not value.isprintable():
        raise Invalid("expected nonempty printable evidence text up to 240 characters")
    if value != value.strip():
        raise Invalid("leading or trailing whitespace is not permitted")
    return value


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Invalid("duplicate JSON field")
        result[key] = value
    return result


def constant(_value):
    raise Invalid("non-finite number not permitted")


def load(path):
    with open(path, "rb") as source:
        data = source.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise Invalid("input exceeds 1 MiB")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=constant)
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, Invalid):
            raise
        raise Invalid("expected UTF-8 JSON") from exc


def validate(document):
    if (not isinstance(document, dict) or set(document) != {"schema", "revisions", "records"}
            or type(document["schema"]) != int or document["schema"] != 1):
        raise Invalid("expected schema 1 with revisions and records")
    revisions, records = document["revisions"], document["records"]
    if (not isinstance(revisions, list) or not isinstance(records, list)
            or not revisions or not records or len(revisions) + len(records) > MAX_ROWS):
        raise Invalid("require two nonempty arrays with at most 4096 combined entries")
    by_model = defaultdict(list)
    known = set()
    grouped = defaultdict(list)
    for item in revisions:
        if not isinstance(item, dict) or set(item) != REV_KEYS:
            raise Invalid("invalid revision fields")
        model, rev = (identifier(item[key]) for key in ("model", "revision"))
        start = parse_day(item["from"])
        until = None if item["until"] is None else parse_day(item["until"])
        if until is not None and start >= until:
            raise Invalid("revision end must be after start")
        if (model, rev) in known:
            raise Invalid("duplicate model/revision definition")
        known.add((model, rev))
        by_model[model].append((start, until, rev))
    for item in records:
        if not isinstance(item, dict) or set(item) != REC_KEYS:
            raise Invalid("invalid record fields")
        model, rev, parameter = (identifier(item[key]) for key in ("model", "revision", "parameter"))
        for key in ("value", "unit", "source"):
            label(item[key])
        grouped[(model, rev, parameter)].append(item.copy())
    return by_model, known, grouped


def conflicts(evidence):
    issues = []
    if len({row["unit"] for row in evidence}) > 1:
        issues.append("unit_conflict")
    units = defaultdict(set)
    for row in evidence:
        units[row["unit"]].add(row["value"])
    if any(len(raw) > 1 for raw in units.values()):
        issues.append("value_conflict")
    return issues


def overlaps(windows):
    # Only one prior witness is needed for each overlapping start. Keep the
    # previously seen interval with the farthest end; None means open-ended.
    farthest = None
    for start, until, rev in sorted(windows, key=lambda row: (row[0], row[2])):
        if farthest is not None and (farthest[0] is None or start < farthest[0]):
            yield farthest[1], rev
        if farthest is None or (farthest[0] is not None
                               and (until is None or until > farthest[0])):
            farthest = (until, rev)


def audit(document):
    models, known, grouped = validate(document)
    issues = []
    for model, windows in sorted(models.items()):
        for prior, current in overlaps(windows):
            issues.append({"code": "overlapping_windows", "model": model, "revisions": [prior, current]})
    for (model, rev, parameter), evidence in sorted(grouped.items()):
        codes = conflicts(evidence)
        if (model, rev) not in known:
            codes.insert(0, "undefined_revision")
        if codes:
            issues.append({"codes": codes, "model": model, "revision": rev,
                           "parameter": parameter, "evidence": evidence})
    return {"status": "blocked" if issues else "ok", "issues": issues}


def decide(document, model, parameter, as_of, revision=None):
    models, known, grouped = validate(document)
    model, parameter = identifier(model), identifier(parameter)
    if revision is not None:
        revision = identifier(revision)
    today = parse_day(as_of)
    def blocked(code, evidence=(), **extra):
        return {"status": "blocked", "issues": [code], "evidence": list(evidence), **extra}
    if model not in models:
        return blocked("unknown_model")
    if revision is not None and (model, revision) not in known:
        return blocked("undefined_revision")
    active = sorted(rev for start, until, rev in models[model]
                    if start <= today and (until is None or today < until))
    if len(active) > 1:
        return blocked("overlapping_effective_revisions", active_revisions=active)
    if not active:
        return blocked("no_effective_revision")
    chosen = active[0]
    if revision is not None and revision != chosen:
        return blocked("requested_revision_not_effective", active_revisions=active)
    dangling = [row for (m, rev, param), rows in grouped.items()
                if (m, param) == (model, parameter) and (m, rev) not in known for row in rows]
    if dangling:
        return blocked("undefined_revision", dangling)
    evidence = grouped.get((model, chosen, parameter), [])
    if not evidence:
        return blocked("missing_parameter_in_effective_revision", revision=chosen)
    issues = conflicts(evidence)
    if issues:
        return {"status": "blocked", "revision": chosen, "issues": issues, "evidence": evidence}
    return {"status": "ok", "revision": chosen, "issues": [], "evidence": evidence,
            "value": evidence[0]["value"], "unit": evidence[0]["unit"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    audit_cmd = subs.add_parser("audit", help="lint the full evidence set")
    audit_cmd.add_argument("file")
    query = subs.add_parser("query", help="check one parameter as of a date")
    query.add_argument("file")
    query.add_argument("--model", required=True)
    query.add_argument("--parameter", required=True)
    query.add_argument("--as-of", required=True)
    query.add_argument("--revision")
    args = parser.parse_args(argv)
    try:
        document = load(args.file)
        result = (audit(document) if args.command == "audit" else
                  decide(document, args.model, args.parameter, args.as_of, args.revision))
    except (OSError, Invalid) as exc:
        print(json.dumps({"status": "invalid", "error": str(exc) if isinstance(exc, Invalid)
                          else "cannot read input"}))
        return 2
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
