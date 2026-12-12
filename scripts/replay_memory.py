"""Replay six synthetic messages in an isolated Orby database, without the bridge."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import companion_memory as memory


# Processing order deliberately differs from message time.
MESSAGES = (
    (1, "a", "记住，我的饮料是红茶"),
    (1, "b", "记住，我的饮料是柠檬水"),
    (3, "a", "更正，我的饮料改成桂花茶"),
    (2, "a", "记住，我的饮料是绿茶"),
    (4, "a", "记错了，我现在不喜欢桂花茶"),
    (5, "a", "记住，我的饮料是茉莉茶"),
)
ROLES = {"a": "master", "b": "xi"}


def replay():
    result = []
    with TemporaryDirectory(prefix="orby-demo-") as folder, memory.database(Path(folder)) as db:
        for n, (day, person, text) in enumerate(MESSAGES, 1):
            request = {
                "project": "demo", "account": person, "user_id": person, "session_key": "demo:" + person,
                "message_id": str(n), "at": f"2026-10-{day:02d}T08:00:00+08:00", "text": text,
            }
            memory.ingest(db, request, ROLES[person])
            values = {}
            for subject, value in db.execute("SELECT subject, value FROM facts WHERE active=1 AND key='饮料'"):
                if subject in values:
                    raise ValueError("Expected one active preference per speaker")
                values[subject] = value
            result.append(dict(day=day, speaker=person, message=text,
                               a=values.get(ROLES["a"]), b=values.get(ROLES["b"])))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Export the six synthetic states as JSON")
    args = parser.parse_args()
    rows = replay()
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    else:
        for n, row in enumerate(rows, 1):
            print(f"{n}. 第 {row['day']} 天 · {row['speaker'].upper()} 说“{row['message']}”")
            print(f"   当前饮料偏好    A {row['a'] or '未设置'}    B {row['b'] or '未设置'}")


if __name__ == "__main__":
    main()
