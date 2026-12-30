/* Offline rate-distortion search. Approximate each original curve by
 * normal-distance samples, then search integer moves of linked grid points.
 * A change charges every affected prediction, including later references. */
#include "geometry.h"
#include <stdlib.h>

#define MOVE_LIMIT 5
#define MOVE_ZERO (2 * MOVE_LIMIT)
#define MOVE_CHOICES (2 * MOVE_ZERO + 1)
/* Cost in bits per unit of integrated squared normal displacement. Give
 * short strokes a minimum weight so they survive template compression. */
#define FIT_PENALTY 0.427
#define MIN_WEIGHT 17.0
#define NEIGHBORS 10 /* two coordinates on the point and up to two points on each side */

typedef struct axis
{
    int initial, position;
    int parent, next;
    int ref, guess, mode;
    int dependent, sibling;
    double linear;
    int used, neighbor[NEIGHBORS];
    double weights[NEIGHBORS];
} axis_t;

typedef struct variable
{
    int low, high, move, first;
    double diagonal, linear;
} variable_t;

typedef struct search
{
    axis_t axes[2 * MTFONT_MAX_POINTS];
    variable_t vars[2 * MTFONT_MAX_POINTS];
    const double (*rates)[1024];
    bool invalid;
} search_t;

static int _relax_root(search_t *s, int i)
{
    while (s->axes[i].parent != i)
        i = s->axes[i].parent;
    return i;
}

static void _relax_join(search_t *s, int i, int j)
{
    i = _relax_root(s, i);
    j = _relax_root(s, j);
    if (i != j)
        s->axes[i > j ? i : j].parent = i < j ? i : j;
}

static void _relax_add(search_t *s, int i, int j, double value)
{
    axis_t *row = &s->axes[i];
    for (int k = 0; k < row->used; ++k)
    {
        if (row->neighbor[k] == j)
        {
            row->weights[k] += value;
            return;
        }
    }
    if (row->used == NEIGHBORS)
    {
        s->invalid = true;
        return;
    }
    row->neighbor[row->used] = j;
    row->weights[row->used++] = value;
}

/* A weak displacement penalty anchors nearly tangent moves. */
static void _relax_prior(search_t *s, int i, double weight)
{
    axis_t *p = &s->axes[i];
    p->linear += weight * (p->position - p->initial);
    _relax_add(s, i, i, weight);
}

/* Each sample contributes a small quadratic form restricted to the two or
 * three vertices in its basis. The normal component determines ink change. */
static void _relax_sample(search_t *s, int n, const int *ids, const double *weights,
                          vector_t tangent, vector_t delta, double strength)
{
    double norm = _geo_dot(tangent, tangent);
    if (norm < 1e-8)
        return;
    double normal[2] = {tangent.v[1], -tangent.v[0]};
    double loss = normal[0] * delta.v[0] + normal[1] * delta.v[1];
    /* Reweight samples that have drifted almost half a grid step. */
    strength *= 1 + 2 * fmin(1, fmax(0, loss * loss / norm - 0.2));
    for (int a = 0; a < 2; ++a)
    {
        for (int b = 0; b < 2; ++b)
        {
            double m = normal[a] * normal[b] * strength / norm;
            for (int j = 0; j < n; ++j)
            {
                int u = ids[j] + a;
                s->axes[u].linear += weights[j] * m * delta.v[b];
                for (int k = 0; k < n; ++k)
                    _relax_add(s, u, ids[k] + b, weights[j] * weights[k] * m);
            }
        }
    }
}

static void _relax_line(search_t *s, int i, int j, vector_t start, vector_t end)
{
    vector_t d = _geo_sub(end, start);
    double length = sqrt(_geo_dot(d, d));
    for (int a = 0; a < 2; ++a)
        if (d.v[a] == 0)
            _relax_join(s, i + a, j + a);
    /* Two Gauss nodes integrate squared deviation along a line exactly. */
    const int ids[2] = {i, j};
    for (int k = 0; k < 2; ++k)
    {
        double t = k ? 0.788675134595 : 0.211324865405;
        double weights[2] = {1 - t, t};
        vector_t delta;
        for (int a = 0; a < 2; ++a)
            delta.v[a] = (s->axes[i + a].position - start.v[a]) * (1 - t) +
                         (s->axes[j + a].position - end.v[a]) * t;
        _relax_sample(s, 2, ids, weights, d, delta, fmax(length, MIN_WEIGHT) / 2);
    }
}

