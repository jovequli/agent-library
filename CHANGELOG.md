# Changelog

## 0.2.0 — handoff briefs and more agent sources (2026-12-15)

- Codex session import: read-only, incremental re-import of new or changed
  sessions, and subagent threads.
- DeepSeek TUI (`~/.deepseek`), DeepSeek Harness (`~/.dsh`; zstd needs Python 3.14), Kimi CLI,
  Kimi Desktop, Gemini CLI and Qwen Code import: read-only, copies only their chat files (never
  configuration or credential files), keeps file order, and is listed in the import dialog. One
  library per agent; the provider filter lists that library's clients and switches between them.
  The Claude, Claude Code, Cowork and Codex importers refuse these tools' folders.
- Library updates share unchanged files between versions.
- Each library keeps its current and previous version.
- Five protection layers for records: read-only access, isolated copies, locked files,
  integrity manifests and optional automatic backups. The threat model is careless or mistaken
  agent actions; deliberate lock removal and administrator actions are out of scope.
- Integrity commands: `verify [--full]`, `rollback`, `accept-integrity --reason`, `protect LIBRARY|--all`,
  `unprotect LIBRARY|--all`. Imports pause when a library does not match its manifest. Older versions cannot
  write into protected libraries; run `unprotect --all` before going back to one.
- Read-only `read outline|search|show|export` commands and locked, isolated handoff copies
  under `<home>/handoffs/` with a writable inbox.
- Handoff briefs with an optional "What I want next" request, 1-based record numbers, mode A (local
  agent) and mode B (web chat, masked). Secrets are masked in briefs and mode B prompts only.
- Brief producers: offline rules (default), your own agent (`brief`, `brief-save --confirm`) and an
  optional OpenAI-compatible endpoint (off by default, reviewed before saving).
- Control panel for backups, model endpoint and library integrity; `settings show|set`.
- English is the public default language. `README.md` is English, `README.zh-CN.md` is
  Simplified Chinese.
- Anthropic and Google products (Claude, Claude Code, Gemini, Gemini CLI, Antigravity) are shown with
  neutral lettermarks instead of their logos; those logo files are no longer shipped. README screenshots updated.
- Windows: a damaged library database is closed after a failed open (Windows kept it locked); web-chat
  briefs hide the home folder in both slash forms.

## 0.1.1 — appearance refresh (2026-12-07)

- Refreshed reader with compact list/reader navigation for narrow windows that
  keeps the selected conversation and reading position.
- Translucent toolbar, sidebar and dialog materials, with solid surfaces when
  reduced transparency or increased contrast is requested.
- New neutral palette: cool-tinted neutrals, black or white primary actions and
  a single blue accent for links, focus and selection. Text meets WCAG AA
  contrast in both themes.
- Appearance setting: Auto (follows the system, including live changes), Light
  or Dark. The choice is remembered and applied before the page is first drawn.
- Updated Chinese and English README screenshots, including dark mode.

## 0.1.0 — public preview (2026-11-16)

- Provider-neutral, independent conversation libraries with a bilingual offline reader.
- Claude export, Claude Code, Cowork, and portable context-pack import adapters.
- Source-backed search, Markdown, mathematics, local images and message previews.
- Editable task handoffs, full transcript and requirements export, context-pack reimport.
- Additive native-ID imports with immutable, validated generations and stale-snapshot preservation.
- Versioned, checksummed private backups and restore into a new independent library.
- Lossless migration from the earlier normalized archive, including all record
  types, duplicate historical UUIDs, exact image bindings, separate task galleries
  and original transcript/requirements/handoff evidence.
- Synthetic examples, regression tests, source release boundaries and packaging checks.

The first public preview includes Chinese and English documentation with
fictional demonstration screenshots. Local verification and platform coverage
are recorded in the project documentation and GitHub Actions checks.
