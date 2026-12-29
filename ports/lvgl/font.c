#include "mtfont_lvgl.h"

#include <limits.h>
#include <string.h>

static void enter(mtfont_lv_context_t *ctx)
{
    if (ctx->config.lock)
        ctx->config.lock(ctx->config.lock_data);
}

static void leave(mtfont_lv_context_t *ctx)
{
    if (ctx->config.unlock)
        ctx->config.unlock(ctx->config.lock_data);
}

static mtfont_lv_slot_t *find_slot(mtfont_lv_context_t *ctx, unsigned px, uint32_t glyph)
{
    for (size_t i = 0; i < ctx->config.slot_count; i++)
    {
        mtfont_lv_slot_t *s = &ctx->config.slots[i];
        if (s->bitmap && s->px == px && s->glyph == glyph)
            return s;
    }
    return NULL;
}

static void drop(mtfont_lv_context_t *ctx, mtfont_lv_slot_t *slot)
{
    lv_draw_buf_t *b = slot->bitmap;
    if (!b)
        return;
    ctx->pixel_bytes -= (size_t)b->header.stride * b->header.h;
    lv_draw_buf_destroy(b);
    *slot = (mtfont_lv_slot_t)
    {
        0
    };
}

static mtfont_lv_slot_t *reserve(mtfont_lv_context_t *ctx, size_t bytes)
{
    if (bytes > ctx->config.pixel_budget)
        return NULL;
    for (;;)
    {
        mtfont_lv_slot_t *free_slot = NULL, *victim = NULL;
        for (size_t i = 0; i < ctx->config.slot_count; i++)
        {
            mtfont_lv_slot_t *s = &ctx->config.slots[i];
            if (!s->bitmap)
            {
                free_slot = s;
            }
            else if (!s->pins &&
                     (!victim || ctx->clock - s->stamp > ctx->clock - victim->stamp))
            {
                victim = s;
            }
        }
        if (free_slot && bytes <= ctx->config.pixel_budget - ctx->pixel_bytes)
            return free_slot;
        if (!victim)
            return NULL;
        drop(ctx, victim);
    }
}

/* The descriptor callback may run without a later bitmap request. Keep scratch
 * reusable, and acquire bitmap pins only inside the bitmap callback. */
static bool prepare(mtfont_lv_context_t *ctx, unsigned px, uint32_t glyph)
{
    if (ctx->prepared_px == px && ctx->prepared_glyph == glyph)
        return true;
    const mtfont_face_t *face = ctx->config.face;
    ctx->prepared_px = 0;
    if (mtfont_decode(face, glyph, &ctx->outline) != MTFONT_OK ||
            mtfont_measure(face, &ctx->outline, px, &ctx->box) != MTFONT_OK)
        return false;
    const mtfont_box_t *b = &ctx->box;
    if (b->width > 4096 || b->height > 4096 || b->advance > UINT16_MAX || b->left < INT16_MIN ||
            b->left > INT16_MAX || b->top - (int32_t)b->height < INT16_MIN ||
            b->top - (int32_t)b->height > INT16_MAX)
    {
        return false;
    }
    ctx->prepared_px = px;
    ctx->prepared_glyph = glyph;
    return true;
}

static bool describe(const lv_font_t *font, lv_font_glyph_dsc_t *g, uint32_t cp, uint32_t next)
{
    (void)next;
    const mtfont_lv_font_t *size = font->dsc;
    mtfont_lv_context_t *ctx = size->context;
    uint32_t glyph;
    if (mtfont_lookup(ctx->config.face, cp, &glyph) != MTFONT_OK)
        return false;
    enter(ctx);
    mtfont_lv_slot_t *slot = find_slot(ctx, size->px, glyph);
    bool ok = slot || prepare(ctx, size->px, glyph);
    if (ok)
    {
        const mtfont_box_t *b = slot ? &slot->box : &ctx->box;
        *g = (lv_font_glyph_dsc_t)
        {
            .resolved_font = font,
            .gid.index = glyph,
            .format = LV_FONT_GLYPH_FORMAT_A8,
            .adv_w = (uint16_t)b->advance,
            .box_w = (uint16_t)b->width,
            .box_h = (uint16_t)b->height,
            .ofs_x = (int16_t)b->left,
            .ofs_y = (int16_t)(b->top - (int32_t)b->height)
        };
    }
    leave(ctx);
    return ok;
}

static bool paint(mtfont_lv_context_t *ctx, lv_draw_buf_t *buf)
{
    if (!buf || buf->header.cf != LV_COLOR_FORMAT_A8 || buf->header.w != ctx->box.width ||
            buf->header.h != ctx->box.height)
        return false;
    if (mtfont_draw(ctx->config.face, &ctx->outline, ctx->prepared_px, &ctx->raster, buf->data,
                    buf->data_size, buf->header.stride) != MTFONT_OK)
        return false;
    lv_draw_buf_flush_cache(buf, NULL);
    return true;
}

