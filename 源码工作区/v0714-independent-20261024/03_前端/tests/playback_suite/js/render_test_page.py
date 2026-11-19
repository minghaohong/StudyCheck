from pathlib import Path
import os,sys,json,re
sys.path.insert(0,os.environ["STUDYCHECK_TEST_SOURCE"])
from services.playback_page_service import render_player_page
root=Path(__file__).resolve().parent
page=render_player_page(json.loads((root/"fixtures/render_inputs.json").read_text(encoding="utf-8")))
(root/"fixtures/player_fixed.js").write_text("\n".join(re.findall(r"<script[^>]*>(.*?)</script>",page,re.S)),encoding="utf-8")
