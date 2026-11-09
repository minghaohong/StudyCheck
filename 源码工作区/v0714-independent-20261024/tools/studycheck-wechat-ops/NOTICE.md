# Dependency notice

This skill contains original wrapper scripts and instructions. It does not vendor WeChat, pyweixin, pywechat127, pywinauto, or pywin32.

Runtime dependencies are installed from their package indexes by `scripts/install.ps1` and remain subject to their respective licenses.

Validated on 2026-11-06 with:

- Windows 11
- Python 3.12.14
- WeChat 4.1.15.56
- pywechat127 1.9.8
- pywinauto 0.6.9
- pywin32 312

The validation proved dependency installation, import self-test, CLI parsing, and live read-only `status`. WeChat UIA was not materialized during final packaging; commands that require the full control tree need the separately authorized materialization procedure described in `references/uia-materialization.md`.
