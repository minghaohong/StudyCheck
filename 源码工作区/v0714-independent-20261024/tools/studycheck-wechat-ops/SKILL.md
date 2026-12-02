---
name: studycheck-wechat-ops
description: "Use when operating WeChat for StudyCheck on Windows: inspect recent sessions or visible chat text, expand relay cards, list contacts, send explicitly authorized messages, or diagnose WeChat 4.1 UIA compatibility."
---

# StudyCheck WeChat Operations

Use the bundled CLI for deterministic WeChat operations. Default to read-only commands. Do not use screen coordinates, OCR, database modification, or chat-database decryption when the UIA path can satisfy the request.

## Start

1. Run `powershell -ExecutionPolicy Bypass -File scripts/install.ps1` once.
2. Run `powershell -ExecutionPolicy Bypass -File scripts/run.ps1 status`.
3. If the root class is not `mmui::MainWindow`, read [references/uia-materialization.md](references/uia-materialization.md). Materialization changes one byte in the running WeChat process and requires explicit user authorization before execution.

## Modes

| Intent | Command | Side effect |
|---|---|---|
| Check environment | `scripts/run.ps1 status` | None |
| Recent sessions | `scripts/run.ps1 recent --period Week` | Opens/restores WeChat only |
| Read currently visible messages | `scripts/run.ps1 read-visible --target "name" --pages 8 --expand-relay` | Opens the named chat; never sends |
| List contacts | `scripts/run.ps1 contacts` | Opens contacts; never edits |
| Send text | `scripts/run.ps1 send --target "name" --text "content"` | Sends a real message |
| Preview remark | `scripts/run.ps1 remark --target "old" --new "new"` | Dry-run only |
| Apply one remark | `scripts/run.ps1 remark --target "old" --new "new" --apply` | Changes one contact remark |

## Operating rules

- For reading, verify the visible chat title equals the requested target before collecting text. Abort on mismatch.
- For sending, require an explicit user request containing the recipient and message. Report success only after the CLI returns `success=true`.
- For remark changes, process one contact at a time and read the profile back. A function returning without exception is not proof of success.
- Never infer that a contact is a student from a message mentioning a student name.
- Keep `佛大曾亚光教授` unchanged unless the user also updates every automation that targets that exact name.
- Do not describe visible chat extraction as a full historical export. It only covers messages loaded through the current UI.
- Stop after two consecutive UI failures. Do not compensate with coordinate clicking.

## Compatibility

Read [references/compatibility.md](references/compatibility.md) when WeChat controls cannot be found, chat history asks for a missing “多选” item, or Chinese remark writing silently fails.

Read [references/safety.md](references/safety.md) before any send, remark change, group management, or UIA materialization.

