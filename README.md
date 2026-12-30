**English** | [简体中文](README_ZH.md)

# MTFont

MTFont packs scalable outlines for small displays. A C11 reader decodes one Unicode scalar at a time from a read-only memory mapping. Its integer rasterizer produces antialiased A8 coverage at different sizes. The Python tools, C11 reader and LVGL port support only [MTF2](docs/format.md).

The offline tool uses FreeType to read source outlines. It groups contours by curve tags, stores common rectangles as four values, learns shared predictors and encodes the exact remaining differences with rANS. Each glyph has its own stream. The grid controls coordinate precision. Advances and line metrics stay in source units.

This repository contains code and synthetic tests. Keep fonts, license files for local inputs, generated packs and visual proofs outside the checkout. Use source material you have permission to convert. Pass the applicable notice and license with `--notice` and check the conditions before distributing a pack.

## Build and test

Use a C11 compiler, CMake 3.16 or newer, Python 3.10 or newer, and the FreeType development package (2.10 or newer) for the host tools. Run commands from the checkout root.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r tests/requirements.txt
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE="$(command -v python)"
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

`requirements.txt` covers the encoder. The test requirements add fontTools to generate temporary TrueType and CFF curves. The CLI discovers the host shared library under `build/`. For a different build location, set `MTFONT_HOST_LIB` to the absolute library path.

## Create a local pack

Set `SOURCE` to a scalable Unicode font and `NOTICE` to a UTF-8 text file. The example selects the first face and its default weight. For a variable font, use the same `--weight 400` on commands that read the source.

`build` emits MTF2. Existing scripts can still pass `--compact` with identical results. The encoder groups consecutive contours and predicts coordinates from earlier points. Each glyph has an independent stream, with an index entry per 16 glyphs. A fixed 2,048-byte frequency guide speeds up decoding and can outweigh the savings for small subsets.

Use the matching firmware and font resource. An existing MTF2 pack works unchanged. If you have an MTF1 pack, regenerate it from the authorized source font.

```sh
SOURCE=../local/source.ttf
NOTICE=../local/notice.txt
PACK=../local/display.mtf
python -m mtfont inspect "$SOURCE" --list-ranges
python -m mtfont analyze "$SOURCE"
python -m mtfont build "$SOURCE" --grid 320 --notice "$NOTICE" -o "$PACK"
python -m mtfont verify "$PACK"
python -m mtfont inspect "$PACK" --metadata
python -m mtfont render "$PACK" A --size 36 -o ../local/glyph.pgm
python -m mtfont compare "$PACK" "$SOURCE" --sizes 20,24,36,64,96 -o ../local/proof.html
build/mtfont_bench "$PACK" 3 24
```

- The default selection is every mapped scalar. Choose one of `--text '时间12'`, `--ranges U+0020-007E,4E00` or `--coverage-from ../local/reference.ttf` for a subset. The latter reads only the reference character map for selection. Missing scalars fail the build.
- `--grid native` preserves the extracted integer coordinates within format limits before any requested fitting. The default grid is 256 units per em. Lower grids can change fine strokes. `--target` adjusts predictor training and defaults to 48.
- `--optimize` spends extra offline training time finding a cheaper sequence of contour templates for each glyph. It preserves every quantized point and keeps the original pack unless the new one is smaller.
- `--fit-ranges U+3400-U+4DBF,U+4E00-U+9FFF` enables **lossy** fitting for selected Han characters and implies `--optimize`. It can simplify quadratic curves and adjust grid coordinates while retaining glyph bounding boxes, advances and line metrics. Characters outside the intervals keep their quantized outlines. Check the result with `compare` at your display sizes.
- Before replacing the output atomically, `build` checks each C-decoded outline against its fitted target or the original quantized outline. `verify` compares the independent Python and C readers. Metadata includes the source SHA-256 digest, requested weight and optional notice. When fitting is requested, `fit_ranges` records the intersection of the requested intervals and packed coverage.
- `compare` aligns the candidate with an unhinted FreeType reference at the same pen position. Ink error is the sum of absolute A8 differences divided by the sum of per-pixel maxima. Two blank images score zero. JSON reports the mean, 95th percentile, maximum and blank transitions per size. The offline HTML shows up to `--limit` rows, keeping the largest errors when truncated. Use `--renderer freetype` to isolate quantization from rasterizer differences.
- The benchmark reports mean host CPU time per glyph, excluding file loading and opening. Its optional third argument enables measurement and drawing at that pixel size. Omit it for decoding alone.

