#include "mtfont_render.h"
#include "curves.h"

#include <string.h>

/* Endpoints snap to a 1/64 px grid. Use two extra fractional bits when
 * intersecting edges with row and column boundaries. */
enum { ONE = 256, MAX_HEIGHT = 2048, MAX_DEPTH = 12 };

typedef struct
{
    int32_t x, y;
} point_t;

typedef struct
{
    const mtfont_outline_t *glyph;
    const mtfont_box_t *box;
    int32_t *area;
    int32_t top, bottom;
    unsigned px, grid;
} band_t;

static int32_t scale(int16_t value, unsigned px, unsigned grid)
{
    uint32_t magnitude = value < 0 ? -(int32_t)value : value;
    int32_t v = (int32_t)((magnitude * px * 64 + grid / 2) / grid);
    return value < 0 ? -v : v;
}

static int32_t floor_px(int32_t value)
{
    return (value - (value < 0 ? 63 : 0)) / 64;
}

mtfont_status_t mtfont_measure(const mtfont_face_t *face, const mtfont_outline_t *g, unsigned px,
                               mtfont_box_t *box)
{
    if (!face || !g || !box || !px || px > 1024 || face->units < 16 || face->grid < 16 ||
            g->point_count > MTFONT_MAX_POINTS || g->contour_count > MTFONT_MAX_CONTOURS)
    {
        return MTFONT_INVALID;
    }
    unsigned start = 0;
    for (unsigned i = 0; i < g->contour_count; i++)
    {
        unsigned end = g->ends[i];
        if (end < start || end >= g->point_count ||
                !valid_curves(g->tags + start, end - start + 1))
        {
            return MTFONT_INVALID;
        }
        start = end + 1;
    }
    if (start != g->point_count)
        return MTFONT_INVALID;
    *box = (mtfont_box_t)
    {
        .advance = ((uint32_t)g->advance * px + face->units / 2) / face->units
    };
    if (!g->point_count)
        return MTFONT_OK;
    int16_t x0 = g->x[0], x1 = x0, y0 = g->y[0], y1 = y0;
    for (unsigned i = 0; i < g->point_count; i++)
    {
        if (g->tags[i] > 2)
            return MTFONT_INVALID;
        if (g->x[i] < x0)
            x0 = g->x[i];
        if (g->x[i] > x1)
            x1 = g->x[i];
        if (g->y[i] < y0)
            y0 = g->y[i];
        if (g->y[i] > y1)
            y1 = g->y[i];
    }
    box->left = floor_px(scale(x0, px, face->grid));
    box->top = -floor_px(-scale(y1, px, face->grid));
    box->width = (uint32_t)(-floor_px(-scale(x1, px, face->grid)) - box->left);
    box->height = (uint32_t)(box->top - floor_px(scale(y0, px, face->grid)));
    if (box->width > MTFONT_RASTER_CELLS || box->height > MAX_HEIGHT)
        return MTFONT_CAPACITY;
    return MTFONT_OK;
}

/* Evaluate a line at an interior cut. Most watch glyphs need only a 32-bit
 * product. Larger dimensions use the same rounding with a wider product. */
static int32_t interpolate(int32_t a, int32_t b, int32_t part, int32_t length)
{
    int32_t d = b - a;
    if (!part || !d)
        return a;
    uint32_t step = (uint32_t)(d < 0 ? -d : d);
    uint32_t n = (uint32_t)part, span = (uint32_t)length;
    int32_t dist;
    if ((step | n) < 65536 && span <= 65535)
    {
        dist = (int32_t)((step * n + span / 2) / span);
    }
    else
    {
        dist = (int32_t)(((uint64_t)step * n + span / 2) / span);
    }
    return d < 0 ? a - dist : a + dist;
}

/* The trapezoid to the right of an edge contributes to this pixel and every
 * following one. Store a difference array of twice the signed area. */
static void cell(int32_t *row, int32_t width, int32_t x, int32_t xsum, int32_t dy)
{
    if (x >= width)
        return;
    row[x] += (2 * ONE - xsum) * dy;
    if (x + 1 < width)
        row[x + 1] += xsum * dy;
}

static void span(int32_t *row, int32_t width, point_t a, point_t b, int sign)
{
    if (a.x > b.x)
    {
        point_t temp = a;
        a = b;
        b = temp;
        sign = -sign;
    }
    int32_t x = a.x / ONE, u = a.x % ONE, y = a.y;
    for (int32_t cut = (x + 1) * ONE; cut < b.x; cut += ONE, x++)
    {
        int32_t next = interpolate(a.y, b.y, cut - a.x, b.x - a.x);
        cell(row, width, x, u + ONE, (next - y) * sign);
        y = next;
        u = 0;
    }
    cell(row, width, x, u + b.x - x * ONE, (b.y - y) * sign);
}

static void line(const band_t *band, point_t a, point_t b)
{
    if (a.y == b.y)
        return;
    int sign = 1;
    if (a.y > b.y)
    {
        point_t temp = a;
        a = b;
        b = temp;
        sign = -1;
    }
    if (b.y <= band->top || a.y >= band->bottom)
        return;
    int32_t width = (int32_t)band->box->width;
    point_t p = a;
    if (p.y < band->top)
    {
        p.y = band->top;
        p.x = interpolate(a.x, b.x, p.y - a.y, b.y - a.y);
    }
    int32_t *row = band->area + ((p.y - band->top) / ONE) * width;
    while (p.y < b.y && p.y < band->bottom)
    {
        int32_t cut = (p.y / ONE + 1) * ONE;
        point_t q = b;
        if (cut < b.y)
        {
            q.y = cut;
            q.x = interpolate(a.x, b.x, cut - a.y, b.y - a.y);
        }
        span(row, width, p, q, sign);
        p = q;
        row += width;
    }
}

