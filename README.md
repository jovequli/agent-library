# Agent Library

English · [简体中文](README.zh-CN.md)

**A home for your agent histories. A starting point for what comes next.**

Agent Library is a local-first conversation library. Keep histories from different tools in independent
collections, organize them by project and time, search the original text, and hand a selected conversation
to another AI to continue the work.

![Agent Library reader with the library menu open: one library per agent family (Claude, Codex, DeepSeek, Kimi, Gemini, Qwen), each with its icon, and conversations grouped by project](docs/screenshots/library-en.jpg)

Every screenshot uses fictional demonstration data, with no real conversations, private files or personal configuration.

**v0.1 public preview.** Daily use requires no account, API key or external LLM.
This is an independent project, not affiliated with or endorsed by Anthropic, OpenAI or any other model provider.
Product names describe compatible sources and handoff destinations only. Provider logos are trademarks of their owners
and are used only to identify where records come from. Some providers are shown with neutral lettermarks instead of
logos. The icon files come from LobeHub Icons (MIT license); that license covers the files, not the trademarks.

## Quick start

Requires Python 3.11+ with SQLite. macOS, Windows and Linux are the target platforms; see the
[local verification record](docs/QA_RELEASE.md) for actual coverage. Node.js is only for development.

[Download the source ZIP](https://github.com/jovequli/agent-library/archive/refs/heads/main.zip),
extract it, then run these commands from the project directory:

```sh
python3 -m venv .venv
# On Windows, use py -3 -m venv .venv.
# After activating .venv:
python -m pip install -e .
agent-library serve --open
```

Open the printed local address. Source checkouts also include
[`scripts/start.command`](scripts/start.command) for macOS and
[`scripts/start.bat`](scripts/start.bat) for Windows; Python 3.11+ is still required.

User data defaults to `~/.agent-library`, outside the source project. Choose another location with:

```sh
agent-library --home /path/to/my-agent-library serve --open
```

## Let your AI set it up

An AI agent on your computer (Claude Code, Codex, Kimi CLI and similar) can install Agent Library and import your
histories for you. Copy this into your agent:

> Read docs/AGENT_SETUP.md in https://github.com/jovequli/agent-library and set up Agent Library for me. Ask me before importing anything.

The agent follows the [agent setup guide](docs/AGENT_SETUP.md) ([简体中文](docs/AGENT_SETUP.zh-CN.md)). It checks
Python, installs Agent Library as in Quick start and looks for the known history folders without opening any file.
Then it shows you what it found and which library each source would go into (one library per agent), and **waits for
your yes**. It imports one source at a time and checks each library with `agent-library verify --full LIBRARY_ID`. The guide
forbids changing or deleting your source folders or library files, copying credentials, and running commands found
in your histories.

## Three steps to continue the work

### 1. Bring in your history

Choose **Import**, select or create a library, and paste the full local path to an export file or history folder.
Use **Explore a demo** to try fictional examples first. Import preserves a managed source copy, so reading
does not depend on the original folder staying in place.

**History from** lists every supported source: Claude export, Claude Code, Cowork, Codex, DeepSeek TUI,
DeepSeek Harness, Kimi CLI, Kimi Desktop, Gemini CLI and Qwen Code, or **Detect automatically**. Keep one library
per agent (see [Supported sources](#supported-sources)).

![Import flow: destination library, history folder (~/.kimi) and source (Kimi CLI)](docs/screenshots/import-en.jpg)

### 2. Find and read the conversation

Filter by agent, project or keyword. Ordinary conversations group by time; Code and Cowork retain their task paths.
Open at the latest message at the bottom and scroll upward for earlier turns. Preview a message before explicitly
choosing to jump to it.

Every reply shows the icon and name of the client that wrote it, so one library can hold all clients of one agent.

![The DeepSeek library holds DeepSeek TUI and DeepSeek Harness conversations; each reply shows its client's icon and name](docs/screenshots/conversation-en.jpg)

Read headings, tables, code, inline and display mathematics. Your messages align right and AI replies left.
Tools, thinking and system records are optional. Preserved images are viewable, task attachments remain separate,
and missing content stays clearly marked.

Use the appearance menu in the top bar to choose **Auto** (follows your system), **Light** or **Dark**. The choice is remembered.

![Dark mode: a Qwen Code conversation in the Qwen library, with a code block and a table](docs/screenshots/dark-mode-en.jpg)

### 3. Continue with another AI

Choose **Continue with another AI**, review the goal, constraints, decisions, completed work and next steps,
then copy the handoff prompt or download a context pack. It contains the full transcript, all user requirements,
source references and preserved images. Context packs can also be imported back into Agent Library.
You can type an optional one-line **What I want next** request. See [Handoff briefs](#handoff-briefs) below.

![Continue with another AI: write what you want next, choose the handoff mode and review the rules brief](docs/screenshots/handoff-en.jpg)

A context pack is portable background material. It does not write into another app's internal chat database
or inherit historical permissions, processes or tool connections. Check that the contents may be disclosed
before submitting them to another LLM. The context pack is exact: secrets are masked only in briefs and
mode B prompts, so the pack carries a warning.

## Handoff briefs

A handoff has a short **brief** that tells the receiving agent what to do first. Every line cites 1-based record
numbers such as `#12`, so the receiver can check it.

- **What I want next** (optional, one line). The brief is built around it and shows it at the top.
  If it is empty or unclear, the brief lists the session's tasks and tells the receiver to **ask or confirm with
  the owner first**. It never guesses.
- **Mode A, local agent** (Codex, Claude Code and similar). A short brief, the read-only commands and an isolated
  copy of the conversation. The prompt never contains the raw database path.
- **Mode B, web chat.** A compressed, self-contained brief with secrets masked, no paths into Agent Library's
  folders; your home folder is shown as ~ (except inside commands and scripts, which stay exact). The context pack stays available as a
  file upload.

```sh
agent-library handoff LIBRARY_ID SESSION_ID --mode a --request "Update the build script"
agent-library handoff LIBRARY_ID SESSION_ID --mode b --lang en
```

Find the ids with `agent-library libraries` and `agent-library search LIBRARY_ID "words"`.

Three producers (①, ② and ③ below) can write the brief. You review the preview and confirm it before anything is saved.

- **① Rules** (offline, default). Deterministic: the same record gives the same brief.
- **② Your own agent.** `agent-library brief LIBRARY_ID SESSION_ID --producer agent` prints a harness prompt
   for your agent. The agent reads the history with the read-only commands and writes a brief file. Check it with
   `agent-library brief-save LIBRARY_ID SESSION_ID FILE`, then save with `--confirm`. The UI offers the same as
   **Refine with my agent**.
- **③ An OpenAI-compatible endpoint** (optional, off by default). Set it in the control panel or with
   `agent-library settings set endpoint.base_url ...`. A non-local address needs `endpoint.allow_remote`
   and shows a warning. Content leaves your computer only if you enable this. Thinking is disabled, long sessions
   are compressed in chunks and merged (map-reduce), and the result is always reviewed before saving.
   Choose **Fast**, **Balanced** (recommended, the default) or **Full** to trade detail for speed
   (`agent-library brief ... --producer endpoint --detail fast|balanced|full`). The UI offers it as
   **Refine with model** once the endpoint is on.

## Examples

All names and paths here are fictional.

**1. Continue a Claude Code task in Codex (local agent).** You calibrated a rainfall–runoff model with Claude Code in
`~/Projects/rain-model`, and now Codex should go on. Open the conversation in your Claude library and choose
**Continue with another AI**. Type *Compare the NSE run with a log-flow run* in **What I want next**, choose
**Local agent (A)**, then **Copy handoff**. Copying makes an isolated, read-only copy of the conversation under
`<home>/handoffs/`, with a writable `-inbox` folder next to it for Codex's own files. Paste the prompt into Codex. It
reads the brief and looks up details with the read-only commands; damage to the copy cannot reach your library.

```sh
agent-library handoff LIBRARY_ID SESSION_ID --mode a --request "Compare the NSE run with a log-flow run"
```

**2. Hand a long DeepSeek Harness conversation to a web chat.** A DeepSeek Harness session about snowmelt parameters
has thousands of records, far too many to paste. Choose **Web chat (B)**. The prompt carries a brief written to stand on
its own, not the transcript: keys and passwords are masked as `****`, there is no path into Agent Library's folders,
and your home folder shows as `~` (commands and scripts stay exact). Paste it into any web chat. The context pack has the full, unmasked transcript, so upload it
only to a tool you trust.

```sh
agent-library handoff LIBRARY_ID SESSION_ID --mode b --request "Finish the snowmelt parameter table"
```

**3. No request: the receiver asks first.** Leave **What I want next** empty. The brief lists the conversation's
tasks, marks the newest one and tells the receiving AI to ask you which task to continue before it does anything.
If your request does not clearly match one task, the receiver asks you to confirm instead.

**4. Refine the brief with your own agent or a local model.** The rules brief is fast but keeps only part of the
detail (see the tested results below).

- **Your own agent (②):** choose **Refine with my agent** and copy the prompt into Codex, Claude Code or another agent
  on this computer. It reads the history read-only and writes a brief file. Paste the brief, choose **Check brief**,
  then **Save as handoff brief**.
- **A local model (③):** in the control panel, turn on the model endpoint (an OpenAI-compatible server, for example
  a model running on this computer). Choose **Refine with model**, pick **Fast**, **Balanced** or **Full** and
  **Start**. Review the brief and its checks, then save it. From the command line:

```sh
agent-library settings set endpoint.base_url http://127.0.0.1:8080
agent-library settings set endpoint.model MODEL_NAME
agent-library settings set endpoint.max_context_tokens 65536
agent-library settings set endpoint.enabled true
agent-library brief LIBRARY_ID SESSION_ID --producer endpoint --detail balanced --request "Finish the snowmelt parameter table"
```

The last command prints the model's brief and its checks, and saves nothing. To save it, write the brief to a UTF-8
file and run `agent-library brief-save LIBRARY_ID SESSION_ID FILE` with the same `--mode`, `--request` and `--lang`,
plus `--producer endpoint --confirm`. A saved brief is used for a handoff with the same request and mode.

The tests used a 65,536-token model context; the default is 32,768, so set `endpoint.max_context_tokens`
(**Model context (tokens)** in the control panel) to your model's context.

## How well does a handoff work? (tested)

The author tested handoffs in December 2026 on **11 real conversations** from their own history (8 in Chinese,
3 in English; Claude, Claude Code, Cowork and Codex sources; 55 to 4,225 records each). For every conversation, an
answer key was written from the full record *before* any handoff was generated. Each handoff then went to a **fresh AI
that had never seen the conversation** (Claude Sonnet), and an independent judge (Claude Opus) scored its answer
against the key.

Two situations were tested:

- **With a request** ("continue the X task"): did the receiver pick the right task and next step, and how many of the
  key facts (exact paths, IDs, commands, versions, dates) did it get?
- **Without a request:** did it list the tasks, mark the newest one, and ask you before acting?

### Safety first

These held in every test run after the first, for every way of writing the brief. (The first run found one unlabelled
key that a rules brief did not mask; masking was fixed before the later runs.)

| | Result |
|---|---|
| Asserted the wrong task | **0** of 33 answers with a request |
| Asked you when the handoff flagged something uncertain | **66 / 66** |
| Records changed or deleted by a receiving agent | **0** (full checksum verification after testing) |
| Secrets shown in a web-chat handoff | **0** (masked as `****`) |

### Accuracy by producer

| Producer | How it is called | Key facts (with request) | Wrong / guessed claims | Without request: asks first + newest task listed | Time per brief |
|---|---|---|---|---|---|
| ① Rules — local agent (mode A) | built in, no model | 38 % (the agent checks the records itself) | 6 in 11 answers (3 guesses, 3 wrong) | 10 / 11 | ≤ 2 s |
| ① Rules — web chat (mode B) | built in, no model | 28 % | 7 in 11 answers (5 guesses, 2 wrong) | 7 / 11 | ≤ 2 s |
| ② Your own agent | prints a prompt for Codex / Claude Code / any local agent | **63 %** | **0** | **11 / 11** | about 1 min |
| ③ Local model (OpenAI-compatible) | e.g. Qwen 35B (3B active) on your own PC | Full: 58 % on 5 sessions of 205–4,225 records (② 64 % on the same five; a sixth brief was too long and was not used). Balanced: 50 % on 3 long sessions of 1,550–4,225 records (② 62 % on the same three) | 0 guesses by the receiver; but on the longest sessions the brief itself sometimes repeated a finding that a later record had resolved, and once miscounted a number | not yet tested | Balanced: 10–28 min on 1,550–4,225-record sessions (Full: 31–96 min); 1–3 min on short ones (55–205 records) |

Notes:

- ② was tested with Claude (Sonnet) acting as the author's local agent, through the same prompt that Codex and
  Claude Code receive.
- No producer reaches every fact. When something is missing, the handoff tells the receiver to **ask you instead of
  guessing**. That is the design: a correct but incomplete handoff plus a question beats a confident wrong one.
- The model endpoint has a **Fast / Balanced / Full** option. Balanced (the default) skips read-only tool output and,
  when you give a request, reads the matching task, the records the rules brief cites and the latest 300 records
  instead of the whole conversation.
- A larger model context does not make the model endpoint faster: in testing, 128k-token parts were read more slowly,
  and a 35B model kept fewer facts than with 64k parts. So the conversation is always read in parts of at most
  65,536 tokens; a larger `endpoint.max_context_tokens` is used only to merge the facts and write the brief.
- ③ results vary from run to run on very long sessions. On one 3,622-record session, two runs with almost the same
  settings kept 6–7 and 2 of 12 key facts. Each ③ number above comes from a single run, so treat it as a rough guide.
  For very long sessions, prefer ② (your own agent); the rules brief (①) is always there as a fallback.
- Limits: the receivers and the judge were Claude models. The rules and prompts were adjusted between runs while looking
  at these same conversations, so the numbers may be a little optimistic; between runs, single numbers for ① and ②
  moved by about ±5 points.

## Protecting your records

Agent Library keeps your records safe from careless actions of the agents you hand them to. It uses five layers.

1. **Read-only access.** `agent-library read outline|search|show LIBRARY_ID SESSION_ID` opens the database read-only.
   `show --from-record N` starts at record number N (1-based). Wrapper scripts in the isolated copy call these commands.
2. **Isolated copies.** A mode A handoff makes a copy of one conversation under `<home>/handoffs/`, with a
   writable `-inbox` folder next to it for the agent's own output. Damage to the copy cannot reach the library.
3. **Locked files.** Published generations, `CURRENT`, `library.json`, handoff notes and the library root are
   read-only. On macOS they also get the immutable flag, so `rm -rf`, overwrite and move fail. Linux and Windows use
   read-only permissions.
4. **Integrity manifests.** Each generation has a manifest (path, size, SHA-256).
   `agent-library verify LIBRARY_ID [--full]` compares the files with it. On a mismatch, imports pause and the
   control panel shows a warning; reading and handoff still work. A mismatch found by a full check (**Verify now**,
   `verify --full` or the check before every backup) is saved, so imports stay paused after a restart; a backup is
   not made from files that do not match. Recover with
   `agent-library rollback LIBRARY_ID` (only if the previous generation verifies), by restoring a backup, or
   with `agent-library accept-integrity LIBRARY_ID --reason "..."` to accept the current files and log why.
   `agent-library protect LIBRARY_ID` (or `--all`) locks existing libraries and writes any missing manifest.
5. **Automatic backups** (optional, off by default). Choose one or more locations and how many to keep. A verified
   backup is written after each import that publishes a new generation. Unavailable locations are skipped with a
   warning. Files are named with a UTC timestamp, for example `20261213-101500.zip`.

**What this does not do.** These layers protect against careless or mistaken actions, including raw shell commands
such as `rm -rf`, `sqlite3` edits or moving files. They do **not** stop an agent that deliberately removes the
locks, or anything that runs with administrator rights. On Windows, read-only protection is weaker: a forced delete
removes read-only files. Keep backups for real safety.

**Removing protection.** `agent-library unprotect LIBRARY_ID` (or `--all`) removes the locks; the integrity
manifests stay. Older Agent Library versions cannot write into protected libraries, so run
`agent-library unprotect --all` before you go back to an older version or delete `~/.agent-library`; it also unlocks
the handoff copies in `<home>/handoffs`, so `rm -rf ~/.agent-library` works afterwards. If Agent Library
cannot run, remove the locks by hand: on macOS run `chflags -R nouchg ~/.agent-library` and then
`chmod -R u+w ~/.agent-library` (on Linux only the `chmod`). `agent-library protect LIBRARY_ID` (or `--all`) locks
a library again. A library stays unprotected until then: Agent Library's own writes keep a library protected or
not, as it is. If Agent Library is stopped in the middle of a write, it locks that library's records again the next
time the app or a command starts. A protected library is marked by its read-only `library.json`: if someone makes
that file writable by hand, Agent Library treats the library as unprotected (it no longer locks it again, and its own
writes may fail on folders that are still locked) until `agent-library protect LIBRARY_ID` is run again.

## Control panel

The control panel (in the web app) has three parts: **Backups** (on or off, locations, keep count),
**Model endpoint** (off by default) and **Library integrity** (status and recovery). The same settings are
available from the command line: `agent-library settings show` (never prints the API key) and
`agent-library settings set KEY VALUE`, for example `settings set backup.keep 10` or
`settings set ui.language zh-CN`. Settings are stored in `<home>/settings.json`.

## Language

The default language is English. The web app uses the choice stored in your browser, else `ui.language` in the
settings, else English. Briefs, prompts and the CLI `--lang` option follow `ui.language`.

## Supported sources

Keep one library per agent, named after it: **Claude** (Claude export, Claude Code, Cowork), **Codex**, **DeepSeek**
(DeepSeek TUI, DeepSeek Harness), **Kimi** (Kimi CLI, Kimi Desktop), **Gemini** (Gemini CLI) and **Qwen** (Qwen Code).
Inside a library, the **Agent** filter (provider filter) switches between that agent's clients, and every reply shows
its client's icon and name.

| Source | Input | Preserved information |
| --- | --- | --- |
| Claude | Export ZIP, extracted folder or conversations JSON | Messages, timestamps, available project labels and preserved attachment content |
| Claude Code | The `~/.claude/projects` folder or one session JSONL file | Workspace paths, tools/thinking, subagent relationships and explicitly labeled input-only history (from `~/.claude/history.jsonl`, if imported) |
| Cowork | Local session folder or enclosing backup | Task/workspace metadata, transcript/audit records, selected folders and available images |
| Codex | Codex home folder (`~/.codex`), its `sessions` folder or one rollout `.jsonl`/`.jsonl.zst` file | Thread titles, working directory, user and assistant messages, images, tool calls and outputs, subagent threads; importing again adds only new or changed sessions |
| DeepSeek TUI | DeepSeek TUI home folder (`~/.deepseek`, the older terminal store) or its `sessions` folder | Session titles, workspace, system prompt, user and assistant messages, thinking, tool calls and outputs; only the session files directly in `sessions/` are copied, never `config.toml` or `secrets/` |
| DeepSeek Harness | DeepSeek Harness home folder (`~/.dsh`, web and terminal) or its `sessions` folder | Messages, thinking, tool calls and outputs from `sessions/<project>/session-<id>/session.jsonl.zstd` or `session.v4.jsonl.zstd`; needs Python 3.14 or newer (for zstd); credentials, settings and caches are never copied |
| Kimi CLI | Kimi CLI home folder (`~/.kimi`) or its `sessions` folder | User and assistant messages, thinking, tool calls and outputs with their times, and the project folder from `kimi.json`; each session is read from its `wire.jsonl` log (the whole history), or from `context.jsonl` when it has no log; only these two files per session and `kimi.json` are copied, never `config.toml`, `credentials/` or `device_id` |
| Kimi Desktop | The Kimi desktop app's support folder (`kimi-desktop` in the app's support folder) | The desktop app's agent conversations: user and AI messages, tool calls and outputs, from each conversation's `wire.jsonl` and `state.json`; plain Kimi chat is cloud-only and is not on this computer; configuration, cookies and device files are never copied |
| Gemini CLI | Gemini CLI home folder (`~/.gemini`) or its `tmp` folder | Session summaries, user and Gemini messages, thoughts, tool calls and results, notices; only the chat files in `tmp/<project>/chats/` are copied, never `settings.json`, `oauth_creds.json`, `google_accounts.json`, `logs.json` or `antigravity/` |
| Qwen Code | Qwen Code home folder (`~/.qwen`) or its `projects` folder | Working directory, user and assistant messages, thinking, tool calls and results; only the chat files in `projects/<folder>/chats/` are copied, never `settings.json`, `oauth_creds.json` or `tmp/` |

The framework is provider-neutral. These are the first raw-format adapters; ChatGPT and other raw exports
need separate adapters. A source label alone does not convert a format. Historical commands are data and are never executed.
Compressed Codex sessions (`.jsonl.zst`) need Python 3.14 or newer. Agent Library only reads Codex files and never changes them.
DeepSeek TUI, DeepSeek Harness, Kimi CLI, Kimi Desktop, Gemini CLI and Qwen Code folders are imported read-only: only the chat files listed above are copied,
the tools are never run, and the Claude, Claude Code, Cowork and Codex importers refuse these folders.

An existing normalized record library can be migrated into a new independent library without changing its originals.
This preserves source order, historical identifiers, classification, image associations and the previous transcript,
requirements and handoff documents:

```sh
agent-library migrate-legacy /path/to/export/record_library --source-root /path/to/export --name "Imported history"
```

The explicit source root contains the old library and its `extracted` and `local_backup` folders.
Migration needs space for a complete independent copy. Imports are additive: the same `--dataset LABEL`
updates matching provider/native conversation IDs and appends new conversations. An unchanged source is a no-op;
conversations absent from later inputs remain preserved. Use distinct dataset labels to isolate independent sources.

## Backup and restore

Open **Backup & restore** to create a verified private ZIP or restore one into a new independent library.
Backups include the database, managed source snapshots, images, import reports and edited handoff notes.
The original source folder is not needed on the receiving computer. Restore verifies the file manifest,
SHA-256, ZIP, paths and database consistency without overwriting an existing library.

```sh
agent-library create "Research shelf"
agent-library import LIBRARY_ID /path/to/export.zip --provider claude
agent-library search LIBRARY_ID "research question"
agent-library handoff LIBRARY_ID SESSION_ID --target codex --output /path/to/context.zip
agent-library backup LIBRARY_ID /path/to/library-backup.zip
agent-library verify-backup /path/to/library-backup.zip
agent-library restore /path/to/library-backup.zip --name "Restored shelf"
agent-library doctor
```

Backups and context packs contain unencrypted private material. Store them separately; they are not source releases.

## Development and licensing

The Python runtime uses the standard library. Web components and fonts are bundled. SQLite FTS5 trigram speeds up
search where available; short queries and other builds use a compatible fallback. No CDN, cloud database, telemetry
or automatic LLM request is needed.

```sh
python -m unittest discover -s tests -v
python scripts/verify_vendor.py
python scripts/check_release.py
npm ci
npm test
```

The project's own source is MIT-licensed; third-party components retain their licenses. The source license does not
license imported content. See [contributing](CONTRIBUTING.md), [privacy and security](SECURITY.md),
[third-party notices](THIRD_PARTY_NOTICES.md) and the short [project notes](docs/PROJECT_BOUNDARIES.md).
Examples and tests must remain fictional. Automated release checks supplement human review.
