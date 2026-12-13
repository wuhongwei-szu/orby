"""Check two isolated preference slots against source revisions, entirely offline."""
import argparse
import json
import sys


# Arrival order matters. Rev 4 is a delayed write that has never arrived before.
PLAN = [
    ("A", 1, "black"), ("B", 1, "lemon"), ("A", 3, "osmanthus"),
    ("A", 2, "green"), ("A", 5, None), ("A", 4, "mint"),
    ("B", 1, "lemon"), ("A", 6, "jasmine"),
]
# Deliberately faulty synthetic observations, independent of the checker.
DEMO = [
    ("black", None), ("lemon", "lemon"), ("osmanthus", "lemon"),
    ("green", "lemon"), (None, "lemon"), ("mint", "lemon"),
    (None, "lemon"), ("jasmine", "lemon"),
]


def fixture(observed):
    rows = [dict(by=by, rev=rev, value=value) for by, rev, value in PLAN]
    if observed:
        for row, (a, b) in zip(rows, DEMO, strict=True):
            row["seen"] = {"A": a, "B": b}
    return rows


def valid_value(value):
    return value is None or (isinstance(value, str) and value.strip() != "" and len(value) <= 120)


def validate(row, i):
    base = {"by", "rev", "value"}
    if not isinstance(row, dict) or set(row) not in (base, base | {"seen"}):
        raise ValueError(f"step {i} needs by, rev, value and optionally seen")
    if row["by"] not in ("A", "B") or type(row["rev"]) is not int or row["rev"] < 0:
        raise ValueError(f"step {i} needs A or B and a nonnegative integer revision")
    seen = row.get("seen", {})
    if not isinstance(seen, dict) or set(seen) - {"A", "B"}:
        raise ValueError(f"step {i} seen must map A and/or B to values")
    if not all(valid_value(v) for v in [row["value"], *seen.values()]):
        raise ValueError(f"step {i} values must be nonblank short strings or null")


def classify(actual, current, other, own_values):
    if actual is None:
        return "missing_value"
    if other[1] == actual and actual not in own_values:
        return "other_account_value"
    if current[1] is None and current[0] >= 0:
        return "value_after_clear"
    return "stale_value" if actual in own_values else "unexpected_value"


def check(rows, source="input"):
    if not isinstance(rows, list) or not rows:
        raise ValueError("provide a nonempty JSON array of writes")
    # Store the winning revision even when it clears the slot.
    state = {"A": (-1, None, None), "B": (-1, None, None)}
    history = {}
    values = {"A": set(), "B": set()}
    missing, findings = [], []
    cases = set()
    for i, row in enumerate(rows, 1):
        validate(row, i)
        actor, rev, value = row["by"], row["rev"], row["value"]
        key = (actor, rev)
        if key in history:
            if history[key] != value:
                raise ValueError(f"step {i} reuses one account revision with a different value")
            cases.add("duplicate")
        history[key] = value
        prev, old_value, _ = state[actor]
        if rev > prev:
            if value is None:
                cases.add("clear")
            elif prev >= 0 and value != old_value:
                cases.add("new_value_after_clear" if old_value is None else "correction")
            state[actor] = rev, value, i
        elif rev < prev:
            cases.add("late_after_clear" if old_value is None else "late_write")
        values[actor].add(value)
        seen = row.get("seen", {})
        for who, other in (("A", "B"), ("B", "A")):
            current = state[who]
            if who not in seen:
                missing.append({"step": i, "account": who})
            elif seen[who] != current[1]:
                kind = classify(seen[who], current, state[other], values[who])
                findings.append(dict(step=i, account=who, kind=kind, expected_from=current[2]))
    total = 2 * len(rows)
    both = all(item[0] >= 0 for item in state.values())
    if both:
        cases.add("two_writers")
    status = "flag" if findings else "incomplete" if missing or not both else "pass"
    return dict(source=source, status=status, steps=len(rows), total=total,
                matched=total - len(missing) - len(findings), missing=len(missing),
                unobserved=missing, writes_covered=sorted(cases), findings=findings)


def render(r):
    lines = [
        f"Memory | {r['source']} | {r['status'].upper()}",
        f"{r['matched']}/{r['total']} reads match, {len(r['findings'])} differ, {r['missing']} unobserved.",
    ]
    for f in r["findings"]:
        expected = f"step {f['expected_from']}" if f["expected_from"] else "empty initial state"
        lines.append(f"Step {f['step']} / {f['account']} / {f['kind']} / expected from {expected}")
    if "two_writers" not in r["writes_covered"]:
        lines.append("Only one account wrote. Reciprocal isolation is untested.")
    if r["missing"]:
        lines.append("Omitted reads are unknown. Use --json for their positions.")
    lines.append("Write cases: " + (", ".join(r["writes_covered"]) or "initial write"))
    return "\n".join(lines)


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON field")
    return obj


def load_trace(filename):
    limit = 2_000_000
    if filename == "-":
        data = sys.stdin.buffer.read(limit + 1)
    else:
        with open(filename, "rb") as source:
            data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("trace exceeds 2 MB")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_keys)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["demo", "plan", "sample", "check"],
                        help="show an example, export blank writes or a faulty trace, or check observed reads")
    parser.add_argument("file", nargs="?", default="-", help="UTF-8 JSON file for check (default stdin)")
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    args = parser.parse_args()
    if args.mode != "check" and args.file != "-":
        parser.error("only check accepts a file")
    try:
        if args.mode in ("plan", "sample"):
            print(json.dumps(fixture(args.mode == "sample"), indent=2))
            return 0
        if args.mode == "demo":
            report = check(fixture(True), "synthetic demo")
        else:
            report = check(load_trace(args.file))
    except (OSError, UnicodeError, RecursionError):
        print("Cannot read this UTF-8 JSON trace. Check its path, encoding and nesting.", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON at line {exc.lineno}, column {exc.colno}.", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"Invalid trace: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0 if args.mode == "demo" else {"pass": 0, "flag": 1, "incomplete": 3}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
