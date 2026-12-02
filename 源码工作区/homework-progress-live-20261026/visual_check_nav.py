import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

root = Path(__file__).parent / "homework_web"
sys.path.insert(0, str(root))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "homework_web.settings")
import django
django.setup()

from django.template.loader import render_to_string
from django.urls import resolve
from playwright.sync_api import sync_playwright

user = SimpleNamespace(is_authenticated=True, is_staff=True, profile=SimpleNamespace(role="admin"))
request = SimpleNamespace(user=user, resolver_match=resolve("/teacher/v11-group-progress/"))
html = render_to_string("base.html", {"request": request, "user": user, "messages": []})
for relative in ("vendor/tabler/tabler.min.css", "css/homework-web.css"):
    content = (root / "static" / relative).read_text(encoding="utf-8")
    html = re.sub(r'<link rel="stylesheet" href="[^"]*' + re.escape(relative) + r'(?:\?[^\"]*)?">',
                  lambda _: "<style>" + content + "</style>", html)
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(headless=True, executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    for width in (788, 1180, 390):
        page = browser.new_page(viewport={"width": width, "height": 800})
        page.set_content(html)
        boxes = page.evaluate("""() => ({ brand: document.querySelector('.app-brand').getBoundingClientRect().toJSON(),
          nav: document.querySelector('.app-nav').getBoundingClientRect().toJSON(),
          groups: [...document.querySelectorAll('.nav-group')].map(x => x.getBoundingClientRect().toJSON()),
          links: [...document.querySelectorAll('.nav-group__menu a')].length })""")
        brand, nav = boxes["brand"], boxes["nav"]
        assert boxes["links"] == 13, boxes
        assert brand["right"] <= nav["left"] or brand["bottom"] <= nav["top"], boxes
        page.locator(".nav-group").nth(1).locator("summary").click()
        assert page.get_by_role("link", name="V11自由安排名单").is_visible()
        output = Path(__file__).parent / f"nav-preview-{width}.png"
        page.screenshot(path=str(output), full_page=True)
        print(width, "no overlap; 13 links; menu opens", output)
        page.close()
    browser.close()
