/* Offline simplification of quadratic chains. Endpoints stay fixed during
 * fitting. A later pass balances residual bits and displacement on the grid. */
#include "geometry.h"

#define FIT_SAMPLES 21
#define FIT_DIM (2 * MT_FIT_CONTROLS)
#define FIT_TOLERANCE 0.35
#define FIT_PEAK 1.12

typedef struct samples
{
    vector_t points[FIT_SAMPLES];
    vector_t tangents[FIT_SAMPLES];
    double lengths[FIT_SAMPLES];
    double total;
} samples_t;

static double _fit_parameter(int i)
{
    return (i + 0.5) / FIT_SAMPLES;
}

static double _fit_error(const samples_t *src, const curve_t *curve, double *peak)
{
    double cost = 0, worst = 0, last = 0;
    for (int i = 0; i < FIT_SAMPLES; ++i)
    {
        vector_t tangent;
        double t = _geo_project(curve, src->points[i], _fit_parameter(i), 3);
        if (t < last - 0.02)
            return INFINITY;
        last = t;
        vector_t delta = _geo_sub(_geo_sample(curve, t, &tangent), src->points[i]);
        double error = _geo_dot(delta, delta);
        worst = fmax(worst, error);
        cost += src->lengths[i] * error;
    }
    if (peak)
        *peak = sqrt(worst);
    return cost / src->total;
}

/* Assemble one sample of the normal equations. Tangential motion mostly
 * changes the parameter, so its weight falls as projections improve. */
static void _fit_add(double matrix[][FIT_DIM + 1], const curve_t *curve, double t,
                     const samples_t *src, int i, double along)
{
    double w[3];
    int first = _geo_basis(curve->count, t, w, NULL);
    int n = 2 * curve->count;
    vector_t point = src->points[i], tangent = src->tangents[i];
    double scale = (1 - along) / fmax(0.001, _geo_dot(tangent, tangent));
    for (int j = 0; j < 3; ++j)
    {
        int index = first + j;
        if (index == 0 || index == curve->count + 1)
            for (int a = 0; a < 2; ++a)
                point.v[a] -= w[j] * curve->points[index].v[a];
    }
    for (int j = 0; j < 3; ++j)
    {
        int row = 2 * (first + j - 1);
        if (row < 0 || row >= n)
            continue;
        for (int a = 0; a < 2; ++a)
        {
            for (int b = 0; b < 2; ++b)
            {
                double m = (a == b) - tangent.v[a] * tangent.v[b] * scale;
                double weight = (src->lengths[i] + 0.096) * m * w[j];
                matrix[row + a][n] += weight * point.v[b];
                for (int k = 0; k < 3; ++k)
                {
                    int col = 2 * (first + k - 1);
                    if (col >= 0 && col < n)
                        matrix[row + a][col + b] += weight * w[k];
                }
            }
        }
    }
}

static void _fit_solve(curve_t *curve, const samples_t *src)
{
    int n = 2 * curve->count;
    double params[FIT_SAMPLES];
    for (int i = 0; i < FIT_SAMPLES; ++i)
        params[i] = _fit_parameter(i);
    const double along[] = {0.35, 0.06, 0.012, 0.012};
    for (int step = 0; step < 4; ++step)
    {
        double matrix[FIT_DIM][FIT_DIM + 1] = {{0}};
        for (int i = 0; i < FIT_SAMPLES; ++i)
            _fit_add(matrix, curve, params[i], src, i, along[step]);
        /* A weak prior on the chord makes the matrix positive definite even
         * when rounding has collapsed adjacent control points. */
        for (int j = 0; j < n; ++j)
        {
            double t = (j / 2 + 0.5) / curve->count;
            double a = curve->points[0].v[j % 2];
            double b = curve->points[curve->count + 1].v[j % 2];
            double prior = 0.0002 * src->total;
            matrix[j][j] += prior;
            matrix[j][n] += prior * (a + t * (b - a));
        }
        for (int k = 0; k < n; ++k)
        {
            double pivot = matrix[k][k];
            for (int j = k; j <= n; ++j)
                matrix[k][j] /= pivot;
            for (int i = 0; i < n; ++i)
            {
                if (i == k)
                    continue;
                double factor = matrix[i][k];
                for (int j = k; j <= n; ++j)
                    matrix[i][j] -= factor * matrix[k][j];
            }
        }
        for (int j = 0; j < n; ++j)
            curve->points[1 + j / 2].v[j % 2] = matrix[j][n];
        if (step < 3)
            for (int i = 0; i < FIT_SAMPLES; ++i)
                params[i] = _geo_project(curve, src->points[i], params[i], 1);
    }
}

/* Preserve any side of the original glyph box supported by this chain. */
static bool _fit_snap(curve_t *curve, const curve_t *base, bounds_t box, unsigned *locked)
{
    for (int a = 0; a < 2; ++a)
    {
        for (int j = 1; j <= curve->count; ++j)
        {
            double v = floor(curve->points[j].v[a] + 0.5);
            curve->points[j].v[a] = fmin(box.high[a], fmax(box.low[a], v));
        }
        for (int side = 0; side < 2; ++side)
        {
            int edge = side ? box.high[a] : box.low[a];
            if (curve->points[0].v[a] == edge || curve->points[curve->count + 1].v[a] == edge)
                continue;
            bool required = false;
            for (int j = 1; j <= base->count; ++j)
                required |= base->points[j].v[a] == edge;
            if (!required)
                continue;
            int nearest = 0;
            for (int j = 1; j <= curve->count; ++j)
                if (!(locked[j] & (1U << a)) &&
                        (!nearest || fabs(curve->points[j].v[a] - edge) <
                         fabs(curve->points[nearest].v[a] - edge)))
                    nearest = j;
            if (!nearest)
                return false;
            curve->points[nearest].v[a] = edge;
            locked[nearest] |= 1U << a;
        }
    }
    return true;
}

