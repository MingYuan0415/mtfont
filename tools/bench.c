#include "mtfont_render.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define MAX_FILE_BYTES ((size_t)64 * 1024 * 1024)

static int number(const char *text, int maximum, int *out)
{
    int value = 0;
    for (; *text; ++text)
    {
        if (*text < '0' || *text > '9')
            return 0;
        value = value * 10 + (*text - '0');
        if (value > maximum)
            return 0;
    }
    *out = value;
    return value >= 1;
}

static uint8_t *load_file(const char *path, size_t *length)
{
    FILE *file = fopen(path, "rb");
    long end;
    size_t got;
    uint8_t *bytes = NULL;
    if (file == NULL)
    {
        fprintf(stderr, "bench: cannot open %s: %s\n", path, strerror(errno));
        return NULL;
    }
    if (fseek(file, 0, SEEK_END) != 0 || (end = ftell(file)) < 0 ||
            (unsigned long)end > MAX_FILE_BYTES)
    {
        fprintf(stderr, "bench: cannot size %s (maximum 64 MiB)\n", path);
        fclose(file);
        return NULL;
    }
    *length = (size_t)end;
    if (fseek(file, 0, SEEK_SET) == 0)
        bytes = malloc(*length != 0 ? *length : 1);
    got = bytes != NULL ? fread(bytes, 1, *length, file) : 0;
    if (fclose(file) != 0 || bytes == NULL || got != *length)
    {
        fprintf(stderr, "bench: read error on %s\n", path);
        free(bytes);
        return NULL;
    }
    return bytes;
}

int main(int argc, char **argv)
{
    int passes = 3, pass, px = 0;
    size_t size;
    uint8_t *bytes;
    mtfont_face_t face;
    mtfont_outline_t outline;
    mtfont_status_t status;
    mtfont_raster_t raster;
    uint8_t *pixels = NULL;
    size_t capacity = 0;
    uint32_t max_area = 0;
    uint32_t glyphs, index;
    unsigned long long points = 0, contours = 0;
    unsigned int max_points = 0, max_contours = 0;
    clock_t begin, finish;
    double mean_us = 0.0;
    if (argc < 2 || argc > 4)
    {
        fprintf(stderr, "usage: %s FILE.mtf [repetitions 1..1000 [pixels 1..1024]]\n", argv[0]);
        return 2;
    }
    if (argc >= 3 && !number(argv[2], 1000, &passes))
    {
        fprintf(stderr, "bench: repetitions must be an integer from 1 to 1000\n");
        return 2;
    }
    if (argc == 4 && !number(argv[3], 1024, &px))
    {
        fprintf(stderr, "bench: size must be an integer from 1 to 1024\n");
        return 2;
    }
    bytes = load_file(argv[1], &size);
    if (bytes == NULL)
        return 1;
    status = mtfont_open(&face, bytes, size);
    if (status != MTFONT_OK)
    {
        fprintf(stderr, "bench: open %s failed (status %d)\n", argv[1], (int)status);
        free(bytes);
        return 1;
    }
    glyphs = face.glyph_count;
    if (px)
    {
        /* Reuse one output buffer so no allocation is timed. */
        capacity = 2048u * 2048u;
        pixels = malloc(capacity);
        if (!pixels)
        {
            fprintf(stderr, "bench: cannot allocate pixel buffer\n");
            free(bytes);
            return 1;
        }
    }
    begin = clock();
    for (pass = 0; pass < passes; ++pass)
    {
        for (index = 0; index < glyphs; ++index)
        {
            status = mtfont_decode(&face, index, &outline);
            if (status != MTFONT_OK)
            {
                fprintf(stderr, "bench: decode glyph %lu failed (status %d)\n",
                        (unsigned long)index, (int)status);
                free(pixels);
                free(bytes);
                return 1;
            }
            if (px)
            {
                mtfont_box_t box;
                if (mtfont_measure(&face, &outline, (unsigned)px, &box) != MTFONT_OK ||
                        mtfont_draw(&face, &outline, (unsigned)px, &raster, pixels, capacity,
                                    box.width) != MTFONT_OK)
                {
                    fprintf(stderr, "bench: raster failed for glyph %lu\n", (unsigned long)index);
                    free(pixels);
                    free(bytes);
                    return 1;
                }
                if (box.width * box.height > max_area)
                    max_area = box.width * box.height;
            }
            if (pass == 0)
            {
                points += outline.point_count;
                contours += outline.contour_count;
                if (outline.point_count > max_points)
                    max_points = outline.point_count;
                if (outline.contour_count > max_contours)
                    max_contours = outline.contour_count;
            }
        }
    }
    finish = clock();
    free(pixels);
    if (begin == (clock_t) -1 || finish == (clock_t) -1)
    {
        fprintf(stderr, "bench: clock failed\n");
        free(bytes);
        return 1;
    }
    if (glyphs != 0)
        mean_us = ((double)finish - (double)begin) * 1000000.0 /
                  ((double)CLOCKS_PER_SEC * (double)glyphs * (double)passes);
    printf("{\"glyphs\":%lu,\"points\":%llu,\"contours\":%llu,"
           "\"max_points\":%u,\"max_contours\":%u,\"passes\":%d,"
           "\"file_bytes\":%zu,\"scratch_bytes\":%zu,\"mean_us\":%.3f,"
           "\"px\":%d,\"raster_bytes\":%zu,\"max_bitmap_bytes\":%lu}\n",
           (unsigned long)glyphs, points, contours, max_points, max_contours, passes, size,
           sizeof(mtfont_outline_t), mean_us, px, px ? sizeof(raster) : (size_t)0,
           (unsigned long)max_area);
    free(bytes);
    return 0;
}
