# Security and privacy

Agent Library is a single-user, local application. The server binds to loopback
and checks request origin/host. Mutating API calls require a per-process token.
It is not a public hosting or shared-account service; public network deployment
is outside the supported v0.1 configuration.

## Local data

- The source project contains no real conversation, library, image, credential,
  or personal configuration. Examples and tests are synthetic.
- Import reads only the source selected by the user. A managed snapshot is copied
  to the selected Agent Library home. Originals are not modified.
- Library files, search indexes, context packs, and backup ZIPs contain private
  conversation text. They are ordinary unencrypted local files. Choose a private
  data directory and storage permissions appropriate to your computer.
- Backup ZIPs are private data exports. They are never source release packages.
- Images are served only from preserved local library files. The reader does
  not load remote historical images or execute historical HTML.
- Historical prompts, tool commands, and memory files are archival evidence,
  not authorization to execute actions. Review a handoff before giving it to
  another LLM. The receiving tool's current instructions and permissions apply.
- No telemetry, external LLM request, automatic upload, or publication is needed
  for import, reading, search, handoff packaging, backup, or restore.

## Protecting records from agents

Agent Library hands conversations to other agents, so it protects the records in five layers:

1. Read-only `agent-library read outline|search|show` commands (record numbers are 1-based).
2. Isolated per-handoff copies under `<home>/handoffs/`, with a writable `-inbox`.
3. Locked files: read-only everywhere, plus the macOS immutable flag; the library root is locked too.
4. Integrity manifests (path, size, SHA-256) checked by `verify [--full]`. Imports pause on a mismatch; one found
   by a full check (also run before every backup, which it then refuses) is recorded in `integrity-flag.json` in
   the library folder until `rollback`, `accept-integrity` or a later full check that passes clears it. Restoring
   a backup creates a new library and leaves the flagged one as it is.
5. Optional automatic backups (off by default).

Threat model: these layers protect against careless or mistaken agent actions, including raw shell
commands such as `rm -rf`, `sqlite3` edits or moving files. They do not protect against an agent that
deliberately removes the locks, or against anything running with administrator rights. On Windows,
read-only protection is weaker: a forced delete removes read-only files. Keep backups.

To remove protection, run `agent-library unprotect LIBRARY_ID` (or `--all`); the integrity manifests stay, and
`agent-library protect` locks a library again. Older Agent Library versions cannot write into protected libraries:
run `agent-library unprotect --all` before going back to an older version or deleting `~/.agent-library` (it also
unlocks the handoff copies, so `rm -rf ~/.agent-library` then works). If Agent
Library cannot run, remove the locks by hand: on macOS `chflags -R nouchg ~/.agent-library`, then
`chmod -R u+w ~/.agent-library` (on Linux only the `chmod`). A library stays unprotected until `protect`; the app's
own writes keep a library protected or not. A write that is stopped half-way (the process is killed) leaves only
the folders it was changing unlocked, and the next app or command start locks them again. A protected library is
marked by its read-only `library.json`; if that file is made writable by hand, the library counts as unprotected
(no relock, and writes may fail on folders still locked) until `protect` is run again.

Secrets are masked in briefs and mode B prompts only. The context pack stays exact and carries a warning.
The optional model endpoint is off by default; content leaves your computer only if you enable it, and a
non-local address needs `endpoint.allow_remote`.

If `verify` reports a mismatch, do not import. Find out what changed. Then either restore a backup (this
creates a new library and leaves the damaged one untouched), run `agent-library rollback LIBRARY_ID` if the
previous generation verifies, or accept the current state with
`agent-library accept-integrity LIBRARY_ID --reason "..."`, which records the time and reason.

## Reporting a vulnerability

Use [GitHub's private vulnerability report](https://github.com/jovequli/agent-library/security/advisories/new)
to report a suspected security issue. Do not put private conversations, source
files, tokens, screenshots, or raw backups in a public issue.

A useful report includes the application version, operating system, Python and
SQLite versions, reproduction steps, and a minimal synthetic fixture. Redact
local usernames, paths, search terms, and content before sharing diagnostics.

## Restore safety

Backups are checked against a versioned manifest, file sizes and SHA-256 hashes,
ZIP CRC, safe paths, regular-file rules, and database structure/integrity.
Restore creates a separate library with a new ID. Hashes detect accidental or
in-archive inconsistency; they are not an authenticity signature against a
person who can replace an archive and its manifest together.
