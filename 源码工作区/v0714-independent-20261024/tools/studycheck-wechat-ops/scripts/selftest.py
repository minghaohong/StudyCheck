import importlib
import json
import platform
import sys


def main() -> int:
    modules = ["pyweixin", "pywinauto", "win32gui", "win32process"]
    missing = []
    for name in modules:
        try:
            importlib.import_module(name)
        except Exception as exc:
            missing.append({"module": name, "error": f"{type(exc).__name__}: {exc}"})
    result = {
        "ok": not missing and sys.platform == "win32",
        "python": sys.version,
        "platform": platform.platform(),
        "missing": missing,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

