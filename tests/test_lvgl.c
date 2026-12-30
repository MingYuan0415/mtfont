/* Exercise the public LVGL callbacks and the normal software label renderer. */
#include "mtfont_lvgl.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(c)                                                                                   \
    do {                                                                                           \
        if (!(c)) {                                                                                \
            fprintf(stderr, "%s:%d failed: %s\n", __FILE__, __LINE__, #c);                         \
            exit(1);                                                                               \
        }                                                                                          \
    } while (0)

static mtfont_lv_context_t ctx;
static mtfont_lv_slot_t slots[2];
static unsigned locks, depth;

static void lock(void *arg)
{
    CHECK(arg == &depth && depth == 0);
    depth++;
    locks++;
}

static void unlock(void *arg)
{
    CHECK(arg == &depth && depth == 1);
    depth--;
}

static lv_font_glyph_dsc_t describe(mtfont_lv_font_t *font, uint32_t cp)
{
    lv_font_glyph_dsc_t g;
    CHECK(lv_font_get_glyph_dsc(&font->font, &g, cp, 0));
    CHECK(g.resolved_font == &font->font && g.entry == NULL);
    CHECK(g.format == LV_FONT_GLYPH_FORMAT_A8);
    return g;
}

static const lv_draw_buf_t *draw(lv_font_glyph_dsc_t *g, lv_draw_buf_t *scratch)
{
    const lv_draw_buf_t *b = lv_font_get_glyph_bitmap(g, scratch);
    CHECK(b && b->header.cf == LV_COLOR_FORMAT_A8);
    CHECK(b->header.w == g->box_w && b->header.h == g->box_h);
    CHECK(b->header.stride >= g->box_w);
    for (unsigned y = 0; y < g->box_h; y++)
    {
        for (unsigned x = 0; x < g->box_w; x++)
        {
            if (b->data[y * b->header.stride + x])
                return b;
        }
    }
    CHECK(0);
    return NULL;
}

static void check_cache(mtfont_lv_font_t *font)
{
    lv_font_glyph_dsc_t g = describe(font, ' ');
    CHECK(g.adv_w > 0 && g.box_w == 0 && g.box_h == 0);
    CHECK(!lv_font_get_glyph_bitmap(&g, NULL));
    CHECK(!lv_font_get_glyph_dsc(&font->font, &g, 0x110000, 0));
    mtfont_lv_font_t large;
    CHECK(mtfont_lv_bind(&large, &ctx, 36));
    lv_font_glyph_dsc_t a = describe(font, 'A'), c = describe(&large, 'A');
    CHECK(c.box_h > a.box_h);
    const lv_draw_buf_t *first = draw(&a, NULL);
    mtfont_lv_slot_t *p = a.entry;
    CHECK(p && p->pins == 1);
    CHECK(draw(&a, NULL) == first && p->pins == 1);
    lv_font_glyph_dsc_t again = describe(font, 'A');
    CHECK(draw(&again, NULL) == first && p->pins == 2);
    lv_font_glyph_release_draw_data(&again);
    CHECK(p->pins == 1 && again.entry == NULL);
    CHECK(draw(&c, NULL) != first && c.entry != a.entry);
    CHECK(!mtfont_lv_clear(&ctx));
    lv_font_glyph_dsc_t b = describe(font, 'B');
    lv_draw_buf_t *buf = lv_draw_buf_create(b.box_w, b.box_h, LV_COLOR_FORMAT_A8, LV_STRIDE_AUTO);
    CHECK(buf && !lv_font_get_glyph_bitmap(&b, NULL));
    CHECK(draw(&b, buf) == buf && b.entry == NULL);
    CHECK(draw(&a, NULL) == first);
    lv_font_glyph_release_draw_data(&c);
    lv_font_glyph_release_draw_data(&a);
    /* A cache hit makes that entry more recent. The large A must be evicted. */
    CHECK(draw(&a, NULL) == first);
    lv_font_glyph_release_draw_data(&a);
    const lv_draw_buf_t *cached = draw(&b, NULL);
    CHECK(b.entry != p && p->bitmap == first);
    for (unsigned y = 0; y < b.box_h; y++)
    {
        CHECK(!memcmp(buf->data + y * buf->header.stride, cached->data + y * cached->header.stride,
                      b.box_w));
    }
    lv_font_glyph_release_draw_data(&b);
    CHECK(mtfont_lv_clear(&ctx) && ctx.pixel_bytes == 0);
    size_t budget = ctx.config.pixel_budget;
    ctx.config.pixel_budget = 1;
    CHECK(draw(&b, buf) == buf && !b.entry && ctx.pixel_bytes == 0);
    ctx.config.pixel_budget = budget;
    lv_draw_buf_destroy(buf);
}

/* Exercise both directions of collisions. Compare with a separate context
 * that always paints into the caller's scratch, including after eviction. */
static void check_churn(mtfont_face_t *face)
{
    mtfont_lv_slot_t storage[7];
    mtfont_lv_context_t cached, plain;
    mtfont_lv_config_t cfg = {.face = face, .lock = lock, .unlock = unlock, .lock_data = &depth};
    CHECK(mtfont_lv_init(&plain, &cfg));
    cfg.slots = storage;
    cfg.slot_count = 7;
    cfg.pixel_budget = 6000;
    CHECK(mtfont_lv_init(&cached, &cfg));
    mtfont_lv_font_t sizes[2], reference[2];
    for (unsigned i = 0; i < 2; i++)
    {
        CHECK(mtfont_lv_bind(&sizes[i], &cached, 24 + 12 * i));
        CHECK(mtfont_lv_bind(&reference[i], &plain, 24 + 12 * i));
    }

    lv_font_glyph_dsc_t pin = describe(sizes, 0x400);
    const lv_draw_buf_t *first = draw(&pin, NULL);
    for (unsigned i = 0; i < 128; ++i)
    {
        /* Each block has the same glyph index modulo seven or modulo 64. */
        uint32_t cp = 0x400 + 2 * (i < 64 ? 7 * (1 + i % 19) : 64 * (i % 3));
        unsigned j = i % 2;
        lv_font_glyph_dsc_t g = describe(sizes + j, cp);
        lv_font_glyph_dsc_t ref = describe(reference + j, cp);
        CHECK(g.adv_w == ref.adv_w && g.box_w == ref.box_w && g.box_h == ref.box_h &&
              g.ofs_x == ref.ofs_x && g.ofs_y == ref.ofs_y);
        lv_draw_buf_t *tmp = lv_draw_buf_create(g.box_w, g.box_h, LV_COLOR_FORMAT_A8, LV_STRIDE_AUTO);
        CHECK(tmp && draw(&ref, tmp) == tmp && !ref.entry && !plain.pixel_bytes);
        const lv_draw_buf_t *b = draw(&g, NULL);
        for (unsigned y = 0; y < g.box_h; y++)
            CHECK(!memcmp(b->data + y * b->header.stride, tmp->data + y * tmp->header.stride, g.box_w));
        lv_draw_buf_destroy(tmp);
        lv_font_glyph_release_draw_data(&g);
        g = describe(sizes + j, cp);
        CHECK(draw(&g, NULL) == b);
        lv_font_glyph_release_draw_data(&g);
        CHECK(draw(&pin, NULL) == first && cached.pixel_bytes <= cfg.pixel_budget);
    }
    CHECK(!mtfont_lv_clear(&cached));
    lv_font_glyph_release_draw_data(&pin);
    CHECK(mtfont_lv_clear(&cached) && !cached.pixel_bytes && mtfont_lv_clear(&plain));
    pin = describe(sizes, 0x400);
    draw(&pin, NULL);
    lv_font_glyph_release_draw_data(&pin);
    CHECK(mtfont_lv_clear(&cached));
}

#if LV_USE_LABEL && LV_USE_DRAW_SW
static uint32_t framebuffer[128 * 64];
static unsigned flushes;

static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data)
{
    (void)area;
    CHECK(data != NULL);
    flushes++;
    lv_display_flush_ready(display);
}

