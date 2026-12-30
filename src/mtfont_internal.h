#ifndef MTFONT_INTERNAL_H
#define MTFONT_INTERNAL_H

#include "mtfont_render.h"
#include <stdbool.h>

/* Inline hot operations and the single curve call site even in size builds. */
#if defined(__GNUC__) && defined(__OPTIMIZE__)
    #define MTFONT_INLINE static inline __attribute__((always_inline))
#else
    #define MTFONT_INLINE static inline
#endif

static inline bool valid_curves(const uint8_t *tags, unsigned n)
{
    for (unsigned i = 0; i < n; i++)
    {
        if (tags[i] > 2)
            return false;
        if (tags[i] != 2)
            continue;
        if (tags[0] != 1 || !i || i + 1 >= n || tags[i - 1] != 1 || tags[i + 1] != 2 ||
                tags[(i + 2) % n] != 1)
        {
            return false;
        }
        i++;
    }
    return true;
}

/* Internal only. The box must come from successful mtfont_measure on the
 * same immutable face, outline and size. Buffer bounds are still checked. */
mtfont_status_t mtfont_draw_measured(const mtfont_face_t *face, const mtfont_outline_t *g,
                                     unsigned px, const mtfont_box_t *box, mtfont_raster_t *work,
                                     uint8_t *pixels, size_t capacity, uint32_t stride);

#endif
