#include "mtfont.h"
#include "curves.h"

#include <stdbool.h>
#include <string.h>

#ifdef ESP_PLATFORM
    #include "esp_rom_crc.h"
#endif

enum
{
    HEADER_SIZE = 64,
    RANGE_SIZE = 12,
    CDF_SIZE = 65 * 2,
    MODEL_COUNT = 16,
    SCALE = 12,
    TOTAL = 1 << SCALE,
    MAX_COORD = 16383
};

static uint16_t get16(const uint8_t *p)
{
    return (uint16_t)(p[0] | ((uint16_t)p[1] << 8));
}

static int16_t signed16(const uint8_t *p)
{
    int v = get16(p);
    return (int16_t)(v >= 32768 ? v - 65536 : v);
}

static uint32_t get24(const uint8_t *p)
{
    return get16(p) | ((uint32_t)p[2] << 16);
}

static uint32_t get32(const uint8_t *p)
{
    return get24(p) | ((uint32_t)p[3] << 24);
}

static uint32_t crc32(const uint8_t *data, size_t n)
{
#ifdef ESP_PLATFORM
    /* The length field has already limited the mapping to UINT32_MAX.
     * Reuse the IDF ROM routine for the one full scan of the pack. */
    return esp_rom_crc32_le(0, data, (uint32_t)n);
#else
    uint32_t v = UINT32_MAX;
    while (n--)
    {
        v ^= *data++;
        for (int i = 0; i < 8; i++)
        {
            v = (v >> 1) ^ ((v & 1u) ? UINT32_C(0xedb88320) : 0);
        }
    }
    return ~v;
#endif
}

static bool valid_index(const uint8_t *p, uint32_t count, uint32_t size)
{
    uint32_t prev = get24(p);
    if (prev != 0)
        return false;
    for (uint32_t i = 1; i <= count; i++)
    {
        uint32_t next = get24(p + i * 3);
        if (next <= prev)
            return false;
        prev = next;
    }
    return prev == size;
}

static bool valid_ranges(const mtfont_face_t *face)
{
    const uint8_t *p = face->bytes + face->ranges;
    uint32_t next = 0, first = 0;
    for (uint32_t i = 0; i < face->range_count; i++, p += RANGE_SIZE)
    {
        uint32_t lo = get32(p), hi = get32(p + 4);
        if (lo < first || hi < lo || hi > 0x10ffff || get32(p + 8) != next ||
                (lo <= 0xdfff && hi >= 0xd800))
        {
            return false;
        }
        next += hi - lo + 1;
        first = hi + 1;
    }
    return next == face->glyph_count;
}

static bool valid_cdfs(const uint8_t *p)
{
    for (int i = 0; i < MODEL_COUNT; i++, p += CDF_SIZE)
    {
        if (get16(p) != 0 || get16(p + 128) != TOTAL)
            return false;
        for (int j = 0; j < 128; j += 2)
        {
            if (get16(p + j) > get16(p + j + 2))
                return false;
        }
    }
    return true;
}