static void check_label(mtfont_lv_font_t *font)
{
    lv_display_t *d = lv_display_create(128, 64);
    CHECK(d);
    lv_display_set_color_format(d, LV_COLOR_FORMAT_XRGB8888);
    lv_display_set_buffers(d, framebuffer, NULL, sizeof framebuffer, LV_DISPLAY_RENDER_MODE_FULL);
    lv_display_set_flush_cb(d, flush);
    lv_obj_t *screen = lv_display_get_screen_active(d);
    lv_obj_set_style_bg_color(screen, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);
    lv_obj_t *label = lv_label_create(screen);
    lv_obj_set_style_text_font(label, &font->font, 0);
    lv_obj_set_style_text_color(label, lv_color_white(), 0);
    lv_label_set_text(label, "A B");
    lv_obj_center(label);
    lv_refr_now(d);
    CHECK(flushes && ctx.pixel_bytes > 0);
    unsigned ink = 0;
    for (size_t i = 0; i < sizeof framebuffer / sizeof framebuffer[0]; i++)
    {
        if (framebuffer[i] & 0xffffff)
            ink++;
    }
    CHECK(ink > 10 && ink < 128 * 64 / 2);
    CHECK(mtfont_lv_clear(&ctx));
    lv_display_delete(d);
}
#endif

