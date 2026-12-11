"""Build the standalone console demo: one HTML file with the console and invented sample data.

Usage: python scripts/console_demo/build.py OUTPUT.html
The product never serves this file; it exists so people can try the console without a backend.
"""

import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONSOLE = ROOT / "src" / "luma" / "api" / "console"


def build() -> str:
    html = (CONSOLE / "index.html").read_text(encoding="utf-8")
    css = (CONSOLE / "console.css").read_text(encoding="utf-8")
    js = (CONSOLE / "console.js").read_text(encoding="utf-8")
    data = (Path(__file__).with_name("demo-data.js")).read_text(encoding="utf-8")
    html = html.replace(
        '<link rel="stylesheet" href="/workspace/console.css">', "<style>\n" + css + "\n</style>"
    )
    html = html.replace(
        '<script src="/workspace/console.js" defer></script>',
        '<meta name="claude:search" content="Luma console demo SRE">',
    )
    for name in ("luma-logo.png", "luma-mark.png"):
        data_uri = (
            "data:image/png;base64,"
            + base64.b64encode((CONSOLE / "brand" / name).read_bytes()).decode()
        )
        html = html.replace(f"/workspace/brand/{name}", data_uri)
    return html.replace(
        "</body>", "<script>\n" + data + "\n</script>\n<script>\n" + js + "\n</script>\n</body>"
    )


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(build(), encoding="utf-8")