static const void *bitmap(lv_font_glyph_dsc_t *g, lv_draw_buf_t *draw_buf)
{
    const mtfont_lv_font_t *size = g->resolved_font->dsc;
    mtfont_lv_context_t *ctx = size->context;
    uint32_t glyph = g->gid.index;
    if (!g->box_w || !g->box_h)
        return NULL;
    enter(ctx);
    const lv_draw_buf_t *result = NULL;
    mtfont_lv_slot_t *s = g->entry;
    if (s)
    {
        result = s->bitmap;
        goto done;
    }
    s = find_slot(ctx, size->px, glyph);
    if (!s)
    {
        if (!prepare(ctx, size->px, glyph))
            goto done;
        lv_draw_buf_handlers_t *handlers = lv_draw_buf_get_font_handlers();
        uint32_t stride = lv_draw_buf_width_to_stride_ex(handlers, g->box_w, LV_COLOR_FORMAT_A8);
        if (stride < g->box_w || stride > UINT16_MAX)
            goto done;
        size_t bytes = (size_t)stride * g->box_h;
        s = reserve(ctx, bytes);
        if (s)
        {
            lv_draw_buf_t *buf =
                lv_draw_buf_create_ex(handlers, g->box_w, g->box_h, LV_COLOR_FORMAT_A8, stride);
            if (buf && paint(ctx, buf))
            {
                *s = (mtfont_lv_slot_t)
                {
                    .bitmap = buf, .box = ctx->box, .glyph = glyph, .px = size->px
                };
                ctx->pixel_bytes += bytes;
            }
            else
            {
                if (buf)
                    lv_draw_buf_destroy(buf);
                s = NULL;
            }
        }
        if (!s)
        {
            /* An oversized glyph or a fully pinned cache can still draw. */
            if (paint(ctx, draw_buf))
                result = draw_buf;
            goto done;
        }
    }
    if (s->pins < UINT32_MAX)
    {
        s->pins++;
        s->stamp = ++ctx->clock;
        g->entry = s;
        result = s->bitmap;
    }
done:
    leave(ctx);
    return result;
}

static void release(const lv_font_t *font, lv_font_glyph_dsc_t *g)
{
    if (!g->entry)
        return;
    const mtfont_lv_font_t *size = font->dsc;
    enter(size->context);
    mtfont_lv_slot_t *s = g->entry;
    if (s->pins)
        s->pins--;
    g->entry = NULL;
    leave(size->context);
}

bool mtfont_lv_init(mtfont_lv_context_t *ctx, const mtfont_lv_config_t *config)
{
    if (!ctx || !config || !config->face || !config->face->bytes ||
            (config->slot_count && !config->slots) ||
            config->slot_count > SIZE_MAX / sizeof(*config->slots) ||
            (!!config->lock != !!config->unlock))
        return false;
    mtfont_lv_config_t saved = *config;
    memset(ctx, 0, sizeof *ctx);
    ctx->config = saved;
    if (config->slot_count)
    {
        memset(config->slots, 0, config->slot_count * sizeof(*config->slots));
    }
    return true;
}

bool mtfont_lv_bind(mtfont_lv_font_t *size, mtfont_lv_context_t *ctx, unsigned px)
{
    if (!size || !ctx || !ctx->config.face || !px || px > 1024)
        return false;
    const mtfont_face_t *f = ctx->config.face;
    int32_t height = f->ascent - f->descent + f->line_gap;
    int32_t baseline = -(int32_t)f->descent * (int32_t)px;
    *size = (mtfont_lv_font_t)
    {
        .context = ctx,
        .px = px,
        .font = {.dsc = size,
                 .get_glyph_dsc = describe,
                 .get_glyph_bitmap = bitmap,
                 .release_glyph = release,
                 .line_height = (height * (int32_t)px + f->units / 2) / f->units,
                 .base_line = (baseline + (baseline > 0 ? f->units - 1 : 0)) / f->units,
                 .kerning = LV_FONT_KERNING_NONE,
                 .underline_thickness = 1
                }
    };
    if (size->font.line_height < 1)
        size->font.line_height = 1;
    return true;
}

bool mtfont_lv_clear(mtfont_lv_context_t *ctx)
{
    if (!ctx)
        return false;
    enter(ctx);
    for (size_t i = 0; i < ctx->config.slot_count; i++)
    {
        if (ctx->config.slots[i].pins)
        {
            leave(ctx);
            return false;
        }
    }
    for (size_t i = 0; i < ctx->config.slot_count; i++)
        drop(ctx, ctx->config.slots + i);
    ctx->prepared_px = 0;
    leave(ctx);
    return true;
}
