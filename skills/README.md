# Orby Chat Checks

A user clears a preference, then an old update arrives. A reminder times out, then two receipts appear. **What can you actually prove from the trace?**

[Try both incidents in your browser](https://wuhongwei-szu.github.io/wuhongwei-szu/orby-checks/) · [Use free on Agensi](https://www.agensi.io/skills/orby-chat-memory-and-reminder-checks) · [Download the ZIPs](https://github.com/wuhongwei-szu/orby/releases/tag/chat-checks-v1.0.0) · [中文说明](#中文说明)

[![Orby Chat Checks — a late update restores a cleared preference. Watch the two checks in 43 seconds.](https://wuhongwei-szu.github.io/wuhongwei-szu/orby-checks/preview.png)](https://wuhongwei-szu.github.io/wuhongwei-szu/orby-checks/#watch)

These two offline Agent Skills came out of building a self-hosted WeChat assistant. Each works independently with Python 3.11+ and its standard library. You can use them with your own bot without installing Orby or connecting an account.

[Watch the 43-second walkthrough](https://wuhongwei-szu.github.io/wuhongwei-szu/orby-checks/#watch) · [Creator profile and total uses](https://www.agensi.io/creators/hongwei-wu)

Agensi counts [uses by other people through their agents](https://www.agensi.io/docs/creator-dashboard). The profile totals cover all of my listings. A person can use a skill more than once.

## Try a check

Run this from the project where you want the skills. Keep the names to select just the two standalone checks.

```sh
npx skills add wuhongwei-szu/orby --skill chat-memory-check reminder-retry-check
```

Or open one of the folders below and run its script from this repository. The demos contain deliberate failures. Neither script opens a chat database, contacts a service or sends anything.

### [Chat Memory Check](chat-memory-check/SKILL.md)

> Check these two accounts after each write. Which old preference came back, and which read did we miss?

```sh
python -I -B skills/chat-memory-check/scripts/memory_check.py demo
```

| Step | What went wrong in the synthetic run | Where to look |
| --- | --- | --- |
| 2 | A reads B’s lemon preference. | Check the account key and read cache. |
| 4 | An older write replaces A’s correction. | Compare the original revisions in arrival order. |
| 6 | Mint reappears after a clear. | Check whether clearing kept the last revision. |

Run `plan` to get eight writes without any observations. Read both accounts after each write in your test environment. Leave missing reads out. Use `null` for a slot you read and found empty. [The regression suite](../tests/test_chat_skills.py) also feeds this checker the actual stored values from [Orby’s separate six-message replay](../scripts/replay_memory.py).

### [Reminder Retry Check](reminder-retry-check/SKILL.md)

> Did our reminder go out twice? Reconcile the planned batches with these redacted callbacks, without resending anything.

```sh
python -I -B skills/reminder-retry-check/scripts/retry_check.py demo
```

The example has five planned groups. Three have an acceptance, one is unresolved and one is missing. Row 2 repeats a callback. Row 6 begins a second attempt while the first is still uncertain. Row 7 reveals a second provider receipt. A device delivery remains unverified.

## Use a trace of your own

Each script accepts `sample` to print its synthetic JSON. The linked skill files define the fields and show minimal examples. Use stable aliases and omit private message bodies. Run from the repository root or substitute the script path from your installation.

```sh
python -I -B skills/chat-memory-check/scripts/memory_check.py check memory.json --json
python -I -B skills/reminder-retry-check/scripts/retry_check.py check reminders.json --json
```

For `check`, exit 0 means the observed cases passed, 1 means a finding, 2 means invalid input and 3 means incomplete evidence. When a finding and a gap coexist, the report shows both and exits 1. Demo and export commands return 0 when they run successfully.

## 中文说明

[看中文字幕演示](https://wuhongwei-szu.github.io/wuhongwei-szu/orby-checks/?lang=zh#watch) · [在 Agensi 免费使用](https://www.agensi.io/skills/orby-chat-memory-and-reminder-checks) · [创作者主页与累计使用次数](https://www.agensi.io/creators/hongwei-wu)

[打开交互演示](https://wuhongwei-szu.github.io/wuhongwei-szu/orby-checks/?lang=zh) 看旧偏好怎样重新出现，或者切到提醒页，区分重复回调和真正的第二次发送尝试。页面使用合成样例，直接在浏览器里切换对照，不用上传聊天记录。

- **查记忆串号**时，按处理顺序提供每次写入的来源版本，以及写入后 A、B 各自读到了什么。明确读到空值填 `null`，没读到就省略。
- **查重复提醒**时，先列出应发的批次，再按发生顺序给出尝试和回执。同一个发送请求的迟到回执沿用原尝试编号。服务商受理和用户收到是两件事。

两个工具各自只需要一个 Python 文件。上面的 `demo` 命令能离线复现故意设计的错误。它们不会访问你的微信或执行重发。

[MIT license](../LICENSE) · To rebuild all three archives, run `python -B scripts/package_chat_skills.py artifacts/chat-checks` with an empty destination.