static void _fit_adjust(curve_t *curve, const samples_t *src, bounds_t box, const unsigned *locked)
{
    double best = _fit_error(src, curve, NULL);
    if (best > 0.82)
        return;
    for (int j = 1; j <= curve->count; ++j)
    {
        vector_t p = curve->points[j], choice = p;
        for (int x = -1; x <= 1; ++x)
        {
            if ((x && (locked[j] & 1)) || p.v[0] + x < box.low[0] || p.v[0] + x > box.high[0])
                continue;
            for (int y = -1; y <= 1; ++y)
            {
                if ((!x && !y) || (y && (locked[j] & 2)) ||
                        p.v[1] + y < box.low[1] || p.v[1] + y > box.high[1])
                    continue;
                curve->points[j] = (vector_t)
                {
                    {
                        p.v[0] + x, p.v[1] + y
                    }
                };
                double error = _fit_error(src, curve, NULL);
                if (error < best)
                {
                    best = error;
                    choice = curve->points[j];
                }
            }
        }
        curve->points[j] = choice;
    }
}

static void _fit_chain(const vertex_t *source, vertex_t *grid, double scale,
                       int first, int n, int end, bounds_t box)
{
    curve_t original = {.count = n}, base = {.count = n};
    for (int j = 0; j <= n + 1; ++j)
    {
        int index = j > n ? end : first + j;
        original.points[j] = _geo_vertex(source[index], scale);
        base.points[j] = _geo_vertex(grid[index], 1);
    }
    samples_t src = {0};
    for (int i = 0; i < FIT_SAMPLES; ++i)
    {
        src.points[i] = _geo_sample(&original, _fit_parameter(i), &src.tangents[i]);
        src.lengths[i] = sqrt(_geo_dot(src.tangents[i], src.tangents[i])) / FIT_SAMPLES;
        src.total += src.lengths[i];
    }
    if (src.total < 0.32)
        return;
    double limit = _fit_error(&src, &base, NULL) + FIT_TOLERANCE * FIT_TOLERANCE;
    for (int k = 1; k < n; ++k)
    {
        curve_t curve = {.count = k};
        curve.points[0] = base.points[0];
        curve.points[k + 1] = base.points[n + 1];
        _fit_solve(&curve, &src);
        unsigned locked[MT_FIT_VERTICES] = {0};
        if (!_fit_snap(&curve, &base, box, locked))
            continue;
        _fit_adjust(&curve, &src, box, locked);
        double peak = INFINITY;
        if (_fit_error(&src, &curve, &peak) > limit || peak > FIT_PEAK)
            continue;
        for (int j = 1; j <= k; ++j)
            for (int a = 0; a < 2; ++a)
                grid[first + j][a] = (int)curve.points[j].v[a];
        for (int j = k + 1; j <= n; ++j)
            grid[first + j][2] = -1;
        return;
    }
}

/* Unsupported geometry stays at its original quantization in both stages.
 * Check the entire glyph first, including the closing chain. */
static bool _fit_supported(const vertex_t *source, const int32_t *contours, int first, int end)
{
    if (first == end)
        return false;
    for (int c = first; c < end; ++c)
    {
        int n = 0;
        if (source[contours[c]][2] != 1)
            return false;
        for (int i = contours[c]; i < contours[c + 1]; ++i)
        {
            int tag = source[i][2];
            n = tag == 0 ? n + 1 : 0;
            if (tag == 2 || n > MT_FIT_CONTROLS)
                return false;
        }
    }
    return true;
}

/* Private NumPy bridge. Glyph and contour offsets have a trailing sentinel.
 * Retain original indexing here for error measurements during refinement. */
int mt_host_fit(size_t count, const int32_t *glyphs, const int32_t *contours,
                const vertex_t *source, double scale, uint8_t *enabled, vertex_t *grid)
{
    for (size_t g = 0; g < count; ++g)
    {
        int first = glyphs[g], end = glyphs[g + 1];
        if (!enabled[g] || !_fit_supported(source, contours, first, end))
        {
            enabled[g] = 0;
            continue;
        }
        int start = contours[first], stop = contours[end];
        if (stop - start > MTFONT_MAX_POINTS)
            return 1;
        bounds_t box = _geo_bounds((const vertex_t *)grid, start, stop);
        for (int c = first; c < end; ++c)
        {
            int stop_at = contours[c + 1];
            for (int i = contours[c]; i < stop_at;)
            {
                int j = i + 1;
                while (j < stop_at && source[j][2] == 0)
                    ++j;
                if (j > i + 2)
                    _fit_chain(source, grid, scale, i, j - i - 1, j == stop_at ? contours[c] : j, box);
                i = j;
            }
        }
    }
    return 0;
}
