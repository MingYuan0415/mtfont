#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "mtfont_render.h"

static int failures;
#define CHECK(c)                                                                                   \
    do {                                                                                           \
        if (!(c)) {                                                                                \
            fprintf(stderr, "line %d: %s\n", __LINE__, #c);                                        \
            failures++;                                                                            \
        }                                                                                          \
    } while (0)

static long long absll(long long v)
{
    return v < 0 ? -v : v;
}

static void init_outline(mtfont_outline_t *g, int n)
{
    memset(g, 0, sizeof *g);
    g->advance = 64;
    g->point_count = (uint16_t)n;
    g->contour_count = 1;
    g->ends[0] = (uint16_t)(n - 1);
}

static void pt(mtfont_outline_t *g, int i, int16_t x, int16_t y, uint8_t tag)
{
    g->x[i] = x;
    g->y[i] = y;
    g->tags[i] = tag;
}

static mtfont_status_t draw(const mtfont_face_t *f, const mtfont_outline_t *g, mtfont_raster_t *w,
                            uint8_t *pix, size_t cap, uint32_t stride)
{
    memset(w, 0, sizeof *w);
    return mtfont_draw(f, g, 16, w, pix, cap, stride);
}

static mtfont_status_t render(const mtfont_face_t *f, const mtfont_outline_t *g, mtfont_raster_t *w,
                              uint8_t *pix, size_t cap, mtfont_box_t *b)
{
    mtfont_status_t s = mtfont_measure(f, g, 16, b);
    return s == MTFONT_OK ? draw(f, g, w, pix, cap, b->width) : s;
}

static long long ink(const uint8_t *p, size_t n)
{
    long long s = 0;
    for (size_t i = 0; i < n; i++)
        s += p[i];
    return s;
}

static void same_raster(const mtfont_face_t *f, const mtfont_outline_t *a,
                        const mtfont_outline_t *b)
{
    mtfont_raster_t wa, wb;
    mtfont_box_t ba = {0}, bb = {0};
    uint8_t pa[128] = {0}, pb[128] = {0};
    mtfont_status_t sa = render(f, a, &wa, pa, sizeof pa, &ba);
    mtfont_status_t sb = render(f, b, &wb, pb, sizeof pb, &bb);
    CHECK(sa == MTFONT_OK && sb == MTFONT_OK);
    CHECK(ba.width == bb.width && ba.height == bb.height);
    if (sa == MTFONT_OK && sb == MTFONT_OK && ba.width == bb.width && ba.height == bb.height)
    {
        int maxdiff = 0;
        size_t n = (size_t)ba.width * ba.height;
        for (size_t i = 0; i < n; i++)
        {
            int d = (int)pa[i] - (int)pb[i];
            if (d < 0)
                d = -d;
            if (d > maxdiff)
                maxdiff = d;
        }
        CHECK(maxdiff <= 1);
    }
}

/* In the top band the first half of this S curve is clipped. The second
 * half must still start at the split, just as for two explicit cubics. */
static void check_clipped_split(void)
{
    const mtfont_face_t f = {.units = 64, .grid = 64};
    mtfont_raster_t work;
    mtfont_outline_t g;
    uint8_t whole[64 * 64], split[64 * 64];
    init_outline(&g, 4);
    pt(&g, 0, 0, 0, 1);
    pt(&g, 1, 0, 256, 2);
    pt(&g, 2, 256, 0, 2);
    pt(&g, 3, 256, 256, 1);
    CHECK(draw(&f, &g, &work, whole, sizeof whole, 64) == MTFONT_OK);
    init_outline(&g, 7);
    pt(&g, 0, 0, 0, 1);
    pt(&g, 1, 0, 128, 2);
    pt(&g, 2, 64, 128, 2);
    pt(&g, 3, 128, 128, 1);
    pt(&g, 4, 192, 128, 2);
    pt(&g, 5, 256, 128, 2);
    pt(&g, 6, 256, 256, 1);
    CHECK(draw(&f, &g, &work, split, sizeof split, 64) == MTFONT_OK);
    CHECK(ink(whole, sizeof whole) && !memcmp(whole, split, sizeof whole));
}

int main(void)
{
    check_clipped_split();
    mtfont_face_t f = {0};
    f.units = 64;
    f.grid = 64;
    mtfont_raster_t work;
    mtfont_outline_t tri, quad, cub, imp, exp, rot, bad;
    mtfont_box_t box = {0};
    uint8_t px[256] = {0};
    mtfont_status_t st;
    init_outline(&tri, 3);
    pt(&tri, 0, 0, 0, 1);
    pt(&tri, 1, 32, 0, 1);
    pt(&tri, 2, 0, 32, 1);
    st = render(&f, &tri, &work, px, sizeof px, &box);
    CHECK(st == MTFONT_OK && box.width == 8 && box.height == 8);
    CHECK(absll(ink(px, (size_t)box.width * box.height) - 32 * 255) <= 15);
    init_outline(&quad, 3);
    pt(&quad, 0, 0, 0, 1);
    pt(&quad, 1, 16, 32, 0);
    pt(&quad, 2, 32, 0, 1);
    memset(px, 0, sizeof px);
    st = render(&f, &quad, &work, px, sizeof px, &box);
    CHECK(st == MTFONT_OK && box.width == 8 && box.height == 8);
    CHECK(absll(ink(px, (size_t)box.width * box.height) - 64 * 255 / 3) <= 255);
    init_outline(&cub, 4);
    pt(&cub, 0, 0, 0, 1);
    pt(&cub, 1, 0, 32, 2);
    pt(&cub, 2, 32, 32, 2);
    pt(&cub, 3, 32, 0, 1);
    memset(px, 0, sizeof px);
    st = render(&f, &cub, &work, px, sizeof px, &box);
    CHECK(st == MTFONT_OK);
    CHECK(absll(ink(px, (size_t)box.width * box.height) - 192 * 255 / 5) <= 255);
    init_outline(&imp, 4);
    pt(&imp, 0, 0, 0, 1);
    pt(&imp, 1, 0, 32, 0);
    pt(&imp, 2, 32, 32, 0);
    pt(&imp, 3, 32, 0, 1);
    init_outline(&exp, 5);
    pt(&exp, 0, 0, 0, 1);
    pt(&exp, 1, 0, 32, 0);
    pt(&exp, 2, 16, 32, 1);
    pt(&exp, 3, 32, 32, 0);
    pt(&exp, 4, 32, 0, 1);
    same_raster(&f, &imp, &exp);
    init_outline(&rot, 4);
    pt(&rot, 0, 0, 32, 0);
    pt(&rot, 1, 32, 32, 0);
    pt(&rot, 2, 32, 0, 1);
    pt(&rot, 3, 0, 0, 1);
    same_raster(&f, &imp, &rot);
    bad = tri;
    bad.tags[1] = 3;
    memset(px, 0, sizeof px);
    CHECK(draw(&f, &bad, &work, px, sizeof px, 8) == MTFONT_INVALID);
    bad = tri;
    bad.ends[0] = 3;
    memset(px, 0, sizeof px);
    CHECK(draw(&f, &bad, &work, px, sizeof px, 8) == MTFONT_INVALID);
    init_outline(&bad, 3);
    pt(&bad, 0, 0, 0, 1);
    pt(&bad, 1, 16, 32, 2);
    pt(&bad, 2, 32, 0, 1);
    memset(px, 0, sizeof px);
    CHECK(draw(&f, &bad, &work, px, sizeof px, 8) == MTFONT_INVALID);
    uint8_t guard[16 + 12 * 8 + 16];
    memset(guard, 0xA5, sizeof guard);
    st = draw(&f, &tri, &work, guard + 16, 12 * 8, 12);
    CHECK(st == MTFONT_OK);
    for (size_t i = 0; i < 16; i++)
    {
        CHECK(guard[i] == 0xA5);
        CHECK(guard[16 + 12 * 8 + i] == 0xA5);
    }
    for (int y = 0; y < 8; y++)
        for (int x = 8; x < 12; x++)
            CHECK(guard[16 + y * 12 + x] == 0);
    CHECK(absll(ink(guard + 16, 12 * 8) - 32 * 255) <= 15);
    memset(px, 0, sizeof px);
    CHECK(draw(&f, &tri, &work, px, sizeof px, 7) == MTFONT_CAPACITY);
    memset(px, 0, sizeof px);
    CHECK(draw(&f, &tri, &work, px, 63, 8) == MTFONT_CAPACITY);
    return failures ? 1 : 0;
}
