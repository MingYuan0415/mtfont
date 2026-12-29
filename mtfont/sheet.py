"""Build a small, self-contained HTML proof sheet for grayscale glyph data."""

from __future__ import annotations

import base64
import io
from html import escape

from .metrics import MAX_PIXELS, MAX_SIDE, Difference

_STYLE = """
:root{color-scheme:light;--ink:#16324f;--muted:#58708a;--line:#d8e2ee;--paper:#f4f7fb;--card:#fff;--accent:#1d5b91}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.5 "Segoe UI",system-ui,-apple-system,sans-serif}
main{max-width:1080px;margin:0 auto;padding:clamp(24px,5vw,56px) clamp(16px,4vw,32px) 64px}
.eyebrow{margin:0 0 6px;color:var(--muted);font-size:12px;font-weight:700;letter-spacing:.14em;text-transform:uppercase}
h1{margin:0;font-size:clamp(26px,4vw,38px);line-height:1.15;letter-spacing:-.02em;overflow-wrap:anywhere}
.lede{margin:10px 0 0;color:var(--muted)}
.controls{position:sticky;top:8px;z-index:1;display:flex;flex-wrap:wrap;gap:14px 28px;align-items:center;margin:26px 0 20px;padding:14px 18px;background:var(--card);border:1px solid var(--line);border-radius:12px}
.control{display:flex;align-items:center;gap:10px;font-weight:600}
input[type=range]{width:min(220px,46vw);accent-color:var(--accent)}
input[type=checkbox]{width:17px;height:17px;accent-color:var(--accent)}
.zoom-value{min-width:2.2em;color:var(--muted);font-variant-numeric:tabular-nums}.rows{display:grid;gap:18px}
.row{min-width:0;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;box-shadow:0 1px 2px rgba(22,50,79,.04)}
.row-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 18px;padding-bottom:14px;margin-bottom:16px;border-bottom:1px solid var(--line)}
.code{font:700 19px/1.2 ui-monospace,"SFMono-Regular",Consolas,monospace;letter-spacing:.01em}
.stats{display:flex;flex-wrap:wrap;gap:6px 16px;color:var(--muted);font-size:13px}
.stats strong{color:var(--ink);font-weight:700;font-variant-numeric:tabular-nums}
.grids{display:flex;align-items:flex-start;gap:18px 24px;overflow-x:auto;padding-bottom:2px}
figure{margin:0;flex:1 0 auto;text-align:center}
figcaption{margin-bottom:7px;color:var(--muted);font-size:11px;font-weight:700;letter-spacing:.1em;text-transform:uppercase}
canvas.grid{box-sizing:content-box;margin:auto;display:block;background:#fff;border:1px solid #c7d5e5;border-radius:3px;image-rendering:crisp-edges;image-rendering:pixelated}
.empty{margin:0;padding:16px;border:1px dashed #c7d5e5;border-radius:10px;background:#f8fafd;color:var(--muted)}.empty strong{color:var(--ink)}
@media(max-width:560px){.row{padding:16px}.controls{padding:12px 14px}.grids{gap:12px}figcaption{font-size:10px;letter-spacing:.04em}}
"""

