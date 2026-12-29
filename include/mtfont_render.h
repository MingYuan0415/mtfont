#ifndef MTFONT_RENDER_H
#define MTFONT_RENDER_H

#include "mtfont.h"

#ifdef __cplusplus
extern "C" {
#endif

#define MTFONT_RASTER_CELLS 2048

/** One workspace per concurrent draw. Reusable across glyphs and sizes. */
typedef struct {
    int32_t area[MTFONT_RASTER_CELLS];
} mtfont_raster_t;

typedef struct {
    int32_t left, top;
    uint32_t width, height, advance;
} mtfont_box_t;

/** Scale a decoded outline at 1..1024 px per em. Bounds are relative to the pen,
 * positive Y up, rounded outwards to whole pixels, including control points. */
mtfont_status_t mtfont_measure(const mtfont_face_t *face, const mtfont_outline_t *glyph,
                               unsigned px, mtfont_box_t *box);

/** Fill an A8 bitmap from the top down. Supply stride >= the measured width and
 * capacity >= stride * height. Row padding is zeroed. Empty glyphs write nothing.
 * Ink bounds are limited to 2048 by 2048 pixels. No heap or global state. */
mtfont_status_t mtfont_draw(const mtfont_face_t *face, const mtfont_outline_t *glyph, unsigned px,
                            mtfont_raster_t *work, uint8_t *pixels, size_t capacity,
                            uint32_t stride);

#ifdef __cplusplus
}
#endif
#endif
