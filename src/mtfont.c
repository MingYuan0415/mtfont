#include "mtfont_internal.h"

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
    GUIDE_SIZE = 128,
    BLOCK_SIZE = 16,
    ANCHOR_FIRST = 223,
    MEDIUM = 254,
    WIDE = 255,
    BIAS = 64,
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

static bool valid_cdfs(const uint8_t *p, bool compact)
{
    const uint8_t *guide = p + MODEL_COUNT * CDF_SIZE;
    for (int i = 0; i < MODEL_COUNT; i++, p += CDF_SIZE)
    {
        if (get16(p) != 0 || get16(p + 128) != TOTAL)
            return false;
        for (int j = 0; j < 128; j += 2)
        {
            if (get16(p + j) > get16(p + j + 2))
                return false;
        }
        if (compact)
        {
            for (unsigned j = 0; j < GUIDE_SIZE; j++)
            {
                unsigned k = *guide++;
                unsigned slot = j * (TOTAL / GUIDE_SIZE);
                if (k >= 64 || get16(p + 2 * k) > slot || get16(p + 2 * k + 2) <= slot)
                    return false;
            }
        }
    }
    return true;
}

/* Block offsets have already been checked. MTF2 stores a byte length per
 * glyph or a zero marker and 16-bit lengths for the entire block. */
static bool valid_blocks(const mtfont_face_t *f)
{
    const uint8_t *idx = f->bytes + f->index;
    const uint8_t *base = f->bytes + f->records;
    for (uint32_t i = 0; i < f->glyph_count; i += BLOCK_SIZE, idx += 3)
    {
        const uint8_t *p = base + get24(idx);
        const uint8_t *end = base + get24(idx + 3);
        unsigned count = f->glyph_count - i;
        if (count > BLOCK_SIZE)
            count = BLOCK_SIZE;
        bool wide = *p == 0;
        p += wide;
        unsigned width = wide ? 2 : 1;
        if ((size_t)(end - p) < count * width)
            return false;
        uint32_t size = 0;
        for (unsigned j = 0; j < count; j++, p += width)
        {
            unsigned len = wide ? get16(p) : *p;
            if (!len)
                return false;
            size += len;
        }
        if ((size_t)(end - p) != size)
            return false;
    }
    return true;
}

/* The fixed-width fields follow wire order. On little-endian targets with
 * no intervening padding, a single copy also works on unaligned mappings.
 * Other layouts use the same byte readers as the variable-length sections. */
static void read_header(mtfont_face_t *face, const uint8_t *p)
{
#if defined(__BYTE_ORDER__) && defined(__ORDER_LITTLE_ENDIAN__) && \
    __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
    const size_t first = offsetof(mtfont_face_t, units);
    const size_t end = offsetof(mtfont_face_t, metadata) + sizeof(face->metadata);
    if (end - first == HEADER_SIZE - 12)
    {
        memcpy((unsigned char *)face + first, p + 12, HEADER_SIZE - 12);
        return;
    }
#endif
    face->units = get16(p + 12);
    face->grid = get16(p + 14);
    face->ascent = signed16(p + 16);
    face->descent = signed16(p + 18);
    face->line_gap = signed16(p + 20);
    face->default_advance = get16(p + 22);
    face->glyph_count = get32(p + 24);
    face->range_count = get32(p + 28);
    face->template_count = get32(p + 32);
    face->ranges = get32(p + 36);
    face->models = get32(p + 40);
    face->templates = get32(p + 44);
    face->index = get32(p + 48);
    face->shapes = get32(p + 52);
    face->records = get32(p + 56);
    face->metadata = get32(p + 60);
}

