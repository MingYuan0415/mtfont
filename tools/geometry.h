/* Internal geometry of the optional host encoder. All distances are in grid units. */
#ifndef MTFONT_GEOMETRY_H
#define MTFONT_GEOMETRY_H

#include "mtfont.h"
#include <math.h>
#include <stdbool.h>

#define MT_FIT_CONTROLS 7
#define MT_FIT_VERTICES (MT_FIT_CONTROLS + 2)

typedef int32_t vertex_t[3]; /* x, y, outline tag, with -1 marking a removed control */

typedef struct vector
{
    double v[2];
} vector_t;

typedef struct curve
{
    int count;
    vector_t points[MT_FIT_VERTICES]; /* start, consecutive controls, end */
} curve_t;

typedef struct bounds
{
    int low[2];
    int high[2];
} bounds_t;

static inline vector_t _geo_vertex(const vertex_t point, double scale)
{
    return (vector_t)
    {
        {
            point[0] * scale, point[1] * scale
        }
    };
}

static inline vector_t _geo_sub(vector_t a, vector_t b)
{
    return (vector_t)
    {
        {
            a.v[0] - b.v[0], a.v[1] - b.v[1]
        }
    };
}

static inline double _geo_dot(vector_t a, vector_t b)
{
    return a.v[0] * b.v[0] + a.v[1] * b.v[1];
}

static inline bounds_t _geo_bounds(const vertex_t *points, int begin, int end)
{
    bounds_t box = {{INT32_MAX, INT32_MAX}, {INT32_MIN, INT32_MIN}};
    for (int i = begin; i < end; ++i)
    {
        if (points[i][2] < 0)
            continue;
        for (int axis = 0; axis < 2; ++axis)
        {
            int value = points[i][axis];
            if (value < box.low[axis])
                box.low[axis] = value;
            if (value > box.high[axis])
                box.high[axis] = value;
        }
    }
    return box;
}

/* TrueType inserts an implicit midpoint between successive controls. Only
 * three stored vertices contribute at any one parameter. */
static inline int _geo_basis(int count, double t, double weights[3], double *derivative)
{
    int first = t < 1 ? (int)(t * count) : count - 1;
    double b = t * count - first, a = 1 - b;
    double left = first == 0 ? 1 : 0.5;
    double right = first == count - 1 ? 1 : 0.5;
    weights[0] = left * a * a;
    weights[2] = right * b * b;
    weights[1] = 1 - weights[0] - weights[2];
    if (derivative)
    {
        derivative[0] = -2 * count * left * a;
        derivative[2] = 2 * count * right * b;
        derivative[1] = -derivative[0] - derivative[2];
    }
    return first;
}

static inline vector_t _geo_sample(const curve_t *curve, double t, vector_t *tangent)
{
    double weights[3], derivative[3];
    int i = _geo_basis(curve->count, t, weights, derivative);
    vector_t point = {{0}};
    *tangent = (vector_t)
    {
        {
            0
        }
    };
    for (int k = 0; k < 3; ++k)
    {
        for (int axis = 0; axis < 2; ++axis)
        {
            double value = curve->points[i + k].v[axis];
            point.v[axis] += weights[k] * value;
            tangent->v[axis] += derivative[k] * value;
        }
    }
    return point;
}

/* Project the residual onto the local tangent to update the parameter. */
static inline double _geo_project(const curve_t *curve, vector_t point, double t, int steps)
{
    for (int i = 0; i < steps; ++i)
    {
        vector_t tangent;
        vector_t delta = _geo_sub(_geo_sample(curve, t, &tangent), point);
        t -= _geo_dot(delta, tangent) / fmax(1e-5, _geo_dot(tangent, tangent));
        t = fmin(1, fmax(0, t));
    }
    return t;
}

#endif
