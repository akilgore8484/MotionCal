// MotionCal phase correction: step-timing engine.
//
// Copyright (C) 2026  MotionCal contributors
// This file may be distributed under the terms of the GNU GPLv3 license.
//
// The idea of correcting motor harmonics by wrapping a stepper's
// stepper_kinematics, so that step generation sees a slightly shifted
// position, comes from klipper-phase-correction by tetsu97 (GPLv3). This
// file is MotionCal's own implementation of that idea.
//
// What it computes, for the stepper's own (planned, input shaped) position
// x(t) and its velocity v:
//
//   x_out = x + gate(|v|) * sum_k [ A_k(|v|) cos(n_k a) + B_k(|v|) sin(n_k a) ]
//   a     = 2 pi * frac((x - origin) / period + turn)
//
// A_k, B_k are speed tables in mm, one pair per harmonic n_k and per travel
// direction, interpolated linearly. gate() rises quadratically from zero
// between the two "lo" speeds and falls smoothly to zero between the two
// "hi" speeds, so a motor at rest sits exactly where stock Klipper puts it.
//
// The object is only ever given to the stepper's step generator. Everything
// else in Klipper (Python, input shaping, homing) keeps using the stepper's
// own kinematics, called the "source" here.
//
// Built at Klipper start against the installed chelper headers. Define
// MC_HAS_SC when the firmware's stepper_kinematics has an 'sc' member (Kalico).

#include <math.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include "compiler.h"
#include "itersolve.h"
#include "trapq.h"

enum {
    MC_MAX_HARM = 8,     // harmonics per motor
    MC_MAX_PTS = 48,     // speed points per table
    MC_MAX_ORDER = 16    // highest harmonic number
};

// The velocity is a backward difference of the source position over this
// long. The source trajectory is smooth, so the estimate stays continuous
// across move boundaries.
static const double mc_lookback = 0.000050;
static const double mc_turn = 6.283185307179586;

struct mc_curve {
    int count;
    double speed[MC_MAX_PTS];
    double cos_mm[MC_MAX_PTS];
    double sin_mm[MC_MAX_PTS];
};

struct mc_state {
    struct stepper_kinematics sk;        // must stay first: Klipper holds &sk
    struct stepper_kinematics *source;   // the stepper's own kinematics
    int bypass;                          // 1: pass the source position through
    int used;                            // harmonics in use
    int order[MC_MAX_HARM];
    int top_order;
    double origin, period, turn;         // where electrical angle zero is
    double lo[2], hi[2];                 // gate speeds: rise lo[0]..lo[1], fall hi[0]..hi[1]
    struct mc_curve curve[2][MC_MAX_HARM];   // [reverse, forward][harmonic slot]
};

static struct mc_state *
mc_of(struct stepper_kinematics *sk)
{
    return container_of(sk, struct mc_state, sk);
}

/****************************************************************
 * The correction itself
 ****************************************************************/

// Linear interpolation of both columns of a table at speed 'spd'; held
// constant outside the table.
static void
mc_lookup(const struct mc_curve *cv, double spd, double *a, double *b)
{
    int last = cv->count - 1;
    if (last < 0) {
        *a = 0.;
        *b = 0.;
        return;
    }
    int i = 0;
    if (spd >= cv->speed[last]) {
        i = last;
    } else if (spd > cv->speed[0]) {
        int below = 0, above = last;
        while (below + 1 < above) {
            int probe = below + (above - below) / 2;
            if (cv->speed[probe] < spd)
                below = probe;
            else
                above = probe;
        }
        double span = cv->speed[above] - cv->speed[below];
        double part = (spd - cv->speed[below]) / span;
        *a = cv->cos_mm[below] + part * (cv->cos_mm[above] - cv->cos_mm[below]);
        *b = cv->sin_mm[below] + part * (cv->sin_mm[above] - cv->sin_mm[below]);
        return;
    }
    *a = cv->cos_mm[i];
    *b = cv->sin_mm[i];
}

