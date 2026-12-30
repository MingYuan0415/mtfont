/* FreeType-facing helpers for the offline Python tools. */
#include "mtfont_render.h"
#include <ft2build.h>
#include FT_FREETYPE_H
#include FT_OUTLINE_H

#include FT_MULTIPLE_MASTERS_H
#include <string.h>
#include <limits.h>
#include <stdlib.h>
#include <math.h>

typedef struct
{
    FT_Vector points[MTFONT_MAX_POINTS];
    short ends[MTFONT_MAX_CONTOURS];
    unsigned char tags[MTFONT_MAX_POINTS];
    FT_Outline shape;
} reference_t;

typedef struct
{
    FT_Library lib;
    FT_Face src;
    reference_t reference;
    mtfont_raster_t raster;
} mt_host_t;

mt_host_t *mt_host_create(void)
{
    mt_host_t *ctx = calloc(1, sizeof *ctx);
    if (!ctx || FT_Init_FreeType(&ctx->lib))
    {
        free(ctx);
        return NULL;
    }
    return ctx;
}

void mt_host_destroy(mt_host_t *ctx)
{
    if (ctx)
    {
        if (ctx->src)
            FT_Done_Face(ctx->src);
        FT_Done_FreeType(ctx->lib);
        free(ctx);
    }
}

static int set_weight(mt_host_t *ctx, int weight)
{
    FT_MM_Var *mm;
    if (FT_Get_MM_Var(ctx->src, &mm))
        return 0;
    FT_Fixed *coords = calloc(mm->num_axis, sizeof *coords);
    int found = 0;
    if (coords)
    {
        for (unsigned i = 0; i < mm->num_axis; i++)
        {
            const FT_Var_Axis *a = &mm->axis[i];
            coords[i] = a->def;
            if (a->tag == FT_MAKE_TAG('w', 'g', 'h', 't') && weight > 0 && weight <= 1000)
            {
                coords[i] = (FT_Fixed)weight * 65536;
                found = a->minimum <= coords[i] && coords[i] <= a->maximum;
            }
        }
        if (found && FT_Set_Var_Design_Coordinates(ctx->src, mm->num_axis, coords))
            found = 0;
        free(coords);
    }
    FT_Done_MM_Var(ctx->lib, mm);
    return found;
}

/* Keep data alive until mt_host_destroy. One source per context. */
const char *mt_source_open(mt_host_t *ctx, const uint8_t *data, size_t size, int weight,
                           int32_t metrics[4])
{
    if (ctx->src || !size || size > LONG_MAX ||
            FT_New_Memory_Face(ctx->lib, data, (FT_Long)size, 0, &ctx->src))
    {
        return "cannot open font";
    }
    FT_Face src = ctx->src;
    if (!FT_IS_SCALABLE(src) || FT_Select_Charmap(src, FT_ENCODING_UNICODE))
    {
        return "a scalable font with a Unicode character map is required";
    }
    if (weight && !set_weight(ctx, weight))
        return "missing wght axis or weight out of range";
    metrics[0] = src->units_per_EM;
    metrics[1] = src->ascender;
    metrics[2] = src->descender;
    metrics[3] = src->height - src->ascender + src->descender;
    return NULL;
}

uint32_t mt_source_next(mt_host_t *ctx, uint32_t previous)
{
    FT_UInt idx;
    FT_ULong cp = previous == UINT32_MAX ? FT_Get_First_Char(ctx->src, &idx)
                  : FT_Get_Next_Char(ctx->src, previous, &idx);
    return idx && cp <= 0x10ffff ? (uint32_t)cp : UINT32_MAX;
}