static point_t midpoint(point_t a, point_t b)
{
    return (point_t)
    {
        (a.x + b.x) / 2, (a.y + b.y) / 2
    };
}

typedef struct
{
    point_t a, b, c, end;
} curve_t;

static bool flat(point_t a, point_t b, point_t c, int limit)
{
    int dx = a.x - 2 * b.x + c.x;
    int dy = a.y - 2 * b.y + c.y;
    return dx >= -limit && dx <= limit && dy >= -limit && dy <= limit;
}

/* Adaptive de Casteljau subdivision with a bounded stack of right branches. */
static void curve(const band_t *band, curve_t one, bool cubic)
{
    curve_t todo[MAX_DEPTH];
    unsigned n = 0;
    for (;;)
    {
        point_t a = one.a, b = one.b, c = one.c, d = one.end;
        if ((a.y < band->bottom || b.y < band->bottom || c.y < band->bottom ||
                d.y < band->bottom) &&
                (a.y > band->top || b.y > band->top || c.y > band->top || d.y > band->top))
        {
            bool simple = cubic ? (flat(a, b, c, 10) && flat(b, c, d, 10)) : flat(a, b, d, 32);
            if (!simple && n < MAX_DEPTH)
            {
                point_t ab = midpoint(a, b);
                if (cubic)
                {
                    point_t bc = midpoint(b, c), cd = midpoint(c, d);
                    point_t abc = midpoint(ab, bc), bcd = midpoint(bc, cd);
                    point_t split = midpoint(abc, bcd);
                    todo[n++] = (curve_t)
                    {
                        split, bcd, cd, d
                    };
                    one = (curve_t)
                    {
                        a, ab, abc, split
                    };
                }
                else
                {
                    point_t bd = midpoint(b, d), split = midpoint(ab, bd);
                    todo[n++] = (curve_t)
                    {
                        split, bd, bd, d
                    };
                    one = (curve_t)
                    {
                        a, ab, ab, split
                    };
                }
                continue;
            }
            line(band, a, d);
        }
        if (!n)
            return;
        one = todo[--n];
    }
}

static point_t point(const band_t *band, unsigned i)
{
    int32_t x = scale(band->glyph->x[i], band->px, band->grid);
    int32_t y = scale(band->glyph->y[i], band->px, band->grid);
    return (point_t)
    {
        (x - 64 * band->box->left) * 4, (64 * band->box->top - y) * 4
    };
}

static void contour(const band_t *band, unsigned i, unsigned stop)
{
    const uint8_t *tags = band->glyph->tags;
    point_t origin = point(band, i);
    if (tags[i] == 1)
    {
        i++;
    }
    else if (tags[stop - 1] == 1)
    {
        origin = point(band, --stop);
    }
    else
    {
        origin = midpoint(origin, point(band, stop - 1));
    }
    point_t pen = origin;
    while (i < stop)
    {
        unsigned tag = tags[i];
        point_t b = point(band, i++);
        if (tag == 1)
        {
            line(band, pen, b);
            pen = b;
        }
        else
        {
            point_t c = tag == 2 ? point(band, i++) : b;
            point_t end = origin;
            if (i < stop)
            {
                end = point(band, i);
                if (tags[i] == 0)
                    end = midpoint(c, end);
                else
                    i++;
            }
            curve(band, (curve_t)
            {
                pen, b, c, end
            }, tag == 2);
            pen = end;
        }
    }
    line(band, pen, origin);
}

mtfont_status_t mtfont_draw(const mtfont_face_t *face, const mtfont_outline_t *g, unsigned px,
                            mtfont_raster_t *work, uint8_t *pixels, size_t capacity,
                            uint32_t stride)
{
    mtfont_box_t box;
    mtfont_status_t status = mtfont_measure(face, g, px, &box);
    if (status != MTFONT_OK)
        return status;
    if (!box.width || !box.height)
        return MTFONT_OK;
    if (!work || !pixels || stride < box.width || stride > capacity / box.height)
    {
        return MTFONT_CAPACITY;
    }
    band_t band = {.glyph = g, .box = &box, .area = work->area, .px = px, .grid = face->grid};
    uint32_t rows = MTFONT_RASTER_CELLS / box.width;
    for (uint32_t y = 0; y < box.height; y += rows)
    {
        uint32_t height = box.height - y;
        if (height > rows)
            height = rows;
        band.top = (int32_t)y * ONE;
        band.bottom = (int32_t)(y + height) * ONE;
        memset(band.area, 0, height * box.width * sizeof(*band.area));
        unsigned first = 0;
        for (unsigned c = 0; c < g->contour_count; c++)
        {
            unsigned stop = g->ends[c] + 1;
            contour(&band, first, stop);
            first = stop;
        }
        const int32_t *area = band.area;
        for (uint32_t j = 0; j < height; j++)
        {
            int32_t sum = 0;
            for (uint32_t x = 0; x < box.width; x++)
            {
                sum += *area++;
                unsigned value = (unsigned)(sum < 0 ? -sum : sum) >> 9;
                pixels[x] = (uint8_t)(value < 255 ? value : 255);
            }
            memset(pixels + box.width, 0, stride - box.width);
            pixels += stride;
        }
    }
    return MTFONT_OK;
}