// How much of the correction applies at speed 'spd' (0..1).
//
// Rise: ((spd - lo0) / (lo1 - lo0))^2. A quadratic start keeps the corrected
// position from ever running backwards while the motor leaves standstill,
// provided (lo1 - lo0)^2 >= 2 A acc / (1 - k), with A the total amplitude,
// acc the motor acceleration and k the slope of the shift along x. Python
// chooses lo1 that way.
// Fall: 1 - smoothstep between hi0 and hi1 (no fall when hi1 <= hi0).
static double
mc_gate(const struct mc_state *st, double spd)
{
    if (!(spd > st->lo[0]))
        return 0.;
    double rise = 1.;
    if (spd < st->lo[1]) {
        double part = (spd - st->lo[0]) / (st->lo[1] - st->lo[0]);
        rise = part * part;
    }
    if (!(st->hi[1] > st->hi[0]))
        return rise;
    if (spd >= st->hi[1])
        return 0.;
    double w = (spd - st->hi[0]) / (st->hi[1] - st->hi[0]);
    if (w <= 0.)
        return rise;
    return rise * (1. - w * w * (3. - 2. * w));
}

// Shift in mm at source position x moving with signed velocity vel.
static double
mc_offset(const struct mc_state *st, double x, double vel)
{
    double spd = fabs(vel);
    if (st->used <= 0 || !(st->period > 0.) || !isfinite(x) || !isfinite(spd))
        return 0.;
    double gate = mc_gate(st, spd);
    if (!(gate > 0.))
        return 0.;
    double rev = (x - st->origin) / st->period + st->turn;
    double ang = mc_turn * (rev - floor(rev));
    // cos(n a) and sin(n a) for n = 0..top_order, each from the one before
    // by a rotation through a
    double ca = cos(ang), sa = sin(ang);
    double cn[MC_MAX_ORDER + 1], sn[MC_MAX_ORDER + 1];
    cn[0] = 1.;
    sn[0] = 0.;
    for (int n = 0; n < st->top_order; n++) {
        cn[n + 1] = cn[n] * ca - sn[n] * sa;
        sn[n + 1] = sn[n] * ca + cn[n] * sa;
    }
    const struct mc_curve *set = st->curve[vel > 0.];
    double total = 0.;
    for (int k = 0; k < st->used; k++) {
        double a, b;
        mc_lookup(&set[k], spd, &a, &b);
        total += a * cn[st->order[k]] + b * sn[st->order[k]];
    }
    return gate * total;
}

/****************************************************************
 * Reading the source trajectory
 ****************************************************************/

static double
mc_source_at(struct stepper_kinematics *src, struct move *mv, double when)
{
    return src->calc_position_cb(src, mv, when);
}

// Source position 'lack' seconds before move 'mv' begins. Steps back through
// the queue; if the queue ends first, the start of its earliest real move is
// used (the entry right after the list head is a placeholder, not a move).
static double
mc_source_earlier(struct stepper_kinematics *src, struct move *mv, double lack)
{
    struct list_node *head = &src->tq->moves.root;
    struct move *cur = mv;
    for (;;) {
        struct list_node *before = cur->node.prev;
        if (!before || before == head)
            break;
        struct move *cand = container_of(before, struct move, node);
        if (cand->node.prev == head)
            break;
        cur = cand;
        if (cur->move_t >= lack)
            return mc_source_at(src, cur, cur->move_t - lack);
        lack -= cur->move_t;
    }
    return mc_source_at(src, cur, 0.);
}

// Source velocity at 'when' inside move 'mv', given the source position
// 'here' at that time. Returns 0 and leaves *vel alone when the move is not
// part of a queue (a stand-alone position query has no speed).
static int
mc_source_velocity(struct stepper_kinematics *src, struct move *mv
                   , double when, double here, double *vel)
{
    double then;
    if (when >= mc_lookback) {
        then = mc_source_at(src, mv, when - mc_lookback);
    } else {
        if (!src->tq || !mv->node.prev || !mv->node.next)
            return 0;
        then = mc_source_earlier(src, mv, mc_lookback - when);
    }
    *vel = (here - then) / mc_lookback;
    return 1;
}

