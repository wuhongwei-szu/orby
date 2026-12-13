"""Check reminder retry history without sending, scheduling or contacting a provider."""
import argparse
import json
import sys


DEMO = {
    "due": [["A", "noon"], ["B", "noon"], ["A", "tea"], ["B", "tea"], ["B", "eve"]],
    "events": [
        ["A", "noon", "t1", "accepted", "p1"],
        ["A", "noon", "t1", "accepted", "p1"],
        ["B", "noon", "t1", "not_sent"],
        ["B", "noon", "t2", "accepted", "p2"],
        ["A", "tea", "t1", "unknown"],
        ["A", "tea", "t2", "accepted", "p3"],
        ["A", "tea", "t1", "accepted", "p4"],
        ["B", "tea", "t1", "unknown"],
    ],
}


def validate_row(row, lengths, context):
    if not isinstance(row, list) or len(row) not in lengths:
        raise ValueError(f"{context} needs {lengths} fields")
    if not all(isinstance(v, str) and v == v.strip() and 0 < len(v) <= 120 for v in row):
        raise ValueError(f"{context} needs short nonempty string aliases without outer spaces")


class Group:
    """One recipient and occurrence. A notification batch can contain many tasks."""

    def __init__(self, number):
        self.number = number
        self.attempts = {}
        self.accepted = False
        self.acceptances = set()
        self.unknown = set()
        self.repeated = 0

    def observe(self, attempt, status, receipt, row, findings):
        def flag(kind):
            findings.append(dict(row=row, group=self.number, kind=kind))

        if attempt not in self.attempts:
            # What was known at the time of the new attempt? A later update
            # can settle the earlier result but cannot change that decision.
            if self.accepted:
                flag("retry_after_acceptance")
            elif self.unknown:
                flag("retry_while_unknown")
        else:
            old, ref = self.attempts[attempt]
            if old != "unknown" and old != status:
                raise ValueError(f"event {row} contradicts a final attempt outcome")
            if ref and receipt and receipt != ref:
                raise ValueError(f"event {row} changes the receipt for a single attempt")
            if old == status and (ref or not receipt):
                self.repeated += 1
                return
        self.attempts[attempt] = status, receipt
        if status == "unknown":
            self.unknown.add(attempt)
        else:
            self.unknown.discard(attempt)
        if status == "accepted":
            self.accepted = True
            if receipt and receipt not in self.acceptances:
                if self.acceptances:
                    flag("distinct_receipts")
                self.acceptances.add(receipt)

    def outcome(self):
        if self.accepted:
            return "accepted"
        if self.unknown:
            return "unresolved"
        return "not_sent" if self.attempts else "missing"


def check(doc, source="input"):
    if not isinstance(doc, dict) or set(doc) != {"due", "events"}:
        raise ValueError("provide exactly due and events arrays")
    if not isinstance(doc["due"], list) or not doc["due"] or not isinstance(doc["events"], list):
        raise ValueError("due must be a nonempty list and events a list")
    groups = {}
    for i, pair in enumerate(doc["due"], 1):
        validate_row(pair, (2,), f"due item {i}")
        key = tuple(pair)
        if key in groups:
            raise ValueError(f"due item {i} repeats a recipient and occurrence")
        groups[key] = Group(i)
    planned = list(groups.values())
    findings = []
    for i, event in enumerate(doc["events"], 1):
        validate_row(event, (4, 5), f"event {i}")
        recipient, slot, attempt, status, *ref = event
        if status not in ("accepted", "not_sent", "unknown") or (ref and status != "accepted"):
            raise ValueError(f"event {i} needs accepted [receipt], not_sent or unknown")
        key = (recipient, slot)
        if key not in groups:
            number = f"extra-{len(groups) - len(planned) + 1}"
            groups[key] = Group(number)
            findings.append(dict(row=i, group=number, kind="unplanned_group"))
        groups[key].observe(attempt, status, ref[0] if ref else None, i, findings)
    outcomes = [g.outcome() for g in planned]
    counts = {key: outcomes.count(key) for key in ("accepted", "unresolved", "not_sent", "missing")}
    status = "flag" if findings else "pass" if counts["accepted"] == len(planned) else "incomplete"
    return dict(source=source, status=status, due=len(planned), **counts,
                attempts=sum(len(g.attempts) for g in groups.values()),
                repeated_updates=sum(g.repeated for g in groups.values()),
                groups=[dict(group=g.number, outcome=g.outcome(), attempts=len(g.attempts),
                             open_attempts=len(g.unknown), distinct_receipts=len(g.acceptances))
                        for g in planned],
                findings=findings)


def render(r):
    lines = [
        f"Reminders | {r['source']} | {r['status'].upper()}",
        f"{r['accepted']}/{r['due']} planned groups have an acceptance. "
        f"{r['unresolved']} unresolved, {r['not_sent']} not sent, {r['missing']} missing.",
        f"{r['attempts']} attempts in the trace, {r['repeated_updates']} repeated status updates.",
    ]
    for f in r["findings"]:
        lines.append(f"Row {f['row']} / group {f['group']} / {f['kind']}")
    for g in r["groups"]:
        if g["outcome"] != "accepted" or g["open_attempts"]:
            lines.append(f"Group {g['group']} / {g['outcome']} / open attempts {g['open_attempts']}")
    lines.append("Acceptance does not prove device delivery or reading. No messages sent by this check.")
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
    parser.add_argument("mode", choices=["demo", "sample", "check"],
                        help="show the demo, export its faulty trace or check an observed trace")
    parser.add_argument("file", nargs="?", default="-", help="UTF-8 JSON file for check (default stdin)")
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    args = parser.parse_args()
    if args.mode != "check" and args.file != "-":
        parser.error("only check accepts a file")
    try:
        if args.mode == "sample":
            print(json.dumps(DEMO, indent=2))
            return 0
        if args.mode == "demo":
            report = check(DEMO, "synthetic demo")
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
