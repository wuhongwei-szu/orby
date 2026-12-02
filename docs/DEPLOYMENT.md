# Deployment

## Prerequisites

- Windows 10/11
- Python 3.11+
- Node.js 22+
- cc-connect 1.5.x (`npm install -g cc-connect@1.5.0`)
- Codex CLI (desktop MSIX or `npm install -g @openai/codex`)
- Two WeChat ilink bots
- An OpenAI API key

## 1. Work directory

Create a private work directory, for example `C:\ai-companion`, and clone or
copy this repository there. The repository is the public code; your private
runtime files live beside it (or in a separate clone).

## 2. cc-connect configuration

Copy `config/config.example.toml` to `%USERPROFILE%\.cc-connect\config.toml`.
Fill in:

- `work_dir` and `codex_home`
- `api_key` via `${OPENAI_API_KEY}`
- Two `[[projects.platforms]]` blocks with your bot tokens, account IDs, and
  `allow_from` openids
- Proxy settings if needed

Never commit the filled file.

## 3. Bot configuration

Copy `config/bot.config.example.json` to `config/bot.config.json` (gitignored)
and fill in:

- `work_dir`, `cc_data_dir`, `cc_config_file`
- `session_file` (find it under `%USERPROFILE%\.cc-connect\sessions\`; its name
  includes the work-dir hash)
- `master_session_id` / `xi_session_id` (normally `s1` / `s2`)
- `master_account_id` / `xi_account_id` (distinct stable bot accounts; list order is not identity)
- `bot_name` and labels

Do **not** put tokens or openids in this file. `common.py` reads them at
runtime from cc-connect's configuration and session file.

## 4. Prompts

Render `prompts/PERSONA.template.md` and `prompts/AGENTS.template.md` into
`PERSONA.md` and `AGENTS.md` in the work directory. Replace all `{{...}}`
placeholders.

## 5. Codex CLI on PATH

If `codex` is on PATH (npm CLI), no wrapper is needed. If you use the Windows
MSIX desktop build, its directory cannot be enumerated by `exec.LookPath`:

1. Build the small forwarder:

   ```bash
   gcc -O2 -o C:\ai-companion\bin\codex.exe deploy\codex_wrapper.c
   ```

2. Put `C:\ai-companion\bin` on PATH and set `CC_CODEX_REAL` to the real
   `codex.exe` path. The `deploy/start_cc.example.bat` template does both.

## 6. Startup and tasks

Copy `deploy/start_cc.example.bat` to `%USERPROFILE%\.cc-connect\start_cc.bat`
and adjust `BOT_ROOT`. Copy `deploy/start_cc_hidden.example.vbs` beside it.

Install the watchdog and daily backup:

```powershell
powershell -ExecutionPolicy Bypass -File tools\setup_tasks.ps1 -BotRoot C:\ai-companion
```

The watchdog runs every 5 minutes; the launcher itself skips when cc-connect
is already running. Backup runs daily at 04:17: Monday–Saturday produces a
light `cc-weixin-daily-*.zip` (memory/tools/config/sessions + sticker metadata),
and Sunday produces a full `cc-weixin-full-*.zip` with assets, the bridge
binary and maintenance sources. The default per destination is up to seven
light archives and one full archive. Older `cc-weixin-backup-*.zip` files
share the full-archive limit. A full backup is rotated only after its
replacement passes a content comparison against the staged files.
`VERSIONS.txt` records the SHA-256 of the bridge and the version from a
release manifest with the same digest. A full backup hashes the executable
in its staging directory, so its recorded identity follows the archived bytes.

Use `backup.ps1 -Full` for a manual full backup. `-DailyKeepCount` and
`-FullKeepCount` set the caps. The existing age limits still apply.
`-NoPrune` explicitly preserves earlier archives. Keep versioned source
and release manifests in Git. Use a temporary rollback executable during
an upgrade and retire it once the new deployment and its full archive are
verified. The backup tool omits retired `cc-connect.before.exe` and
`cc-connect.previous.exe` files from the maintenance tree, and dated
script and JSON rollback copies at the top of the tools and memory directories.

### Maintained WeChat receiver

The existing `deploy/cc-connect-weixin-chat-burst.patch` contains the
receiver changes and their Go regression tests. Apply it once to the
maintained cc-connect v1.5.0 source with material intake and silent idle
reset in place. Starting from that base, run `git apply --ignore-space-change --check <patch>`,
then `git apply --ignore-space-change <patch>` and `go test ./platform/weixin`.
Use the resulting bridge binary for deployment. The application configuration
is shared with the stock npm setup.

Each account has its own opaque `get_updates.buf` and one overwritten
`.bak` mirror. A NUL-damaged primary is restored from the mirror. With
both copies unusable the receiver requests an initial cursor, preserving
the account binding. It reuses the HTTP transport and retries gateway
errors with backoff. Either `ret` or `errcode` can indicate a rejected
poll. See [Tencent's WeChat protocol](https://github.com/Tencent/openclaw-weixin/blob/main/docs/protocol_zh_CN.md).

## 7. Verify

```bash
python -X utf8 tools\healthcheck.py
```

Send a WeChat message to each bot. The first message from the second bot is
required before proactive messages to that user can work (WeChat ilink
`context_token` requirement).

## 8. Updating the public repository

Use the sync script from the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\sync_to_github.ps1 `
  -Source C:\ai-companion -Repo . -Message "Update companion tools"
```

It copies only the reusable tools, runs the secret scan, then commits and
pushes. Never copy `config/bot.config.json`, `memory/`, logs, sessions, or
backups into the public repository.