int main(int argc, char **argv)
{
    CHECK(argc == 2);
    FILE *fp = fopen(argv[1], "rb");
    CHECK(fp && !fseek(fp, 0, SEEK_END));
    long n = ftell(fp);
    CHECK(n > 0 && !fseek(fp, 0, SEEK_SET));
    /* A resource embedded in a larger mapping may start at any byte. */
    uint8_t *storage = malloc((size_t)n + 1);
    CHECK(storage);
    uint8_t *data = storage + 1;
    CHECK(fread(data, 1, (size_t)n, fp) == (size_t)n);
    fclose(fp);
    mtfont_face_t face;
    CHECK(mtfont_open(&face, data, (size_t)n) == MTFONT_OK);
    CHECK(mtfont_open(&face, data, (size_t)n - 1) == MTFONT_INVALID);
    CHECK(!face.bytes && !face.glyph_count);
    CHECK(mtfont_open(&face, data, (size_t)n) == MTFONT_OK);
    lv_init();
    mtfont_lv_config_t config = {.face = &face,
                                 .slots = slots,
                                 .slot_count = 2,
                                 .pixel_budget = 12000,
                                 .lock = lock,
                                 .lock_data = &depth
                                };
    CHECK(!mtfont_lv_init(&ctx, &config));
    config.unlock = unlock;
    CHECK(mtfont_lv_init(&ctx, &config));
    mtfont_lv_font_t font;
    CHECK(!mtfont_lv_bind(&font, &ctx, 0) && !mtfont_lv_bind(&font, &ctx, 1025));
    CHECK(mtfont_lv_bind(&font, &ctx, 24));
    check_cache(&font);
    check_churn(&face);
#if LV_USE_LABEL && LV_USE_DRAW_SW
    check_label(&font);
#endif
    const unsigned sizes[] = {20, 24, 30, 36, 56, 64, 96};
    for (size_t i = 0; i < sizeof sizes / sizeof sizes[0]; i++)
    {
        CHECK(mtfont_lv_bind(&font, &ctx, sizes[i]));
        lv_font_glyph_dsc_t g = describe(&font, 'A');
        draw(&g, NULL);
        lv_font_glyph_release_draw_data(&g);
        CHECK(ctx.pixel_bytes <= config.pixel_budget);
    }
    CHECK(mtfont_lv_clear(&ctx) && locks && !depth);
    lv_deinit();
    free(storage);
    return 0;
}