mtfont_status_t mtfont_open(mtfont_face_t *face, const void *bytes, size_t length)
{
    if (!face)
        return MTFONT_INVALID;
    *face = (mtfont_face_t)
    {
        0
    };
    const uint8_t *p = bytes;
    if (!p || length < HEADER_SIZE || memcmp(p, "MTF1", 4) || get32(p + 4) != length ||
            get32(p + 8) != crc32(p + 12, length - 12))
    {
        return MTFONT_INVALID;
    }
    mtfont_face_t f = {.bytes = p,
                       .length = length,
                       .units = get16(p + 12),
                       .grid = get16(p + 14),
                       .ascent = signed16(p + 16),
                       .descent = signed16(p + 18),
                       .line_gap = signed16(p + 20),
                       .default_advance = get16(p + 22),
                       .glyph_count = get32(p + 24),
                       .range_count = get32(p + 28),
                       .template_count = get32(p + 32),
                       .ranges = get32(p + 36),
                       .models = get32(p + 40),
                       .templates = get32(p + 44),
                       .index = get32(p + 48),
                       .shapes = get32(p + 52),
                       .records = get32(p + 56),
                       .metadata = get32(p + 60)
                      };
    /* Counts are bounded before doing offset arithmetic. */
    if (f.units < 16 || f.units > 16384 || f.grid < 16 || f.grid > 16384 || f.ascent <= f.descent ||
            f.ascent - f.descent + f.line_gap <= 0 || !f.range_count || f.range_count > f.glyph_count ||
            f.glyph_count > 0x110000 || f.template_count > (1u << 20) || f.ranges != HEADER_SIZE ||
            f.models != f.ranges + f.range_count * RANGE_SIZE ||
            f.templates != f.models + MODEL_COUNT * CDF_SIZE ||
            f.index != f.templates + (f.template_count + 1) * 3 ||
            f.shapes != f.index + (f.glyph_count + 1) * 3 || f.shapes > f.records ||
            f.records > f.metadata || f.metadata > length)
    {
        return MTFONT_INVALID;
    }
    if (!valid_ranges(&f) || !valid_cdfs(p + f.models) ||
            !valid_index(p + f.templates, f.template_count, f.records - f.shapes) ||
            !valid_index(p + f.index, f.glyph_count, f.metadata - f.records))
    {
        return MTFONT_INVALID;
    }
    *face = f;
    return MTFONT_OK;
}

mtfont_status_t mtfont_lookup(const mtfont_face_t *face, uint32_t codepoint, uint32_t *index)
{
    if (!face || !face->bytes || !index)
        return MTFONT_INVALID;
    uint32_t lo = 0, hi = face->range_count;
    while (lo < hi)
    {
        uint32_t mid = lo + (hi - lo) / 2;
        const uint8_t *p = face->bytes + face->ranges + mid * RANGE_SIZE;
        uint32_t first = get32(p);
        if (codepoint < first)
        {
            hi = mid;
        }
        else if (codepoint > get32(p + 4))
        {
            lo = mid + 1;
        }
        else
        {
            *index = get32(p + 8) + codepoint - first;
            return MTFONT_OK;
        }
    }
    return MTFONT_MISSING;
}

typedef struct
{
    const uint8_t *next, *end, *models;
    uint32_t state;
    bool failed;
} reader_t;

static void renormalize(reader_t *r)
{
    while (r->state < TOTAL)
    {
        if (r->next == r->end)
        {
            r->failed = true;
            return;
        }
        r->state = (r->state << 8) | *r->next++;
    }
}

static uint32_t bits(reader_t *r, unsigned width)
{
    uint32_t value = r->state & ((1u << width) - 1);
    r->state >>= width;
    renormalize(r);
    return value;
}

static uint32_t symbol(reader_t *r, unsigned model)
{
    const uint8_t *table = r->models + model * CDF_SIZE;
    uint32_t slot = r->state & (TOTAL - 1);
    /* Upper bound over the 64 lower endpoints, including zero-width cells. */
    unsigned lo = 0;
    for (unsigned step = 32; step; step >>= 1)
    {
        if (get16(table + 2 * (lo + step)) <= slot)
            lo += step;
    }
    uint32_t start = get16(table + 2 * lo);
    uint32_t freq = get16(table + 2 * (lo + 1)) - start;
    r->state = (r->state >> SCALE) * freq + slot - start;
    renormalize(r);
    return lo;
}

static int delta(reader_t *r, unsigned mode, const uint8_t **src, const uint8_t *end)
{
    if (!mode)
        return 0;
    const uint8_t *p = *src;
    if (p == end)
    {
        r->failed = true;
        return 0;
    }
    int v = *p++;
    if (v == 128)
    {
        if (end - p < 2)
        {
            r->failed = true;
            return 0;
        }
        v = signed16(p);
        p += 2;
    }
    else if (v > 128)
    {
        v -= 256;
    }
    *src = p;
    if (mode == 15)
        return v;

    uint32_t z = symbol(r, mode + 1);
    if (z == 63)
    {
        z = bits(r, 9);
        z |= bits(r, 8) << 9;
    }
    else if (mode > 6)
    {
        z = (z << (mode - 6)) | bits(r, mode - 6);
    }
    return v + ((z & 1) ? -1 - (int)(z >> 1) : (int)(z >> 1));
}

