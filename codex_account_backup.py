"""Back up local Codex conversations without copying login credentials."""
import argparse, json, shutil, sqlite3
from pathlib import Path

src = Path.home()/'.codex'
dst = Path(__file__).parent/'Codex本机迁移备份'
parser = argparse.ArgumentParser()
parser.add_argument('--restore-to', type=Path, help='Restore into a new, empty CODEX_HOME directory')
args = parser.parse_args()

if args.restore_to:
    target_home=args.restore_to.expanduser().resolve()
    if target_home.exists() and any(target_home.iterdir()):
        parser.error('restore target must be empty')
    target_home.mkdir(parents=True,exist_ok=True)
    for name in ('sessions','archived_sessions','session_index.jsonl','history.jsonl','config.toml','state_5.sqlite','thread_history_1.sqlite'):
        p=dst/name
        if p.exists():
            target=target_home/name
            if p.is_dir(): shutil.copytree(p,target,dirs_exist_ok=True)
            else: shutil.copy2(p,target)
    print('已恢复到独立目录：',target_home,'。未恢复登录凭据。')
else:
    dst.mkdir(exist_ok=True)
    for name in ('sessions','archived_sessions','session_index.jsonl','history.jsonl','config.toml'):
        p=src/name
        if p.exists():
            target=dst/name
            if p.is_dir(): shutil.copytree(p,target,dirs_exist_ok=True)
            else: shutil.copy2(p,target)
    for name in ('state_5.sqlite','thread_history_1.sqlite'):
        p=src/name
        if p.exists():
            with sqlite3.connect(f'file:{p.as_posix()}?mode=ro',uri=True) as source,sqlite3.connect(dst/name) as target:
                source.backup(target)
    manifest={'source':str(src),'files':[p.name for p in dst.iterdir()],'excluded':['auth.json','tokens','credentials']}
    (dst/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print('备份完成：',dst)
