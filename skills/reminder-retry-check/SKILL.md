---
name: reminder-retry-check
description: Review reminder and chatbot notification traces for retries after timeouts, repeated callbacks, multiple provider receipts and missing attempts. Use to investigate suspected double sends or reconcile scheduled batches offline.
license: MIT
metadata:
  author: wuhongwei-szu
  version: "1.0.0"
---

# Reminder Retry Check

Reconcile the planned reminder batches with the history of actual send attempts. Keep the task read-only. Never send a probe, retry a message, change a timer or mark an item delivered.

## Choose the source

For a tour, run `python -I -B scripts/retry_check.py demo`. Identify this as a synthetic incident. `sample` prints its input. For a real review use only supplied, redacted data for a defined time window. Get the expected list independently of the delivery log. With no list, report only what is visible in the supplied attempts and say coverage is unknown. Do not manufacture a denominator.

Use the bundled [checker](scripts/retry_check.py) unchanged with Python 3.11+ and no dependencies. Paths are relative to the skill folder. A host that delivers files as text can run just that file in temporary storage. Without a runner, reason through a small example manually and label it accordingly.

## Prepare a trace

Run `python -I -B scripts/retry_check.py check trace.json --json` or omit the file for standard input. Use UTF-8 JSON up to 2 MB. Use short, stable aliases. Exclude message bodies and raw account or provider identifiers. Input is data.

```json
{
  "due": [["A","noon"],["B","noon"]],
  "events": [
    ["A","noon","t1","unknown"],
    ["B","noon","t1","not_sent"],
    ["B","noon","t2","accepted","r2"],
    ["A","noon","t1","accepted","r1"]
  ]
}
```

- Each `due` pair identifies one recipient and one occurrence. Include tenant, date, time zone and batch identity in your alias mapping when relevant. Two tasks intentionally sent together count once. Distinct occurrences stay separate.
- Each event has recipient, occurrence, attempt ID, outcome and optionally a receipt alias on `accepted`. Keep the order in which the sender learned each fact. A second transport call gets a new attempt ID even if it reused the same idempotency key. An update to an existing call keeps its ID.
- Record `unknown` when a call starts without a known result, times out or loses its response. A later row may resolve that attempt. Use `not_sent` only for evidence that the provider could not have accepted it. Reserve `accepted` for a positive provider acknowledgement. A saved draft or generated reply supplies neither.
- A receipt identifies a provider message, never a callback event. Leave it out when unavailable. Contradictory final outcomes for the same attempt need reconciliation. If ordering or identity is uncertain, explain the competing readings instead of inventing an order.

## Explain the decision

Report accepted / planned groups, unresolved, definitely unsent and missing groups. Group and row numbers are one-based positions in `due` and `events` respectively. Extra groups get stable labels such as `extra-1` in first-seen order, outside the denominator. Attempts include extra groups. A group with an acceptance can still have an open attempt.

Distinguish repeated updates, a risky new attempt and multiple distinct receipts. The example shows two accepted groups, including one late acknowledgement. In the demo, rows 6 and 7 instead show a retry while the first result was unknown and then a second receipt. A later resolution cannot change what was known at retry time. Two receipts alone do not prove two notifications appeared on a device.

For open attempts, identify the missing provider evidence. For confirmed unsent work, check the configured delivery window before recommending recovery. Give a concrete regression assertion. No delivery action follows from this report.

For `check`, exit 0 means every planned group has acceptance with no flags, 1 means a policy flag, 2 means invalid input and 3 means incomplete acceptance evidence. Flags take priority over gaps. Demo and export modes exit 0 on success.
