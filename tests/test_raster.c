#include "mtfont_render.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failed;
#define CHECK(c)                                                                                   \
    do {                                                                                           \
        if (!(c)) {                                                                                \
            fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #c);                                   \
            failed = 1;                                                                            \
        }                                                                                          \
    } while (0)

static mtfont_raster_t work;

static void rect(mtfont_outline_t *g, int16_t x0, int16_t y0, int16_t x1, int16_t y1, int reverse)
{
    memset(g, 0, sizeof *g);
    g->advance = 500;
    g->point_count = 4;
    g->contour_count = 1;
    g->x[0] = x0;
    g->y[0] = y0;
    if (reverse)
    {
        g->x[1] = x0;
        g->y[1] = y1;
        g->x[2] = x1;
        g->y[2] = y1;
        g->x[3] = x1;
        g->y[3] = y0;
    }
    else
    {
        g->x[1] = x1;
        g->y[1] = y0;
        g->x[2] = x1;
        g->y[2] = y1;
        g->x[3] = x0;
        g->y[3] = y1;
    }
    for (int i = 0; i < 4; ++i)
        g->tags[i] = 1;
    g->ends[0] = 3;
}

static int floor_px(int v)
{
    return v >= 0 ? v / 64 : -((-v + 63) / 64);
}

static int ceil_px(int v)
{
    return v >= 0 ? (v + 63) / 64 : -((-v) / 64);
}

static void check_rect(int16_t x0, int16_t y0, int16_t x1, int16_t y1, int reverse, uint32_t pad)
{
    const mtfont_face_t face = {.grid = 1024, .units = 1024};
    mtfont_outline_t g;
    rect(&g, x0, y0, x1, y1, reverse);
    mtfont_box_t box;
    CHECK(mtfont_measure(&face, &g, 16, &box) == MTFONT_OK);
    int left = floor_px(x0), right = ceil_px(x1);
    int bottom = floor_px(y0), top = ceil_px(y1);
    CHECK(box.left == left && box.top == top && box.width == (uint32_t)(right - left) &&
          box.height == (uint32_t)(top - bottom));

    uint32_t stride = box.width + pad;
    size_t total = (size_t)stride * box.height;
    uint8_t *buf = malloc(total + 1);
    CHECK(buf != NULL);
    if (!buf)
        return;

    memset(buf, 0xA5, total + 1);
    memset(&work, 0, sizeof work);
    CHECK(mtfont_draw(&face, &g, 16, &work, buf, total + 1, stride) == MTFONT_OK);
    unsigned wrong = 0;
    for (uint32_t r = 0; r < box.height; r++)
    {
        int row_lo = 64 * (top - (int)r - 1), row_hi = row_lo + 64;
        int h = (y1 < row_hi ? y1 : row_hi) - (y0 > row_lo ? y0 : row_lo);
        if (h < 0)
            h = 0;
        for (uint32_t c = 0; c < box.width; c++)
        {
            int col_lo = 64 * (left + (int)c), col_hi = col_lo + 64;
            int w = (x1 < col_hi ? x1 : col_hi) - (x0 > col_lo ? x0 : col_lo);
            if (w < 0)
                w = 0;
            unsigned expected = (unsigned)(w * h / 16);
            if (expected > 255)
                expected = 255;
            wrong += buf[(size_t)r * stride + c] != expected;
        }
        for (uint32_t c = box.width; c < stride; c++)
            wrong += buf[(size_t)r * stride + c] != 0;
    }
    wrong += buf[total] != 0xA5;
    CHECK(wrong == 0);

    memset(buf, 0x3C, total + 1);
    memset(&work, 0, sizeof work);
    CHECK(mtfont_draw(&face, &g, 16, &work, buf, total - 1, stride) == MTFONT_CAPACITY);
    unsigned changed = 0;
    for (size_t i = 0; i < total + 1; i++)
        changed += buf[i] != 0x3C;
    CHECK(changed == 0);
    free(buf);
}

static void check_large_bands(void)
{
    /* Two scanlines per band. Crossing a row boundary exercises wide products. */
    const mtfont_face_t face = {.grid = 1024, .units = 1024};
    mtfont_outline_t g;
    rect(&g, 0, 0, 1024, 1024, 0);
    g.point_count = 3;
    g.ends[0] = 2;
    const size_t n = 1024u * 1024u;
    uint8_t *pixels = malloc(n + 1);
    CHECK(pixels != NULL);
    if (!pixels)
        return;
    pixels[n] = 0x5a;
    CHECK(mtfont_draw(&face, &g, 1024, &work, pixels, n, 1024) == MTFONT_OK);
    unsigned wrong = 0;
    for (unsigned y = 0; y < 1024; y++)
    {
        for (unsigned x = 0; x < 1024; x++)
        {
            unsigned expected = x + y < 1023 ? 0 : (x + y == 1023 ? 128 : 255);
            wrong += pixels[1024 * y + x] != expected;
        }
    }
    CHECK(wrong == 0 && pixels[n] == 0x5a);
    free(pixels);
    mtfont_box_t box;
    rect(&g, 0, 0, 2049, 1, 0);
    CHECK(mtfont_measure(&face, &g, 1024, &box) == MTFONT_CAPACITY);
}

