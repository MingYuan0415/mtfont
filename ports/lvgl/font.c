#include "mtfont_lvgl.h"
#include "../../src/mtfont_internal.h"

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

static uint32_t slot_hash(unsigned px, uint32_t glyph)
{
    return glyph + px * 37u;
}

/* Bucket heads belong to the array positions, independently of the bitmaps
 * those positions currently hold. Empty links are zero after initialization. */
static uint32_t *bucket(mtfont_lv_context_t *ctx, unsigned px, uint32_t glyph)
{
    return &ctx->config.slots[slot_hash(px, glyph) % ctx->config.slot_count].head;
}

static mtfont_lv_slot_t *find_slot(mtfont_lv_context_t *ctx, unsigned px, uint32_t glyph)
{
    if (!ctx->config.slot_count)
        return NULL;
    uint32_t id = *bucket(ctx, px, glyph);
    while (id)
    {
        mtfont_lv_slot_t *s = &ctx->config.slots[id - 1];
        if (s->key.px == px && s->key.glyph == glyph)
            return s;
        id = s->next;
    }
    return NULL;
}

static void drop(mtfont_lv_context_t *ctx, mtfont_lv_slot_t *slot)
{
    lv_draw_buf_t *b = slot->bitmap;
    if (!b)
        return;
    mtfont_lv_slot_t *slots = ctx->config.slots;
    uint32_t *link = bucket(ctx, slot->key.px, slot->key.glyph);
    uint32_t id = (uint32_t)(slot - slots) + 1;
    while (*link != id)
        link = &slots[*link - 1].next;
    *link = slot->next;
    ctx->pixel_bytes -= (size_t)b->header.stride * b->header.h;
    lv_draw_buf_destroy(b);
    slot->bitmap = NULL;
}

static mtfont_lv_slot_t *reserve(mtfont_lv_context_t *ctx, size_t bytes)
{
    if (bytes > ctx->config.pixel_budget)
        return NULL;
    for (;;)
    {
        mtfont_lv_slot_t *victim = NULL;
        for (size_t i = 0; i < ctx->config.slot_count; i++)
        {
            mtfont_lv_slot_t *s = &ctx->config.slots[i];
            if (!s->bitmap)
            {
                if (bytes <= ctx->config.pixel_budget - ctx->pixel_bytes)
                    return s;
            }
            else if (!s->pins &&
                     (!victim || ctx->clock - s->stamp > ctx->clock - victim->stamp))
            {
                victim = s;
            }
        }
        if (!victim)
            return NULL;
        drop(ctx, victim);
        if (bytes <= ctx->config.pixel_budget - ctx->pixel_bytes)
            return victim;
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
    /* mtfont_measure already bounds both dimensions to 2048 pixels. */
    int32_t bottom = b->top - (int32_t)b->height;
    if (b->advance > UINT16_MAX || b->left < INT16_MIN || b->left > INT16_MAX ||
            bottom < INT16_MIN || bottom > INT16_MAX)
    {
        return false;
    }
    ctx->prepared_px = px;
    ctx->prepared_glyph = glyph;
    return true;
}

static mtfont_lv_key_t key(uint32_t glyph, unsigned px, const mtfont_box_t *box)
{
    return (mtfont_lv_key_t)
    {
        .glyph = glyph,
        .px = (uint16_t)px,
        .advance = (uint16_t)box->advance,
        .left = (int16_t)box->left,
        .bottom = (int16_t)(box->top - (int32_t)box->height)
    };
}

static bool describe(const lv_font_t *font, lv_font_glyph_dsc_t *g, uint32_t cp, uint32_t next)
{
    (void)next;
    const mtfont_lv_font_t *size = font->dsc;
    mtfont_lv_context_t *ctx = size->context;
    unsigned px = size->px;
    uint32_t glyph;
    if (mtfont_lookup(ctx->config.face, cp, &glyph) != MTFONT_OK)
        return false;
    enter(ctx);
    size_t count = sizeof(ctx->recent) / sizeof(ctx->recent[0]);
    mtfont_lv_metrics_t *m = &ctx->recent[slot_hash(px, glyph) % count];
    if (m->key.px != px || m->key.glyph != glyph)
    {
        mtfont_lv_slot_t *s = find_slot(ctx, px, glyph);
        if (s)
        {
            m->key = s->key;
            m->width = s->bitmap->header.w;
            m->height = s->bitmap->header.h;
        }
        else if (prepare(ctx, px, glyph))
        {
            m->key = key(glyph, px, &ctx->box);
            m->width = (uint16_t)ctx->box.width;
            m->height = (uint16_t)ctx->box.height;
        }
        else
        {
            leave(ctx);
            return false;
        }
    }
    *g = (lv_font_glyph_dsc_t)
    {
        .resolved_font = font, .gid.index = glyph,
        .format = LV_FONT_GLYPH_FORMAT_A8, .adv_w = m->key.advance,
        .box_w = m->width, .box_h = m->height,
        .ofs_x = m->key.left, .ofs_y = m->key.bottom
    };
    leave(ctx);
    return true;
}

static bool paint(mtfont_lv_context_t *ctx, lv_draw_buf_t *buf)
{
    if (!buf || buf->header.cf != LV_COLOR_FORMAT_A8 || buf->header.w != ctx->box.width ||
            buf->header.h != ctx->box.height)
        return false;
    if (mtfont_draw_measured(ctx->config.face, &ctx->outline, ctx->prepared_px, &ctx->box,
                             &ctx->raster, buf->data, buf->data_size, buf->header.stride) != MTFONT_OK)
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
                uint32_t *head = bucket(ctx, size->px, glyph);
                s->next = *head;
                *head = (uint32_t)(s - ctx->config.slots) + 1;
                s->bitmap = buf;
                s->key = key(glyph, size->px, &ctx->box);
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
            config->slot_count > UINT32_MAX ||
            config->slot_count > SIZE_MAX / sizeof(*config->slots) ||
            (!!config->lock != !!config->unlock))
        return false;
    mtfont_lv_config_t saved = *config;
    memset(ctx, 0, sizeof *ctx);
    ctx->config = saved;
    if (saved.slot_count)
    {
        memset(saved.slots, 0, saved.slot_count * sizeof(*saved.slots));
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
    memset(ctx->recent, 0, sizeof(ctx->recent));
    ctx->prepared_px = 0;
    leave(ctx);
    return true;
}