## Embedded use

The runtime has no Python or FreeType dependency. For a standalone static library and C tests, configure with `-DMTFONT_HOST=OFF`. Add `-DBUILD_TESTING=OFF` for a library-only build. Applications can also compile `src/mtfont.c` and `src/render.c` directly with `include/` on the include path.

1. Keep the mapped bytes alive and immutable. Call [mtfont_open](include/mtfont.h) once with the exact pack length. It checks CRC, layout, ranges, models and indexes. Glyph programs are checked during decoding.
2. Call `mtfont_lookup` and `mtfont_decode`. Glyph index zero is valid. Handle `MTFONT_MISSING` in the caller. Use separate scratch for concurrent reads.
3. Use [mtfont_measure and mtfont_draw](include/mtfont_render.h) for a top-down A8 bitmap. Place its top left at `(pen_x + left, baseline_y - top)`. Allocate at least `stride * height` bytes. Empty glyphs can still advance the pen.

The core uses caller-owned memory. Budget one `mtfont_outline_t` and one `mtfont_raster_t` per concurrent render, plus output pixels. The rasterizer integrates signed edge areas in bands of 2,048 cells and uses bounded Bézier subdivision. Valid sizes are 1–1,024 px per em, with a maximum ink box of 2,048 × 2,048 px.

## LVGL 9.6

For ESP-IDF, make the checkout available as component `mtfont` via `EXTRA_COMPONENT_DIRS` and add `PRIV_REQUIRES mtfont` to the consumer. Supply `lvgl__lvgl` in the project. When ESP-IDF selects performance optimization, this component uses `-Os` to bound code growth. Other components retain their project flags. Map the pack from the resource partition and pass its exact file length. LVGL can share one [context and cache](include/mtfont_lvgl.h) across sizes.

```c
#include "mtfont_lvgl.h"

static mtfont_face_t face;
static mtfont_lv_context_t context;
static mtfont_lv_slot_t slots[64];
static mtfont_lv_font_t body, title;

bool setup_fonts(const void *mapped, size_t length)
{
    const mtfont_lv_config_t cfg = {
        .face = &face, .slots = slots, .slot_count = 64, .pixel_budget = 64 * 1024
    };
    return mtfont_open(&face, mapped, length) == MTFONT_OK &&
           mtfont_lv_init(&context, &cfg) &&
           mtfont_lv_bind(&body, &context, 24) &&
           mtfont_lv_bind(&title, &context, 36);
}
```

Use `&body.font` and `&title.font` as LVGL fonts. Keep all bindings at stable addresses. Each context caches up to 64 glyph measurements for layout. A separate hash table indexes the A8 bitmaps. The A8 budget includes row padding and excludes slot metadata and allocator overhead. In-use entries stay pinned. An oversized glyph or a fully pinned cache uses the draw buffer supplied by LVGL. With zero slots, only the layout cache remains active. Supply both lock callbacks when sharing a context across draw workers. After detaching fonts and completing pending draws, call `mtfont_lv_clear` before freeing storage or unmapping. A false result means an entry is still pinned. A successful call resets both caches.

For host testing with a local LVGL 9.6 source tree, add `-DMTFONT_LVGL=ON -DMTFONT_LVGL_SOURCE=/path/to/lvgl -DLV_CONF_SKIP=ON` to configuration. [The LVGL test](tests/test_lvgl.c) covers pinned entries, eviction, uncached rendering and an offscreen label when the software renderer and labels are enabled.

## Limits

MTF2 stores one static outline per selected code point, with up to 1,024 points and 255 contours. Template and glyph payloads use 24-bit relative offsets. The format supports lines and quadratic and cubic Béziers. Kerning, text shaping, hinting, color glyphs and variable axes at runtime are outside the format. Recheck line heights, baselines, fallback and wrapping when changing families.
