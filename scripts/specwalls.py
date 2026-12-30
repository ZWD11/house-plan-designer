"""把 spec 里的弧墙 arc、圆形墙 circle、折线墙 pts 展开成一段段直墙，给对账脚本（wallaudit / coverage / doorcheck / furnoverlay）用。
门窗在弧上占一段平直的弦（和设计器一样），展开后每个洞口正好在自己的那一段上。普通直墙原样返回。"""
import math

STEP = math.radians(7.5)


def _arc(w):
    """→ (cx, cy, r, 起始角, 扫过角)，角度按图纸坐标（y 向下，顺时针为正）"""
    if w.get('circle'):
        return w['a'][0], w['a'][1], w['circle'], 0.0, 2 * math.pi
    q = w['arc']; (ax, ay), (bx, by) = w['a'], w['b']; L = math.hypot(bx - ax, by - ay)
    nx, ny = -(by - ay) / L, (bx - ax) / L; mx, my = (ax + bx) / 2, (ay + by) / 2
    if q.get('through'):
        (px, py) = q['through']; d = 2 * (ax * (by - py) + bx * (py - ay) + px * (ay - by))
        if abs(d) < 1e-6: return None
        A, B, C = ax * ax + ay * ay, bx * bx + by * by, px * px + py * py
        cx = (A * (by - py) + B * (py - ay) + C * (ay - by)) / d; cy = (A * (px - bx) + B * (ax - px) + C * (bx - ax)) / d
        sd = 1 if (px - ax) * nx + (py - ay) * ny > 0 else -1; r = math.hypot(ax - cx, ay - cy)
    else:
        t = q.get('toward'); g = q.get('sag') or 0
        sd = (-1 if (t[0] - ax) * nx + (t[1] - ay) * ny < 0 else 1) if t else (-1 if g < 0 else 1); g = abs(g)
        if g: r = (L * L / 4 + g * g) / (2 * g); off = r - g
        else: r = max(q['r'], L / 2); off = math.sqrt(max(0, r * r - L * L / 4))
        cx, cy = mx - nx * sd * off, my - ny * sd * off
    a0, a1 = math.atan2(ay - cy, ax - cx), math.atan2(by - cy, bx - cx)
    # 弧中点必须落在鼓出去的那一侧，选对方向
    for sw in ((a1 - a0) % (2 * math.pi), (a1 - a0) % (2 * math.pi) - 2 * math.pi):
        h = a0 + sw / 2
        if ((cx + r * math.cos(h) - mx) * nx + (cy + r * math.sin(h) - my) * ny) * sd > 0: return cx, cy, r, a0, sw
    return None


def _seg(w, p, q, ops):
    o = {k: v for k, v in w.items() if k not in ('arc', 'circle', 'pts', 'closed', 'openings', 'a', 'b')}
    return {**o, 'a': [round(p[0], 1), round(p[1], 1)], 'b': [round(q[0], 1), round(q[1], 1)], 'openings': ops}


def _local(p, q, o, s0, s1):
    """沿墙距离 → spec 的写法（水平墙写 x，竖直墙写 y，斜墙写到 a 的距离）"""
    L = math.hypot(q[0] - p[0], q[1] - p[1]) or 1; u = ((q[0] - p[0]) / L, (q[1] - p[1]) / L); s1 = min(s1, L)
    if abs(u[1]) < 1e-6: f, t = p[0] + u[0] * s0, p[0] + u[0] * s1
    elif abs(u[0]) < 1e-6: f, t = p[1] + u[1] * s0, p[1] + u[1] * s1
    else: f, t = s0, s1
    return {**o, 'from': round(f, 1), 'to': round(t, 1)}


def expand_wall(w):
    if w.get('pts'):
        P = [list(p) for p in w['pts']]
        if w.get('closed'): P.append(P[0])
        out, at = [], 0.0
        for p, q in zip(P, P[1:]):
            L = math.hypot(q[0] - p[0], q[1] - p[1])
            out.append(_seg(w, p, q, [_local(p, q, o, max(0, o['from'] - at), o['to'] - at) for o in w.get('openings', []) if at <= (o['from'] + o['to']) / 2 < at + L])); at += L
        return out
    if not (w.get('arc') or w.get('circle')): return [w]
    A = _arc(w)
    if not A: return [w]
    cx, cy, r, a0, sw = A; sg = 1 if sw > 0 else -1; T = abs(sw) * r
    ops = sorted(w.get('openings', []), key=lambda o: o['from']); cuts, s = [], 0.0
    def fill(a, b):
        n = max(1, math.ceil((b - a) / (STEP * r))); cuts.extend((a + (b - a) * i / n, a + (b - a) * (i + 1) / n, None) for i in range(n)) if b - a > 1 else None
    for o in ops: fill(s, o['from']); cuts.append((o['from'], o['to'], o)); s = o['to']
    fill(s, T)
    pt = lambda d: (cx + r * math.cos(a0 + sg * d / r), cy + r * math.sin(a0 + sg * d / r))
    return [_seg(w, pt(x), pt(y), [_local((round(pt(x)[0], 1), round(pt(x)[1], 1)), (round(pt(y)[0], 1), round(pt(y)[1], 1)), o, 0, 1e9)] if o else []) for x, y, o in cuts]


def expand(spec):
    for f in spec.get('floors') or [spec]: f['walls'] = [q for w in f.get('walls', []) for q in expand_wall(w)]
    return spec
