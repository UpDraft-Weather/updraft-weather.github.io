"""Post a one-off graphic (a storm outlook, an announcement) to the Facebook page and Instagram.

Put the graphic and its caption in posts/ (for example posts/2026-12-22-storm-outlook.png and .txt;
the graphic can also be a 1080x1350 .html page, which is rendered to a PNG first),
then run the "Custom post" workflow with that name. Uses the same posting code as the daily graphic,
so the pause switch is respected.

    python -m weather_post.custompost posts/2026-12-22-storm-outlook
"""
import json
import sys
from pathlib import Path

from . import main

ROOT = Path(__file__).resolve().parent.parent


def run(stem: str) -> int:
    base = (ROOT / stem).with_suffix("")
    png = next((base.with_suffix(s) for s in (".png", ".jpg", ".jpeg") if base.with_suffix(s).exists()), None)
    if png is None and base.with_suffix(".html").exists():
        png = main.render_html(base.with_suffix(".html").read_text(encoding="utf-8"), ROOT / "build" / (base.name + ".png"), base.name + ".html")
        print(f"Rendered {png}")
    txt = base.with_suffix(".txt")
    if png is None or not txt.exists():
        print(f"Need {base}.png (or .jpg) and {base}.txt in the repository.")
        return 1
    cfg = json.loads((ROOT / "config.json").read_text())
    caption = txt.read_text(encoding="utf-8").strip()
    print(f"Posting {png.name} ({len(caption)} characters of caption)")
    res = main.post_facebook(cfg, png, caption)
    print(f"Facebook: {res}")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1] if len(sys.argv) > 1 else ""))
