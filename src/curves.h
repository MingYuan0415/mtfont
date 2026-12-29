#ifndef MTFONT_CURVES_H
#define MTFONT_CURVES_H

#include <stdbool.h>
#include <stdint.h>

static inline bool valid_curves(const uint8_t *tags, unsigned n)
{
    for (unsigned i = 0; i < n; i++)
    {
        if (tags[i] != 2)
            continue;
        if (tags[0] != 1 || !i || i + 1 >= n || tags[i - 1] != 1 || tags[i + 1] != 2 ||
                tags[(i + 2) % n] != 1)
        {
            return false;
        }
        i++;
    }
    return true;
}

#endif