static void _relax_chain(search_t *s, int first, int last, int n, const curve_t *source)
{
    int ids[MT_FIT_VERTICES];
    curve_t curve = {.count = n};
    for (int j = 0; j <= n + 1; ++j)
    {
        ids[j] = j > n ? last : first + 2 * j;
        for (int a = 0; a < 2; ++a)
            curve.points[j].v[a] = s->axes[ids[j] + a].position;
    }
    double length = 0;
    int samples = 3 * (source->count + 1);
    for (int i = 0; i < samples; ++i)
    {
        double t = (i + 0.5) / samples;
        vector_t tangent;
        vector_t p = _geo_sample(source, t, &tangent);
        double strength = fmax(sqrt(_geo_dot(tangent, tangent)), MIN_WEIGHT) / samples;
        length += strength;
        t = _geo_project(&curve, p, t, 4);
        if (t == 0 || t == 1)
            continue;
        vector_t delta = _geo_sub(_geo_sample(&curve, t, &tangent), p);
        double weights[3];
        int offset = _geo_basis(n, t, weights, NULL);
        _relax_sample(s, 3, ids + offset, weights, tangent, delta, strength);
    }
    for (int j = 1; j <= n; ++j)
        for (int a = 0; a < 2; ++a)
            _relax_prior(s, ids[j] + a, 0.0005 * length / n);
}

/* Reduce constraints to common displacement variables. Measure moves from
 * the most recent grid, keeping constant predictions exact across refits. */
static void _relax_group(search_t *s, int count)
{
    for (int i = 0; i < count; ++i)
        s->axes[i].parent = _relax_root(s, i);
    for (int i = count - 1; i >= 0; --i)
    {
        axis_t *p = &s->axes[i];
        int root = p->parent;
        variable_t *v = &s->vars[root];
        p->next = v->first;
        v->first = i;
        if (v->low < s->vars[i].low)
            v->low = s->vars[i].low;
        if (v->high > s->vars[i].high)
            v->high = s->vars[i].high;
        v->linear += p->linear;
        for (int j = 0; j < p->used; ++j)
        {
            axis_t *q = &s->axes[p->neighbor[j]];
            p->neighbor[j] = q->parent;
            if (q->parent == root)
                v->diagonal += p->weights[j];
        }
        if (p->ref >= 0 && s->axes[p->ref].parent != root)
        {
            axis_t *q = &s->axes[p->ref];
            p->sibling = q->dependent;
            q->dependent = i;
        }
    }
}

static void _relax_rate(const search_t *s, const variable_t *v, int field, int sign, double *cost)
{
    const axis_t *p = &s->axes[field];
    int residual = p->position + s->vars[p->parent].move - p->guess;
    if (p->ref >= 0)
    {
        const axis_t *q = &s->axes[p->ref];
        residual -= q->position + s->vars[q->parent].move;
    }
    const double *rate = s->rates[p->mode];
    for (int k = v->low; k <= v->high; ++k)
    {
        int d = residual + sign * (k - v->move);
        int z = d >= 0 ? 2 * d : -1 - 2 * d;
        cost[k + MOVE_ZERO] += rate[z > 1023 ? 1023 : z];
    }
}

static double _relax_options(search_t *s, int root, double *cost)
{
    const variable_t *v = &s->vars[root];
    double linear = v->linear, cross = 0;
    for (int k = v->low; k <= v->high; ++k)
        cost[k + MOVE_ZERO] = 0;
    for (int i = v->first; i >= 0; i = s->axes[i].next)
    {
        const axis_t *p = &s->axes[i];
        for (int j = 0; j < p->used; ++j)
        {
            int r = p->neighbor[j];
            if (r != root)
                linear += p->weights[j] * s->vars[r].move;
            if (r == root + 1)
                cross += p->weights[j];
        }
        if (p->mode > 0 && p->mode < 15 && (p->ref < 0 || s->axes[p->ref].parent != root))
            _relax_rate(s, v, i, 1, cost);
        for (int j = p->dependent; j >= 0; j = s->axes[j].sibling)
            _relax_rate(s, v, j, -1, cost);
    }
    for (int k = v->low; k <= v->high; ++k)
        cost[k + MOVE_ZERO] += FIT_PENALTY * k * (2 * linear + v->diagonal * k);
    return 2 * FIT_PENALTY * cross;
}

/* Search both axes together at diagonal strokes. Variables already linked to
 * an earlier point are visited with their representative. */
static void _relax_step(search_t *s, int i)
{
    double a[MOVE_CHOICES], b[MOVE_CHOICES];
    variable_t *x = &s->vars[i], *y = &s->vars[i + 1];
    bool free_x = s->axes[i].parent == i && x->low < x->high;
    bool free_y = s->axes[i + 1].parent == i + 1 && y->low < y->high;
    if (!free_x && !free_y)
        return;
    if (!free_x || !free_y)
    {
        int root = free_x ? i : i + 1;
        variable_t *v = &s->vars[root];
        _relax_options(s, root, a);
        for (int k = v->low; k <= v->high; ++k)
            if (a[k + MOVE_ZERO] < a[v->move + MOVE_ZERO])
                v->move = k;
        return;
    }
    double cross = _relax_options(s, i, a);
    _relax_options(s, i + 1, b);
    int dx = x->move, dy = y->move;
    double best = a[dx + MOVE_ZERO] + b[dy + MOVE_ZERO];
    for (int j = x->low; j <= x->high; ++j)
    {
        for (int k = y->low; k <= y->high; ++k)
        {
            double cost = a[j + MOVE_ZERO] + b[k + MOVE_ZERO] + cross * (j - dx) * (k - dy);
            if (cost < best)
            {
                best = cost;
                x->move = j;
                y->move = k;
            }
        }
    }
}

