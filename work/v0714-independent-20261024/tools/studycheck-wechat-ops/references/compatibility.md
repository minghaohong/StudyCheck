# Compatibility

## Verified environment

- Windows 11
- WeChat 4.1.15.56
- Root UI class after materialization: `mmui::MainWindow`
- Python 3.10-3.13 recommended
- `pywechat127>=1.9.8` / `pyweixin`

## Known failures

### Full history export fails at “多选”

WeChat 4.1.15.56 may not expose the old `多选` menu item used by `dump_chat_history`. Use `read-visible` to collect messages currently loadable through the main chat UI. Label the result `visible-ui-only`; do not call it a complete export.

### Chinese remark writing returns without changing the value

The remark field is `mmui::XLineEdit`. UIA `ValuePattern.SetValue`, clipboard paste, Unicode SendInput, and IMM32 may be ignored without an exception. Always read the contact profile back. If verification fails, stop; do not bulk retry.

### Target switching returns the previous chat

After opening a chat, verify the top title exactly equals the requested target before collecting or sending. A successful function return is insufficient.

### Root remains `Qt51514QWindowIcon`

The WeChat accessibility tree is not materialized. Read `uia-materialization.md`. Do not patch the process without explicit authorization.