static bool put_point(mtfont_outline_t *out, int x, int y, unsigned tag)
{
    if (x < -MAX_COORD || x > MAX_COORD || y < -MAX_COORD || y > MAX_COORD || tag > 2)
    {
        return false;
    }
    unsigned i = out->point_count++;
    out->x[i] = (int16_t)x;
    out->y[i] = (int16_t)y;
    out->tags[i] = (uint8_t)tag;
    return true;
}

static bool contour(const mtfont_face_t *face, reader_t *r, mtfont_outline_t *out)
{
    unsigned width = symbol(r, 1);
    if (width > 20)
        return false;
    uint32_t rank = bits(r, width > 12 ? 12 : width);
    if (width > 12)
        rank |= bits(r, width - 12) << 12;
    rank += (1u << width) - 1;
    if (r->failed || rank >= face->template_count)
        return false;

    const uint8_t *idx = face->bytes + face->templates + 3 * rank;
    const uint8_t *p = face->bytes + face->shapes + get24(idx);
    const uint8_t *end = face->bytes + face->shapes + get24(idx + 3);
    if (end - p < 2)
        return false;
    unsigned n = get16(p);
    const uint8_t *tags = p + 2;
    unsigned tag_bytes = (n + 3) / 4;
    unsigned start = out->point_count;
    if (start + (n ? n : 4) > MTFONT_MAX_POINTS || end - tags < (ptrdiff_t)tag_bytes)
    {
        return false;
    }
    p = tags + tag_bytes;

    int x = 0, y = 0;
    for (unsigned i = 0; i < (n ? n : 2); i++)
    {
        if (p == end)
            return false;
        unsigned modes = *p++;
        int dx = delta(r, modes & 15, &p, end);
        int dy = delta(r, modes >> 4, &p, end);
        if (r->failed)
            return false;
        if (!n && i == 1)
        {
            if (!put_point(out, x + dx, y, 1) || !put_point(out, x + dx, y + dy, 1) ||
                    !put_point(out, x, y + dy, 1))
                return false;
        }
        else
        {
            x += dx;
            y += dy;
            unsigned tag = n ? (tags[i / 4] >> (2 * (i % 4))) & 3u : 1u;
            if (!put_point(out, x, y, tag))
                return false;
        }
    }
    if (p != end || !valid_curves(out->tags + start, n))
        return false;
    out->ends[out->contour_count++] = out->point_count - 1;
    return true;
}

mtfont_status_t mtfont_decode(const mtfont_face_t *face, uint32_t index, mtfont_outline_t *out)
{
    if (!face || !face->bytes || !out || index >= face->glyph_count)
        return MTFONT_INVALID;
    const uint8_t *idx = face->bytes + face->index + 3 * index;
    const uint8_t *p = face->bytes + face->records + get24(idx);
    const uint8_t *end = face->bytes + face->records + get24(idx + 3);
    if (end - p < 3 || (p[2] & 0xe0))
        return MTFONT_INVALID;
    out->point_count = out->contour_count = 0;
    out->advance = face->default_advance;
    if (p[2] & 0x10)
    {
        if (end - p < 5)
            return MTFONT_INVALID;
        end -= 2;
        out->advance = get16(end);
    }
    reader_t r = {p + 3, end, face->bytes + face->models, get24(p) & 0xfffff, false};
    if (r.state < TOTAL)
        return MTFONT_INVALID;
    unsigned count = symbol(&r, 0);
    if (count == 63)
        count = bits(&r, 8);
    for (unsigned i = 0; i < count; i++)
    {
        if (!contour(face, &r, out))
            return MTFONT_INVALID;
    }
    return !r.failed && r.next == r.end && r.state == TOTAL ? MTFONT_OK : MTFONT_INVALID;
}
