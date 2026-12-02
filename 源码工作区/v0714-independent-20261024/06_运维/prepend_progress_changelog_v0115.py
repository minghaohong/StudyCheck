from pathlib import Path

changelog = Path('/srv/studycheck/CHANGELOG.md')
entry = Path('/home/ubuntu/sc-progress-stage/changelog_entry.md').read_text(encoding='utf-8')
existing = changelog.read_text(encoding='utf-8')
if entry not in existing:
    changelog.write_text(entry + existing, encoding='utf-8')
print(changelog.read_text(encoding='utf-8').splitlines()[0])