_SCRIPT = r"""
(() => {
  const zoom = document.getElementById("zoom"), zoomValue = document.getElementById("zoom-value");
  const sort = document.getElementById("sort-error"), list = document.getElementById("rows");
  const decode = (text) => {
    const raw = atob(text || ""), out = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  };
  const paint = (canvas) => {
    const w = canvas.width, h = canvas.height, ctx = canvas.getContext("2d");
    if (!ctx || !w || !h) return;
    const values = decode(canvas.dataset.pixels);
    if (values.length !== w * h) return;
    const image = ctx.createImageData(w, h), data = image.data;
    const error = canvas.dataset.kind === "difference";
    for (let i = 0; i < values.length; i++) {
      const v = values[i], j = i * 4;
      if (error) {
        const t = Math.sqrt(v / 255);
        data[j] = 255 - Math.round(18 * t);
        data[j + 1] = data[j + 2] = 255 - Math.round(225 * t);
      } else {
        data[j] = data[j + 1] = data[j + 2] = 255 - v;
      }
      data[j + 3] = 255;
    }
    ctx.putImageData(image, 0, 0);
  };
  const applyZoom = () => {
    const level = Math.min(8, Math.max(1, Math.round(Number(zoom.value) || 1)));
    zoom.value = String(level);
    zoomValue.textContent = level + "×";
    document.querySelectorAll("canvas.grid").forEach((canvas) => {
      canvas.style.width = (canvas.width * level) + "px";
      canvas.style.height = (canvas.height * level) + "px";
    });
  };
  document.querySelectorAll("canvas.grid").forEach(paint);
  zoom.addEventListener("input", applyZoom);
  applyZoom();
  sort.addEventListener("change", () => {
    const rows = Array.from(list.children);
    rows.sort((a, b) => (sort.checked ? (Number(b.dataset.error) || 0) - (Number(a.dataset.error) || 0) : 0) || Number(a.dataset.index) - Number(b.dataset.index));
    rows.forEach((row) => list.appendChild(row));
  });
})();
"""


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _check(diff: Difference) -> None:
    if diff.width < 0 or diff.height < 0:
        raise ValueError("bitmap dimensions must be non-negative")
    if diff.width > MAX_SIDE or diff.height > MAX_SIDE or diff.width * diff.height > MAX_PIXELS:
        raise ValueError("bitmap exceeds the supported size")
    size = diff.width * diff.height
    if len(diff.reference) != size or len(diff.candidate) != size or len(diff.delta) != size:
        raise ValueError("pixel buffers must match the bitmap dimensions")


def proof_html(title: str, rows: list[tuple[int, int, Difference]]) -> str:
    """Return an offline HTML proof sheet for the given glyph comparisons."""
    out = io.StringIO()
    safe_title = escape(str(title), quote=True)
    heading = safe_title or "Glyph proof sheet"
    count = len(rows)
    out.write('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n')
    out.write('<meta name="viewport" content="width=device-width, initial-scale=1">\n')
    out.write(
        f"<title>{heading}</title>\n<style>{_STYLE}</style>\n</head>\n<body>\n<main>\n<header>\n"
    )
    out.write('<p class="eyebrow">Glyph proof sheet</p>\n')
    out.write(f"<h1>{heading}</h1>\n")
    noun = "glyph" if count == 1 else "glyphs"
    out.write(
        f'<p class="lede">{count} {noun}. Red shows where the two images differ. Darker red means a larger difference.</p>\n'
    )
    out.write('</header><div class="controls">\n')
    out.write(
        '<label class="control" for="zoom">Zoom <input id="zoom" type="range" min="1" max="8" step="1" value="2" aria-describedby="zoom-value"><output id="zoom-value" class="zoom-value" for="zoom">2×</output></label>\n'
    )
    out.write(
        '<label class="control"><input id="sort-error" type="checkbox"> Sort by ink error</label>\n'
    )
    out.write('</div>\n<section id="rows" class="rows" aria-label="Glyph comparisons">\n')
    for index, (codepoint, px, diff) in enumerate(rows):
        _check(diff)
        cp_text = f"U+{codepoint:04X}"
        error_text = f"{diff.ink_error:.1%}"
        out.write(
            f'<article class="row" data-error="{float(diff.ink_error)!r}" data-index="{index}">\n'
        )
        out.write('<div class="row-head">')
        out.write(f'<span class="code">{cp_text}</span>')
        out.write(f'<span class="stats"><span class="px" data-px="{px}px">{px} px</span>')
        out.write(f"<span>Ink error <strong>{error_text}</strong></span>")
        out.write(f"<span>Peak <strong>{diff.peak}</strong></span></span></div>\n")
        if not (diff.width and diff.height):
            out.write(
                '<p class="empty"><strong>Empty glyph</strong> — no pixels to compare or display.</p>\n'
            )
        else:
            out.write('<div class="grids">\n')
            for kind, label, data in (
                ("candidate", "Candidate", diff.candidate),
                ("reference", "Reference", diff.reference),
                ("difference", "Difference", diff.delta),
            ):
                out.write(f"<figure><figcaption>{label}</figcaption>")
                out.write(
                    f'<canvas class="grid" width="{diff.width}" height="{diff.height}" data-kind="{kind}" data-pixels="{_b64(data)}" aria-label="{label} pixels"></canvas></figure>\n'
                )
            out.write("</div>\n")
        out.write("</article>\n")
    out.write("</section>\n</main>\n")
    out.write(f"<script>{_SCRIPT}</script>\n</body>\n</html>\n")
    return out.getvalue()