/****************************************************************
 * Callbacks Klipper's step generator calls
 ****************************************************************/

static double
mc_position_cb(struct stepper_kinematics *sk, struct move *mv, double when)
{
    struct mc_state *st = mc_of(sk);
    double here = mc_source_at(st->source, mv, when);
    double vel;
    if (st->bypass || !mc_source_velocity(st->source, mv, when, here, &vel))
        return here;
    return here + mc_offset(st, here, vel);
}

// After a step generation pass Klipper lets the kinematics adjust the
// commanded position. Pass that on to the source and take its answer.
static void
mc_after_cb(struct stepper_kinematics *sk)
{
    struct stepper_kinematics *src = mc_of(sk)->source;
    if (!src)
        return;
    src->commanded_pos = sk->commanded_pos;
    if (!src->post_cb)
        return;
    src->post_cb(src);
    sk->commanded_pos = src->commanded_pos;
}

/****************************************************************
 * Keeping the two kinematics objects consistent
 ****************************************************************/

// How far step generation has got is tracked in whichever object the step
// generator holds. These two copy that progress one way or the other.
static void
mc_progress_from_source(struct mc_state *st)
{
    st->sk.last_flush_time = st->source->last_flush_time;
    st->sk.last_move_time = st->source->last_move_time;
}

static void
mc_progress_to_source(struct mc_state *st, int with_position)
{
    st->source->last_flush_time = st->sk.last_flush_time;
    st->source->last_move_time = st->sk.last_move_time;
    if (with_position)
        st->source->commanded_pos = st->sk.commanded_pos;
}

/****************************************************************
 * Interface (called from Python, main thread, between flushes)
 ****************************************************************/

struct stepper_kinematics * __visible
mc_phase_alloc(void)
{
    struct mc_state *st = malloc(sizeof(*st));
    if (!st)
        return NULL;
    memset(st, 0, sizeof(*st));
    st->bypass = 1;
    st->sk.post_cb = mc_after_cb;
    st->sk.calc_position_cb = mc_position_cb;
    return &st->sk;
}

void __visible
mc_phase_free(struct stepper_kinematics *sk)
{
    if (!sk)
        return;
    free(mc_of(sk));
}

void __visible
mc_phase_limits(int *max_harm, int *max_pts, int *max_order
                , double *vel_window, int *sk_size)
{
    *sk_size = (int)sizeof(struct stepper_kinematics);
    *vel_window = mc_lookback;
    *max_order = MC_MAX_ORDER;
    *max_pts = MC_MAX_PTS;
    *max_harm = MC_MAX_HARM;
}

// Bring the object up to date with its source: step size, position, move
// queue, axis flags and the time windows step generation scans. The window
// after a move is longer by the velocity lookback, because the velocity at
// the end of a move reads that far back. Returns 1 when a scan window
// changed (Klipper then has to recompute its flush timing).
int __visible
mc_phase_sync(struct stepper_kinematics *sk)
{
    struct mc_state *st = mc_of(sk);
    struct stepper_kinematics *src = st->source;
    if (!src)
        return 0;
    double before = src->gen_steps_pre_active;
    double after = src->gen_steps_post_active + mc_lookback;
    int moved = 0;
    if (sk->gen_steps_pre_active != before) {
        sk->gen_steps_pre_active = before;
        moved = 1;
    }
    if (sk->gen_steps_post_active != after) {
        sk->gen_steps_post_active = after;
        moved = 1;
    }
    sk->tq = src->tq;
    sk->active_flags = src->active_flags;
    sk->step_dist = src->step_dist;
    sk->commanded_pos = src->commanded_pos;
#ifdef MC_HAS_SC
    sk->sc = src->sc;
#endif
    mc_progress_to_source(st, 0);
    return moved;
}

void __visible
mc_phase_attach(struct stepper_kinematics *sk
                , struct stepper_kinematics *inner)
{
    struct mc_state *st = mc_of(sk);
    st->source = inner;
    mc_progress_from_source(st);
    mc_phase_sync(sk);
}

