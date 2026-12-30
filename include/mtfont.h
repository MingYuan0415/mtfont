#ifndef MTFONT_H
#define MTFONT_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define MTFONT_MAX_POINTS 1024
#define MTFONT_MAX_CONTOURS 255

typedef enum
{
    MTFONT_OK = 0,
    MTFONT_MISSING,
    MTFONT_INVALID,
    MTFONT_CAPACITY,
    MTFONT_RASTER_ERROR
} mtfont_status_t;

/** Immutable after successful open. The byte array stays owned by the caller. */
typedef struct
{
    const uint8_t *bytes;
    size_t length;
    uint16_t units, grid;
    int16_t ascent, descent, line_gap;
    uint16_t default_advance;
    uint32_t glyph_count, range_count, template_count;
    uint32_t ranges, models, templates, index, shapes, records, metadata;
} mtfont_face_t;

/** All points are in grid coordinates, positive Y up. Advance uses font units. */
typedef struct
{
    uint16_t advance, point_count, contour_count;
    int16_t x[MTFONT_MAX_POINTS], y[MTFONT_MAX_POINTS];
    uint8_t tags[MTFONT_MAX_POINTS];    /* 0 quadratic, 1 on-curve, 2 cubic */
    uint16_t ends[MTFONT_MAX_CONTOURS]; /* inclusive */
} mtfont_outline_t;

/** Open an MTF2 pack. Check the CRC, layout, ranges, CDFs and record boundaries.
 * The mapping must remain valid and unmodified until after the last read.
 * Individual glyph programs are validated on access. No allocation. */
mtfont_status_t mtfont_open(mtfont_face_t *face, const void *bytes, size_t length);

/** Return a zero-based glyph index. Index 0 is valid. */
mtfont_status_t mtfont_lookup(const mtfont_face_t *face, uint32_t codepoint, uint32_t *index);

/** Decode a single indexed glyph to caller-owned scratch. Ignore output on error. */
mtfont_status_t mtfont_decode(const mtfont_face_t *face, uint32_t index, mtfont_outline_t *outline);

#ifdef __cplusplus
}
#endif
#endif