static bool _relax_init(search_t *s, const vertex_t *base, int begin, int end, int offset,
                        const int32_t (*fields)[3], const vertex_t *points, int count)
{
    bounds_t box = _geo_bounds(base, begin, end);
    s->invalid = false;
    int i = 0;
    for (int j = begin; j < end; ++j)
    {
        if (base[j][2] < 0)
            continue;
        for (int a = 0; a < 2; ++a, ++i)
        {
            const int32_t *field = fields[2 * offset + i];
            axis_t *p = &s->axes[i];
            *p = (axis_t)
            {
                .initial = base[j][a], .position = points[offset + i / 2][a],
                .parent = i, .dependent = -1, .mode = field[2], .guess = field[1],
                .ref = field[0] < 0 ? -1 : 2 * (field[0] - offset) + a,
            };
            if (p->mode < -1 || p->mode > 15 || p->ref < -1 || p->ref >= count)
                return false;
            int limit = base[j][2] == 1 ? 1 : MOVE_LIMIT;
            if (p->initial == box.low[a] || p->initial == box.high[a])
                limit = 0;
            int low = p->initial - limit, high = p->initial + limit;
            if (low < box.low[a])
                low = box.low[a];
            if (high > box.high[a])
                high = box.high[a];
            if (p->position < low || p->position > high)
                return false;
            s->vars[i] = (variable_t)
            {
                .low = low - p->position, .high = high - p->position, .first = -1
            };
            if (base[j][2] == 1)
                _relax_prior(s, i, 0.64);
        }
    }
    for (i = 0; i < count; ++i)
    {
        axis_t *p = &s->axes[i];
        if (p->mode <= 0 || p->mode == 15)
        {
            if (p->ref < 0)
                s->vars[i].low = s->vars[i].high = 0;
            else
                _relax_join(s, i, p->ref);
        }
    }
    return true;
}

static bool _relax_contour(search_t *s, const vertex_t *src, const vertex_t *base, double scale,
                           int start, int end, int *cursor)
{
    int first = *cursor;
    for (int i = start; i < end;)
    {
        int j = i + 1, n = 0;
        while (j < end && src[j][2] == 0)
        {
            n += base[j][2] >= 0;
            ++j;
        }
        int next = j == end ? start : j;
        int last = j == end ? first : *cursor + 2 * (n + 1);
        if (j == i + 1)
            _relax_line(s, *cursor, last, _geo_vertex(src[i], scale), _geo_vertex(src[next], scale));
        else
        {
            curve_t curve = {.count = j - i - 1};
            if (!n || curve.count > MT_FIT_CONTROLS)
                return false;
            for (int k = 0; k <= curve.count; ++k)
                curve.points[k] = _geo_vertex(src[i + k], scale);
            curve.points[curve.count + 1] = _geo_vertex(src[next], scale);
            _relax_chain(s, *cursor, last, n, &curve);
        }
        *cursor += 2 * (n + 1);
        i = j;
    }
    return true;
}

/* The source and base retain removed slots. Point and field arrays instead
 * use compact indices, exactly as the decoder sees them. */
int mt_host_relax(size_t count, const int32_t *glyphs, const int32_t *contours,
                  const vertex_t *source, double scale, const uint8_t *enabled,
                  const vertex_t *base, const int32_t (*fields)[3],
                  const double (*rates)[1024], vertex_t *points)
{
    search_t *s = malloc(sizeof *s);
    if (!s)
        return 1;
    s->rates = rates;
    int offset = 0;
    int status = 1;
    for (size_t g = 0; g < count; ++g)
    {
        int begin = contours[glyphs[g]], end = contours[glyphs[g + 1]], n = 0;
        for (int j = begin; j < end; ++j)
            n += base[j][2] >= 0;
        if (enabled[g])
        {
            int cursor = 0;
            if (n > MTFONT_MAX_POINTS ||
                    !_relax_init(s, base, begin, end, offset, fields, (const vertex_t *)points, 2 * n))
                goto done;
            for (int c = glyphs[g]; c < glyphs[g + 1]; ++c)
                if (!_relax_contour(s, source, base, scale, contours[c], contours[c + 1], &cursor))
                    goto done;
            if (cursor != 2 * n || s->invalid)
                goto done;
            _relax_group(s, cursor);
            for (int pass = 0; pass < 2; ++pass)
            {
                for (int i = cursor - 2; i >= 0; i -= 2)
                    _relax_step(s, i);
                for (int i = 0; i < cursor; i += 2)
                    _relax_step(s, i);
            }
            for (int i = 0; i < cursor; ++i)
                points[offset + i / 2][i % 2] += s->vars[s->axes[i].parent].move;
        }
        offset += n;
    }
    status = 0;
done:
    free(s);
    return status;
}
