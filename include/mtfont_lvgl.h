#ifndef MTFONT_LVGL_H
#define MTFONT_LVGL_H

#include "mtfont_render.h"
#include <lvgl.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct
{
    uint32_t glyph;
    uint16_t px, advance;
    int16_t left, bottom;
} mtfont_lv_key_t;

typedef struct
{
    mtfont_lv_key_t key;
    uint16_t width, height;
} mtfont_lv_metrics_t;

typedef struct
{
    lv_draw_buf_t *bitmap;
    mtfont_lv_key_t key;
    uint32_t stamp, pins;
    /* Index + 1, zero ends a chain. Each slot is also a bucket head. */
    uint32_t head, next;
} mtfont_lv_slot_t;

typedef struct
{
    const mtfont_face_t *face;
    mtfont_lv_slot_t *slots;
    size_t slot_count;
    size_t pixel_budget;
    /* Supply both callbacks if draw workers can use this context concurrently. */
    void (*lock)(void *);
    void (*unlock)(void *);
    void *lock_data;
} mtfont_lv_config_t;

typedef struct
{
    mtfont_lv_config_t config;
    size_t pixel_bytes;
    uint32_t clock;
    uint32_t prepared_glyph;
    unsigned prepared_px;
    /* Layout may request bounds repeatedly without ever requesting pixels. */
    mtfont_lv_metrics_t recent[64];
    mtfont_box_t box;
    mtfont_outline_t outline;
    mtfont_raster_t raster;
} mtfont_lv_context_t;

typedef struct
{
    lv_font_t font;
    mtfont_lv_context_t *context;
    unsigned px;
} mtfont_lv_font_t;

/** Caller owns context, slots, face and mapping. Keep all alive.
 * One context shares scratch and the optional A8 cache across sizes.
 * Pixel budget includes row padding, excludes slots and allocator overhead. */
bool mtfont_lv_init(mtfont_lv_context_t *context, const mtfont_lv_config_t *config);
bool mtfont_lv_bind(mtfont_lv_font_t *font, mtfont_lv_context_t *context, unsigned px);

/** Release cached bitmaps. Returns false without dropping any if still pinned. */
bool mtfont_lv_clear(mtfont_lv_context_t *context);

#ifdef __cplusplus
}
#endif
#endif