const char *mt_source_glyph(mt_host_t *ctx, uint32_t cp, mtfont_outline_t *out)
{
    FT_Face src = ctx->src;
    FT_UInt id = FT_Get_Char_Index(src, cp);
    if (!id)
        return "missing code point";
    if (FT_Load_Glyph(src, id,
                      FT_LOAD_NO_SCALE | FT_LOAD_NO_HINTING | FT_LOAD_NO_BITMAP |
                      FT_LOAD_NO_AUTOHINT))
        return "cannot load outline";
    FT_GlyphSlot slot = src->glyph;
    if (slot->format != FT_GLYPH_FORMAT_OUTLINE)
        return "unsupported glyph format";
    FT_Outline *s = &slot->outline;
    if ((unsigned)s->n_points > MTFONT_MAX_POINTS ||
            (unsigned)s->n_contours > MTFONT_MAX_CONTOURS || slot->advance.x < 0 ||
            slot->advance.x > UINT16_MAX)
    {
        return "glyph exceeds point, contour or advance limit";
    }
    out->advance = (uint16_t)slot->advance.x;
    out->point_count = (uint16_t)s->n_points;
    out->contour_count = (uint16_t)s->n_contours;
    for (unsigned i = 0; i < out->point_count; i++)
    {
        const FT_Vector v = s->points[i];
        if (v.x < INT16_MIN || v.x > INT16_MAX || v.y < INT16_MIN || v.y > INT16_MAX)
        {
            return "source coordinate exceeds 16 bits";
        }
        out->x[i] = (int16_t)v.x;
        out->y[i] = (int16_t)v.y;
        out->tags[i] = (uint8_t)FT_CURVE_TAG(s->tags[i]);
    }
    for (unsigned i = 0; i < out->contour_count; i++)
    {
        out->ends[i] = (uint16_t)s->contours[i];
    }
    return NULL;
}

/* FreeType outlines use 26.6 pixel coordinates. Round signed values symmetrically. */
static FT_Pos scale(int16_t value, unsigned px, int32_t grid)
{
    int64_t v = (int64_t)value * px * 64;
    return (FT_Pos)((v + (v < 0 ? -grid / 2 : grid / 2)) / grid);
}

static int32_t floor_px(FT_Pos v)
{
    return (int32_t)((v - (v < 0 ? 63 : 0)) / 64);
}

static mtfont_status_t reference_measure(const mtfont_face_t *face, const mtfont_outline_t *glyph,
        unsigned px, reference_t *work, mtfont_box_t *box)
{
    if (!face || !glyph || !work || !box || !px || px > 1024 || face->grid < 16 ||
            face->units < 16 || glyph->point_count > MTFONT_MAX_POINTS ||
            glyph->contour_count > MTFONT_MAX_CONTOURS)
    {
        return MTFONT_INVALID;
    }
    unsigned first = 0;
    for (unsigned c = 0; c < glyph->contour_count; c++)
    {
        unsigned end = glyph->ends[c];
        if (end < first || end >= glyph->point_count)
            return MTFONT_INVALID;
        work->ends[c] = (short)end;
        first = end + 1;
    }
    if (first != glyph->point_count)
        return MTFONT_INVALID;
    for (unsigned i = 0; i < glyph->point_count; i++)
    {
        if (glyph->tags[i] > 2)
            return MTFONT_INVALID;
        work->tags[i] = glyph->tags[i];
        work->points[i].x = scale(glyph->x[i], px, face->grid);
        work->points[i].y = scale(glyph->y[i], px, face->grid);
    }
    /* The signedness of FT_Outline's tags and contour indices varies by version. */
    work->shape = (FT_Outline)
    {
        .n_points = glyph->point_count,
        .n_contours = glyph->contour_count,
        .points = work->points,
        .tags = (void *)work->tags,
        .contours = (void *)work->ends
    };
    *box =
        (mtfont_box_t)
    {
        .advance = ((uint32_t)glyph->advance * px + face->units / 2) / face->units
    };
    if (!glyph->point_count)
        return MTFONT_OK;
    FT_BBox bounds;
    FT_Outline_Get_CBox(&work->shape, &bounds);
    int32_t bottom = floor_px(bounds.yMin);
    box->left = floor_px(bounds.xMin);
    box->top = -floor_px(-bounds.yMax);
    box->width = (uint32_t)(-floor_px(-bounds.xMax) - box->left);
    box->height = (uint32_t)(box->top - bottom);
    FT_Outline_Translate(&work->shape, -(FT_Pos)box->left * 64, -(FT_Pos)bottom * 64);
    return MTFONT_OK;
}

