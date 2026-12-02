#!/usr/bin/env python3
"""Retrieve current facts, dated conversation evidence, or the current speaker's last turns."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys

import companion_memory as memory

CHANNEL = {"master": "s1", "xi": "s2"}
HEADER = re.compile(r"^## (?:(\d{4}-\d{2}-\d{2}) )?(\d{2}:\d{2}(?::\d{2})?) "
                    r"(?:\[(user|assistant)\]|(user|assistant))[^\n]*\n", re.M)
GENERATED = "[会话生成记录，送达未核实]"


def _paths(root, kind, who):
    base = Path(root) / "memory"
    channel = CHANNEL[who]
    yield from sorted((base / "archive").glob("????-??/" + kind + "/" + channel + "/*.md"))
    yield from sorted((base / kind / channel).glob("*.md"))


def _raw(root, who):
    # Some rotations retain an identical event in both trees. Preserve repeated bubbles
    # within one file, and take the larger multiplicity across physical copies.
    seen = Counter()
    for path in _paths(root, "raw", who):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        headers = list(HEADER.finditer(text))
        counts = Counter()
        for index, match in enumerate(headers):
            end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
            body = text[match.end():end].strip()
            if not body or body.upper() == "NO_REPLY" or memory.SECRET.search(body):
                continue
            date, hour, role, old_role = match.groups()
            at = (date or path.stem) + " " + hour
            role = role or old_role
            generated = role == "assistant" and body.startswith(GENERATED)
            key = at, role, body
            counts[key] += 1
            if counts[key] <= seen[key]:
                continue
            yield {"kind": "generated_reply" if generated else "conversation_history",
                   "subject": who, "role": role, "at": at, "text": body.removeprefix(GENERATED).strip() if generated else body,
                   "path": path.relative_to(root).as_posix()}
        seen |= counts


def recent(viewer, root=memory.ROOT, limit=6, role=None):
    if viewer not in CHANNEL:
        raise memory.MemoryError("identity_unproven")
    records = [r for r in _raw(root, viewer) if r["kind"] != "generated_reply" and (role is None or r["role"] == role)]
    # The inbound bridge commits immediately. The raw transcript capture runs later.
    if role != "assistant":
        with memory.database(root) as db:
            inbound = db.execute("""SELECT at,text FROM sources WHERE speaker=? AND origin='weixin_message'
                                    ORDER BY rowid DESC LIMIT ?""", (viewer, limit + 12)).fetchall()
        overlap = Counter((r["at"][:16], r["text"]) for r in records if r["role"] == "user")
        for row in reversed(inbound):
            at = row["at"].replace("T", " ")[:19]
            text = row["text"].strip()
            key = at[:16], text
            if overlap[key]:
                overlap[key] -= 1
            elif text and not memory.SECRET.search(text):
                records.append({"kind":"conversation_history","subject":viewer,"role":"user","at":at,"text":text})
    records.sort(key=lambda r: r["at"])
    return [dict(r, text=r["text"][:600]) for r in records[-limit:]]


def _notes(root, who):
    for path in _paths(root, "notes", who):
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if line.strip() and not line.lstrip().startswith(("#", ">")):
                yield {"kind":"legacy_note","subject":who,"path":path.relative_to(root).as_posix(),"text":line.strip()}
    doc = root / "memory/MEMORY.md"
    if doc.is_file():
        section = None
        for line in doc.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            if line.startswith("## "):
                title = line[3:].strip()
                section = "xi" if title.startswith("小主人") else "master" if title.startswith("主人") else None
            elif section == who and line.strip() and not line.lstrip().startswith(("#", ">")):
                yield {"kind":"legacy_note","subject":who,"path":"memory/MEMORY.md","text":line.strip()}


def legacy(query, viewer, root=memory.ROOT, limit=4, person=None):
    root = Path(root)
    subjects = memory.history_subjects(viewer, query, person)
    with memory.database(root) as db:
        obsolete = {who: set() for who in CHANNEL}
        for row in db.execute("SELECT subject,value FROM facts WHERE active=0"):
            for who in (CHANNEL if row["subject"] == "shared" else [row["subject"]]):
                if who in obsolete and row["value"]:
                    obsolete[who].add(row["value"])
        hidden = {r[0] for r in db.execute("""SELECT text FROM sources s WHERE s.speaker!=? AND
                         (s.restricted OR EXISTS(SELECT 1 FROM facts f WHERE f.source=s.id AND f.restricted))""",(viewer,))}
        hidden.update(r[0] for r in db.execute("""SELECT f.value FROM facts f JOIN sources s ON f.source=s.id
                         WHERE s.speaker!=? AND (s.restricted OR EXISTS(
                         SELECT 1 FROM facts h WHERE h.source=s.id AND h.restricted))""",(viewer,)))
    found = []
    for who in subjects:
        # A cross-person request can retrieve their attributed words, not the assistant's private notes about them.
        entries = list(_raw(root, who))
        if who == viewer:
            entries.extend(_notes(root, who))
        for record in entries:
            body = record["text"]
            if memory.SECRET.search(body) or any(v in body for v in obsolete[who]):
                continue
            if who != viewer and (record.get("role") != "user" or memory.PRIVATE.search(body)
                                  or any(v and (v in body or body in v) for v in hidden)):
                continue
            relevance = memory.score(body, query)
            if relevance > 1:
                found.append((relevance, record.get("role") == "user", record.get("at", ""), record))
    found.sort(key=lambda r:r[:3], reverse=True)
    results = []
    for _, _, _, record in found[:limit]:
        body = record["text"]
        matches = [body.casefold().find(t.casefold()) for t in query.split() if t]
        start = max(0, min((i for i in matches if i >= 0), default=0) - 65)
        results.append(dict(record, kind="legacy_evidence_not_current_fact", evidence_kind=record["kind"],
                            text=body[start:start + 360]))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description="按当前微信身份检索记忆与本人的近期对话")
    parser.add_argument("query", nargs="?")
    parser.add_argument("--recent", action="store_true")
    parser.add_argument("--role", choices=["user","assistant"])
    parser.add_argument("--person", choices=CHANNEL)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--max-chars", type=int, default=3000)
    args = parser.parse_args(argv)
    if bool(args.query and args.query.strip()) == args.recent or (args.role and not args.recent) or (args.recent and args.person):
        parser.error("请给关键词，或用 --recent [--role user|assistant] 查本会话。")
    try:
        who = memory.env_caller(memory.config())
        limit = max(1,min(args.limit,20))
        if args.recent:
            entries = recent(who, limit=limit, role=args.role)
        else:
            recalled = memory.search(args.query, viewer=who, limit=limit, person=args.person)
            entries = [item for item in recalled if memory.score(
                " ".join(item.get(k,"") for k in ("key","value","text")), args.query) > 0]
            evidence = legacy(args.query, who, limit=limit, person=args.person)
            # Source-backed hits must survive the output budget even when the bridge has many unrelated core facts.
            entries = ([entries[0]] if entries else []) + evidence + entries[1:]
        while len(entries)>1 and len(json.dumps(entries,ensure_ascii=False))>max(500,args.max_chars):
            entries.pop(0 if args.recent else -1)
        print(json.dumps(entries,ensure_ascii=False) if entries else "没有找到相关记忆。")
        return 0 if entries else 2
    except (OSError, ValueError, memory.MemoryError, memory.sqlite3.Error):
        print("当前会话身份或记忆暂不可用。",file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8",errors="replace")
    raise SystemExit(main())
