# UIA materialization

WeChat 4.1 may expose only the generic root class `Qt51514QWindowIcon`. The tested environment used an in-memory accessibility gate to expose `mmui::MainWindow`.

For WeChat 4.1.15.56, the previously verified RVA was `0xB39C9D8` in `Weixin.dll`, changing one byte from `0` to `1` for the current process. Treat the RVA as version-specific; do not reuse it for another build.

Before materialization:

1. Confirm the user explicitly authorizes the live process change.
2. Confirm the running binary version is exactly 4.1.15.56.
3. Locate the loaded `Weixin.dll` base address in the same process as the WeChat main window.
4. Read the byte at `base + RVA`; accept only `0` or `1`.
5. Write `1` only when the current value is `0`.
6. Verify the root class becomes `mmui::MainWindow`.
7. Stop if any check differs. Never scan or patch multiple candidate addresses automatically.

The package intentionally does not auto-run a process-memory patch. A new WeChat build requires a fresh compatibility investigation.