mtfont_status_t mtfont_open(mtfont_face_t *face, const void *bytes, size_t length)
{
    if (!face)
        return MTFONT_INVALID;
    const uint8_t *p = bytes;
    if (!p || length < HEADER_SIZE || memcmp(p, "MTF", 3) ||
            (p[3] != '1' && p[3] != '2') || get32(p + 4) != length ||
            get32(p + 8) != crc32(p + 12, length - 12))
    {
        goto invalid;
    }
    face->bytes = p;
    face->length = length;
    read_header(face, p);
    bool compact = p[3] == '2';
    /* Bound counts before computing any section offsets. */
    if (face->units < 16 || face->units > 16384 || face->grid < 16 || face->grid > 16384 ||
            face->ascent <= face->descent || face->ascent - face->descent + face->line_gap <= 0 ||
            !face->range_count || face->range_count > face->glyph_count ||
            face->glyph_count > 0x110000 || face->template_count > (1u << 20))
        goto invalid;
    uint32_t blocks = compact ? (face->glyph_count + BLOCK_SIZE - 1) / BLOCK_SIZE : face->glyph_count;
    if (face->ranges != HEADER_SIZE || face->models != face->ranges + face->range_count * RANGE_SIZE ||
            face->templates != face->models + MODEL_COUNT * (CDF_SIZE + (compact ? GUIDE_SIZE : 0)) ||
            face->index != face->templates + (face->template_count + 1) * 3 ||
            face->shapes != face->index + (blocks + 1) * 3 || face->shapes > face->records ||
            face->records > face->metadata || face->metadata > length)
    {
        goto invalid;
    }
    if (!valid_ranges(face) || !valid_cdfs(p + face->models, compact) ||
            !valid_index(p + face->templates, face->template_count, face->records - face->shapes) ||
            !valid_index(p + face->index, blocks, face->metadata - face->records) ||
            (compact && !valid_blocks(face)))
    {
        goto invalid;
    }
    return MTFONT_OK;

invalid:
    *face = (mtfont_face_t)
    {
        0
    };
    return MTFONT_INVALID;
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
    const uint8_t *next, *end, *models, *guide;
    const uint8_t *prediction, *limit;
    uint32_t state;
    uint8_t direct;
    bool failed;
} reader_t;

MTFONT_INLINE void renormalize(reader_t *r)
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
    /* Each guide entry names the symbol covering the first slot of a
     * 32-slot bucket. Skip zero-width symbols as well as shorter intervals. */
    unsigned lo = r->guide ? r->guide[model * GUIDE_SIZE + slot / (TOTAL / GUIDE_SIZE)] : 0;
    uint32_t start = get16(table + 2 * lo);
    uint32_t end = get16(table + 2 * (lo + 1));
    while (end <= slot)
    {
        lo++;
        start = end;
        end = get16(table + 2 * (lo + 1));
    }
    uint32_t freq = end - start;
    r->state = (r->state >> SCALE) * freq + slot - start;
    renormalize(r);
    return lo;
}

static int coordinate(reader_t *r, unsigned mode, int base, const int16_t *points, unsigned used)
{
    if (!mode)
        return base;
    const uint8_t *p = r->prediction;
    if (p == r->limit)
        goto invalid;
    int v = *p++;
    if (r->guide && v >= ANCHOR_FIRST && v < MEDIUM)
    {
        /* The physical point index is relative to this component. Anchor
         * zero resets one axis to the origin. Prefixes cannot be chained. */
        unsigned anchor = (unsigned)v - ANCHOR_FIRST;
        if (anchor > used || p == r->limit || (*p >= ANCHOR_FIRST && *p < MEDIUM))
            goto invalid;
        base = anchor ? points[anchor - 1] : 0;
        v = *p++;
    }
    if (v == (r->guide ? WIDE : 128))
    {
        if (r->limit - p < 2)
            goto invalid;
        v = signed16(p);
        p += 2;
    }
    else if (r->guide)
    {
        if (v == MEDIUM)
        {
            if (p == r->limit)
                goto invalid;
            v = ANCHOR_FIRST + *p++;
        }
        v -= BIAS;
    }
    else if (v > 128)
        v -= 256;
    r->prediction = p;
    v += base;
    if (mode == 15)
        return v;

    uint32_t z = symbol(r, mode + 1);
    if (z == 63)
    {
        z = bits(r, 9);
        z |= bits(r, 8) << 9;
    }
    else if (mode > r->direct)
    {
        z = (z << (mode - r->direct)) | bits(r, mode - r->direct);
    }
    return v + ((int)(z >> 1) ^ -(int)(z & 1u));
invalid:
    r->failed = true;
    return 0;
}

static bool put_point(mtfont_outline_t *out, int x, int y, unsigned tag)
{
    if (x < -MAX_COORD || x > MAX_COORD || y < -MAX_COORD || y > MAX_COORD)
    {
        return false;
    }
    unsigned i = out->point_count++;
    out->x[i] = (int16_t)x;
    out->y[i] = (int16_t)y;
    out->tags[i] = (uint8_t)tag;
    return true;
}