// Give progress and position back to the source, e.g. before Python reads
// or replaces it. The object stays attached.
void __visible
mc_phase_writeback(struct stepper_kinematics *sk)
{
    struct mc_state *st = mc_of(sk);
    if (st->source)
        mc_progress_to_source(st, 1);
}

void __visible
mc_phase_detach(struct stepper_kinematics *sk)
{
    mc_phase_writeback(sk);
    mc_of(sk)->source = NULL;
}

void __visible
mc_phase_set_mute(struct stepper_kinematics *sk, int mute)
{
    mc_of(sk)->bypass = !!mute;
}

void __visible
mc_phase_set_reference(struct stepper_kinematics *sk, double origin
                       , double period, double turn0)
{
    struct mc_state *st = mc_of(sk);
    st->turn = turn0 - floor(turn0);
    st->period = period;
    st->origin = origin;
}

void __visible
mc_phase_set_gain(struct stepper_kinematics *sk, double v_on0, double v_on1
                  , double v_off0, double v_off1)
{
    struct mc_state *st = mc_of(sk);
    st->lo[0] = v_on0;
    st->lo[1] = v_on1;
    st->hi[0] = v_off0;
    st->hi[1] = v_off1;
}

// Which harmonic each slot corrects. Empties every table. -1 if a number is
// out of range (nothing is changed then).
int __visible
mc_phase_set_harmonics(struct stepper_kinematics *sk, int nharm, int *harm)
{
    struct mc_state *st = mc_of(sk);
    if (nharm < 0 || nharm > MC_MAX_HARM)
        return -1;
    int highest = 0;
    for (int k = 0; k < nharm; k++) {
        int n = harm[k];
        if (n < 1 || n > MC_MAX_ORDER)
            return -1;
        highest = n > highest ? n : highest;
    }
    st->used = 0;                        // nothing applies while tables change
    memset(st->curve, 0, sizeof(st->curve));
    memcpy(st->order, harm, (size_t)nharm * sizeof(st->order[0]));
    st->top_order = highest;
    st->used = nharm;
    return 0;
}

// Load one table: speeds strictly ascending and not negative (mm/s), both
// columns in mm, all finite. -1 if not (the table is left as it was).
int __visible
mc_phase_set_series(struct stepper_kinematics *sk, int dir, int slot, int n
                    , double *v, double *re, double *im)
{
    struct mc_state *st = mc_of(sk);
    if ((dir != 0 && dir != 1) || slot < 0 || slot >= st->used
        || n < 0 || n > MC_MAX_PTS)
        return -1;
    double floor_speed = -1.;
    for (int i = 0; i < n; i++) {
        if (!(isfinite(v[i]) && isfinite(re[i]) && isfinite(im[i])))
            return -1;
        if (v[i] < 0. || (i > 0 && !(v[i] > floor_speed)))
            return -1;
        floor_speed = v[i];
    }
    struct mc_curve *cv = &st->curve[dir][slot];
    size_t bytes = (size_t)n * sizeof(double);
    cv->count = 0;                       // not valid while it is being written
    memcpy(cv->speed, v, bytes);
    memcpy(cv->cos_mm, re, bytes);
    memcpy(cv->sin_mm, im, bytes);
    cv->count = n;
    return 0;
}

// The shift (mm) step generation would apply at position x and signed
// velocity v, whether or not the object is bypassed. For tests and reports.
double __visible
mc_phase_eval(struct stepper_kinematics *sk, double x, double v)
{
    return mc_offset(mc_of(sk), x, v);
}

// A few fields of a kinematics object as this build's struct layout reads
// them. Python compares them with what the firmware reports before it
// attaches anything, to catch a mismatched struct layout.
void __visible
mc_phase_peek(struct stepper_kinematics *in, double *commanded_pos
              , double *pre_active, double *post_active, double *step_dist)
{
    *step_dist = in->step_dist;
    *post_active = in->gen_steps_post_active;
    *pre_active = in->gen_steps_pre_active;
    *commanded_pos = in->commanded_pos;
}