mtfont_status_t mt_host_measure(mt_host_t *ctx, uint16_t units, uint16_t grid,
                                const mtfont_outline_t *glyph, unsigned px, mtfont_box_t *box,
                                int reference)
{
    mtfont_face_t face = {.units = units, .grid = grid};
    return reference ? reference_measure(&face, glyph, px, &ctx->reference, box)
           : mtfont_measure(&face, glyph, px, box);
}

mtfont_status_t mt_host_draw(mt_host_t *ctx, uint16_t units, uint16_t grid,
                             const mtfont_outline_t *glyph, unsigned px, const mtfont_box_t *box,
                             int reference, uint8_t *out, size_t size)
{
    if (!reference)
    {
        mtfont_face_t face = {.units = units, .grid = grid};
        return mtfont_draw(&face, glyph, px, &ctx->raster, out, size, box->width);
    }
    if (!box->width || !box->height)
        return MTFONT_OK;
    if (!out || box->width > INT_MAX || box->width > size / box->height)
        return MTFONT_CAPACITY;
    FT_Bitmap bitmap = {.width = box->width,
                        .rows = box->height,
                        .pitch = (int)box->width,
                        .pixel_mode = FT_PIXEL_MODE_GRAY,
                        .num_grays = 256,
                        .buffer = out
                       };
    memset(out, 0, (size_t)box->width * box->height);
    return FT_Outline_Get_Bitmap(ctx->lib, &ctx->reference.shape, &bitmap) ? MTFONT_RASTER_ERROR
           : MTFONT_OK;
}

size_t mt_host_face_size(void)
{
    return sizeof(mtfont_face_t);
}

size_t mt_host_outline_size(void)
{
    return sizeof(mtfont_outline_t);
}

/* Score all templates sharing the same tag sequence. Rows contain absolute
 * coordinates, with implicit rectangle corners omitted. Fields contain the
 * reference column (-1 for origin), prediction and residual model. */
int mt_host_match(size_t rows, size_t width, size_t count, const int32_t *samples,
                  const int32_t *fields, const double *prior, const double *rates,
                  double *costs, int32_t *indices)
{
    if (!count || count > INT32_MAX || !width || width > 2 * MTFONT_MAX_POINTS)
        return 1;
    /* Validate metadata once so the inner loop only accumulates costs. */
    for (size_t t = 0; t < count * width; ++t)
    {
        int32_t ref = fields[3 * t], guess = fields[3 * t + 1], mode = fields[3 * t + 2];
        if (ref < -1 || (ref >= 0 && (size_t)ref >= t % width) || guess < -32768 ||
                guess > 32767 || mode < 0 || mode > 15)
            return 1;
    }
    for (size_t r = 0; r < rows; ++r)
    {
        double best = INFINITY, second = INFINITY;
        int32_t bi = -1, si = -1;
        for (int32_t p = 0; p < (int32_t)count; ++p)
        {
            double cost = prior[p];
            const int32_t *s = samples + r * width;
            const int32_t *f = fields + (size_t)p * width * 3;
            /* Rates are nonnegative. Ascending indices break ties. */
            for (size_t j = 0; j < width && cost < second; ++j)
            {
                int64_t base = f[3 * j] < 0 ? 0 : s[f[3 * j]];
                int64_t d = (int64_t)s[j] - base - f[3 * j + 1];
                int64_t k = d >= 0 ? 2 * d : -2 * d - 1;
                cost += rates[f[3 * j + 2] * 1024 + (k > 1023 ? 1023 : k)];
            }
            if (cost < best)
            {
                second = best;
                si = bi;
                best = cost;
                bi = p;
            }
            else if (cost < second)
            {
                second = cost;
                si = p;
            }
        }
        costs[2 * r] = best;
        costs[2 * r + 1] = second;
        indices[2 * r] = bi;
        indices[2 * r + 1] = si;
    }
    return 0;
}