int main(void)
{
    check_large_bands();
    check_rect(-100, -70, 150, 90, 0, 0);
    check_rect(-100, -70, 150, 90, 1, 3);
    check_rect(-64, -64, 64, 64, 0, 1);
    check_rect(-37, -11, 75, 83, 1, 2);
    check_rect(5, -128, 25, 128, 0, 0);
    check_rect(-160, -32640, 160, 32640, 0, 4);
    mtfont_face_t face;
    memset(&face, 0, sizeof face);
    face.units = face.grid = 1000;
    face.default_advance = 500;

    mtfont_outline_t g;
    mtfont_box_t box = {0};
    rect(&g, -100, -100, 300, 400, 0);
    memset(&work, 0, sizeof work);
    CHECK(mtfont_measure(&face, &g, 20, &box) == MTFONT_OK);
    CHECK(box.left == -2 && box.top == 8 && box.width == 8 && box.height == 10 &&
          box.advance == 10);

    uint8_t px[81];
    memset(px, 0xA5, sizeof px);
    CHECK(mtfont_draw(&face, &g, 20, &work, px, 80, 8) == MTFONT_OK);
    int ok = 1;
    for (int i = 0; i < 80; ++i)
        ok &= px[i] == 255;
    CHECK(ok);
    CHECK(px[80] == 0xA5);

    memset(px, 0x3C, sizeof px);
    CHECK(mtfont_draw(&face, &g, 20, &work, px, sizeof px, 8) == MTFONT_OK);
    ok = 1;
    for (int i = 0; i < 80; ++i)
        ok &= px[i] == 255;
    CHECK(ok && px[80] == 0x3C);
    CHECK(mtfont_draw(&face, &g, 20, &work, px, 79, 8) == MTFONT_CAPACITY);

    mtfont_outline_t empty;
    memset(&empty, 0, sizeof empty);
    empty.advance = 500;
    memset(&work, 0, sizeof work);
    CHECK(mtfont_measure(&face, &empty, 20, &box) == MTFONT_OK);
    CHECK(box.width == 0 && box.height == 0 && box.advance == 10);
    uint8_t blank[1] = {0xA5};
    CHECK(mtfont_draw(&face, &empty, 20, &work, blank, sizeof blank, 0) == MTFONT_OK);
    CHECK(blank[0] == 0xA5);

    CHECK(mtfont_measure(&face, &g, 0, &box) == MTFONT_INVALID);
    CHECK(mtfont_measure(&face, &g, 1025, &box) == MTFONT_INVALID);

    mtfont_outline_t bad;
    rect(&bad, -100, -100, 300, 400, 0);
    bad.ends[0] = bad.point_count;
    CHECK(mtfont_measure(&face, &bad, 20, &box) == MTFONT_INVALID);

    mtfont_outline_t w;
    rect(&w, -100, -100, 300, 400, 0);
    w.point_count = 8;
    w.contour_count = 2;
    w.x[4] = -50;
    w.y[4] = 50;
    w.x[5] = -50;
    w.y[5] = 250;
    w.x[6] = 50;
    w.y[6] = 250;
    w.x[7] = 50;
    w.y[7] = 50;
    for (int i = 4; i < 8; ++i)
        w.tags[i] = 1;
    w.ends[0] = 3;
    w.ends[1] = 7;
    memset(&work, 0, sizeof work);
    CHECK(mtfont_measure(&face, &w, 20, &box) == MTFONT_OK);
    CHECK(box.left == -2 && box.top == 8 && box.width == 8 && box.height == 10);
    memset(px, 0xA5, sizeof px);
    CHECK(mtfont_draw(&face, &w, 20, &work, px, 80, 8) == MTFONT_OK);
    CHECK(px[0] == 255);
    ok = 1;
    for (int r = 3; r <= 6; ++r)
        for (int c = 1; c <= 2; ++c)
            ok &= px[r * 8 + c] == 0;
    CHECK(ok);
    CHECK(px[80] == 0xA5);

    return failed ? 1 : 0;
}
