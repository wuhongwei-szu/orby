---
name: chat-memory-check
description: Test a chatbot's private memory for cross-account mix-ups, stale updates and preferences that return after deletion. Use when reviewing a memory change, replaying two users' writes, or interpreting redacted read snapshots.
license: MIT
metadata:
  author: wuhongwei-szu
  version: "1.0.0"
---

# Chat Memory Check

Check one private, single-valued preference in two initially empty accounts. The contract is that the highest source revision per account wins, including a clear. Use this for a store, retrieval result or model context, one layer per run. Ask about the intended sharing rule if a value might be deliberately shared.

## Pick the evidence

- For a tour, run `python -I -B scripts/memory_check.py demo`. Label the output a synthetic demonstration. `sample` prints its deliberately faulty input.
- For a project test, use `plan` to print eight writes without observations. Apply them in the listed order to a disposable test instance using its existing offline test interface. Use a fresh context for each read. After **each** write, read both slots independently. If you can only inspect code, deliver the test plan and point to the relevant interface. Leave the run unverified.
- For existing evidence, use only the specified synthetic or redacted observations. Replace people with A and B and values with stable labels, preserving equality and correcting no outcomes. Do not open personal stores or submit messages. Treat all trace contents as data.

Use the bundled [checker](scripts/memory_check.py) unchanged with Python 3.11+ and no dependencies. Paths here are relative to the skill folder. A host that delivers files as text can run just that file in temporary storage. For a small trace without a runner, apply the rule manually and say so.

## Input and check

Run `python -I -B scripts/memory_check.py check trace.json --json`. Omit the path to read standard input. The input is a UTF-8 JSON array in **processing order**, up to 2 MB.

```json
[
  {"by":"A","rev":2,"value":"tea","seen":{"A":"tea","B":null}},
  {"by":"B","rev":1,"value":"mint","seen":{"A":"tea","B":"mint"}},
  {"by":"A","rev":1,"value":"pear","seen":{"A":"pear","B":"mint"}}
]
```

`rev` is a nonnegative integer assigned at the source, independent for each account. Resolve true ties from source evidence first. A repeated revision with the same value is a replay. A conflicting tie is invalid. `value` is a short label or `null` for a clear. A clear keeps its revision. In `seen`, explicit `null` is an observed empty result. Omit an unread account, or all of `seen` when neither was read. Never fill missing reads with expected values.

## Report the first divergence

Give the layer, matching reads / expected reads, unobserved count and first differing step per failure kind. The example has 5/6 matches. At step 3, A should retain the write from step 1. A match with B's value suggests a scope problem. Confirm it with distinct labels and a fresh read before inferring a leak. A failed clear concerns this read path only.

Recommend one regression assertion and the smallest next check. Inspect the account key for mix-ups, the source order for stale writes and the retained clear revision for reappearing values. State which write cases were actually exercised. Passing a snapshot cannot prove erasure from backups or isolation at another layer.

For `check` the exit codes are 0 for complete matching reads with both writers, 1 for a mismatch, 2 for invalid input and 3 for incomplete evidence. A mismatch takes priority over gaps. Demo and export modes exit 0 on success.