static bool contour(reader_t *r, mtfont_outline_t *out, unsigned first)
{
    const uint8_t *p = r->prediction;
    unsigned n = r->guide ? *p++ : 255;
    if (n == 255)
    {
        if (r->limit - p < 2)
            return false;
        n = get16(p);
        p += 2;
    }
    const uint8_t *tags = p;
    unsigned tag_bytes = (n + 3) / 4;
    unsigned start = out->point_count;
    if (out->contour_count == MTFONT_MAX_CONTOURS ||
            start + (n ? n : 4) > MTFONT_MAX_POINTS || r->limit - tags < (ptrdiff_t)tag_bytes)
        return false;
    r->prediction = tags + tag_bytes;

    unsigned mask = 0;
    int x = 0, y = 0;
    for (unsigned i = 0; i < (n ? n : 2); i++)
    {
        if (r->prediction == r->limit)
            return false;
        unsigned modes = *r->prediction++;
        unsigned used = start + i - first;
        int u = coordinate(r, modes & 15, x, out->x + first, used);
        int v = coordinate(r, modes >> 4, y, out->y + first, used);
        if (r->failed)
            return false;
        if (!n && i == 1)
        {
            if (!put_point(out, u, y, 1) || !put_point(out, u, v, 1) || !put_point(out, x, v, 1))
                return false;
        }
        else
        {
            unsigned tag = n ? (tags[i / 4] >> (2 * (i % 4))) & 3u : 1u;
            mask |= tag;
            if (!put_point(out, u, v, tag))
                return false;
        }
        x = u;
        y = v;
    }
    /* Quadratic and on-curve tags need no additional pairing checks. */
    if (mask > 1 && !valid_curves(out->tags + start, n))
        return false;
    out->ends[out->contour_count++] = out->point_count - 1;
    return true;
}

static bool component(const mtfont_face_t *face, reader_t *r, mtfont_outline_t *out)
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
    r->prediction = face->bytes + face->shapes + get24(idx);
    r->limit = face->bytes + face->shapes + get24(idx + 3);
    unsigned first = out->point_count;
    do
    {
        if (!contour(r, out, first))
            return false;
    }
    while (r->guide && r->prediction < r->limit);
    return r->prediction == r->limit;
}

/* All lengths and their sums were checked at open. Skip at most fifteen
 * lengths, without touching the entropy streams of preceding glyphs. */
static const uint8_t *block_glyph(const mtfont_face_t *face, uint32_t index, const uint8_t **end)
{
    unsigned block = index / BLOCK_SIZE;
    unsigned count = face->glyph_count - block * BLOCK_SIZE;
    if (count > BLOCK_SIZE)
        count = BLOCK_SIZE;
    const uint8_t *idx = face->bytes + face->index + 3 * block;
    const uint8_t *p = face->bytes + face->records + get24(idx);
    bool wide = *p == 0;
    p += wide;
    unsigned width = wide ? 2 : 1;
    const uint8_t *data = p + count * width;
    for (unsigned i = 0; i < index % BLOCK_SIZE; i++, p += width)
        data += wide ? get16(p) : *p;
    *end = data + (wide ? get16(p) : *p);
    return data;
}

mtfont_status_t mtfont_decode(const mtfont_face_t *face, uint32_t index, mtfont_outline_t *out)
{
    if (!face || !face->bytes || !out || index >= face->glyph_count)
        return MTFONT_INVALID;
    bool compact = face->bytes[3] == '2';
    const uint8_t *p, *end;
    if (compact)
        p = block_glyph(face, index, &end);
    else
    {
        const uint8_t *idx = face->bytes + face->index + 3 * index;
        p = face->bytes + face->records + get24(idx);
        end = face->bytes + face->records + get24(idx + 3);
    }
    unsigned prefix = compact ? 2 : 3;
    if (end - p < (ptrdiff_t)prefix)
        return MTFONT_INVALID;
    uint32_t flag = compact ? 0x8000 : 0x100000;
    uint32_t state = compact ? get16(p) : get24(p);
    p += prefix;
    out->point_count = out->contour_count = 0;
    out->advance = face->default_advance;
    if (state & flag)
    {
        if (end - p < 2)
            return MTFONT_INVALID;
        state ^= flag;
        end -= 2;
        out->advance = get16(end);
    }
    /* A compact state in [128,4096) needs exactly one more byte. */
    if (state < (compact ? 128u : TOTAL) || state >= flag)
        return MTFONT_INVALID;
    const uint8_t *models = face->bytes + face->models;
    reader_t r = {.next = p, .end = end, .models = models,
                  .guide = compact ? models + MODEL_COUNT * CDF_SIZE : NULL,
                  .direct = compact ? 10 : 6, .state = state
                 };
    renormalize(&r);
    if (r.failed)
        return MTFONT_INVALID;
    unsigned count = symbol(&r, 0);
    if (count == 63)
        count = bits(&r, 8);
    for (unsigned i = 0; i < count; i++)
    {
        if (!component(face, &r, out))
            return MTFONT_INVALID;
    }
    return !r.failed && r.next == r.end && r.state == TOTAL ? MTFONT_OK : MTFONT_INVALID;
}
