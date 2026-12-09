#!/usr/bin/env python3
"""Generate a dual-snake (Claude + Gemini) contribution graph animation.

Reads the GitHub contribution graph SVG produced by Platane/snk (keeping its
real contribution levels, grid cells, and light/dark CSS palette), then computes
a fresh two-snake path that stays strictly inside the contribution grid box:

- Snake 1 (Claude logo, terracotta) starts on the left side of the board.
- Snake 2 (Gemini sparkle logo, blue-violet gradient) starts on the right side.
- Both snakes stay 100% inside the valid grid cells at every frame (no border
  detours outside the box), avoid self-collision and each other, eat all colored
  contribution cells together, and dock cleanly back to their starting corners
  for a seamless infinite loop.
"""
from collections import deque
import glob
import re
import sys

CLAUDE_LOGO = (
    "m7.75 26.27 7.77-4.36.13-.38-.13-.21h-.38l-1.3-.08-4.44-.12-3.85-.16"
    "-3.73-.2-.94-.2-.88-1.16.09-.58.79-.53 1.13.1 2.5.17 3.75.26 2.72.16"
    "4.03.42h.64l.09-.26-.22-.16-.17-.16-3.88-2.63-4.2-2.78-2.2-1.6-1.19-.81"
    "-.6-.76-.26-1.66 1.08-1.19 1.45.1.37.1 1.47 1.13 3.14 2.43 4.1 3.02.6.5"
    ".24-.17.03-.12-.27-.45-2.23-4.03-2.38-4.1-1.06-1.7-.28-1.02c-.1-.42-.17"
    "-.77-.17-1.2l1.23-1.67.68-.22 1.64.22.69.6 1.02 2.33 1.65 3.67 2.56 4.99"
    ".75 1.48.4 1.37.15.42h.26v-.24l.21-2.81.39-3.45.38-4.44.13-1.25.62-1.5"
    " 1.23-.81.96.46.79 1.13-.11.73-.47 3.05-.92 4.78-.6 3.2h.35l.4-.4 1.62"
    "-2.15 2.72-3.4 1.2-1.35 1.4-1.49.9-.71h1.7l1.25 1.86-.56 1.92-1.75 2.22"
    "-1.45 1.88-2.08 2.8-1.3 2.24.12.18.31-.03 4.7-1 2.54-.46 3.03-.52 1.37"
    ".64.15.65-.54 1.33-3.24.8-3.8.76-5.66 1.34-.07.05.08.1 2.55.24 1.09.06"
    "h2.67l4.97.37 1.3.86.78 1.05-.13.8-2 1.02-2.7-.64-6.3-1.5-2.16-.54h-.3v"
    ".18l1.8 1.76 3.3 2.98 4.13 3.84.21.95-.53.75-.56-.08-3.63-2.73-1.4-1.23"
    "-3.17-2.67h-.21v.28l.73 1.07 3.86 5.8.2 1.78-.28.58-1 .35-1.1-.2-2.26"
    "-3.17-2.33-3.57-1.88-3.2-.23.13-1.11 11.95-.52.61-1.2.46-1-.76-.53-1.23"
    ".53-2.43.64-3.17.52-2.52.47-3.13.28-1.04-.02-.07-.23.03-2.36 3.24-3.59"
    " 4.85-2.84 3.04-.68.27-1.18-.61.11-1.09.66-.97 3.93-5 2.37-3.1 1.53-1.79"
    "-.01-.26h-.09l-10.44 6.78-1.86.24-.8-.75.1-1.23.38-.4 3.14-2.16z"
)
CLAUDE_UNITS = 39.5

GEMINI_LOGO = (
    "M14 0C14 7.732 7.732 14 0 14c7.732 0 14 6.268 14 14 "
    "0-7.732 6.268-14 14-14-7.732 0-14-6.268-14-14z"
)
GEMINI_UNITS = 28.0

CELL_SIZE = 16
DOT_SIZE = 12
DOT_OFFSET = 2
TICK_MS = 100
SNAKE_LEN = 4

# Segment placement inside a 16x16 cell (head -> tail, decreasing size).
CLAUDE_SPECS = [
    (0.8, 0.8, 14.4),
    (1.8, 1.8, 12.4),
    (2.6, 2.6, 10.8),
    (3.0, 3.0, 10.0),
]

# Slightly larger bounding box for Gemini's concave 4-point sparkle so its
# visual weight matches Claude's starburst while staying inside the 16x16 cell.
GEMINI_SPECS = [
    (0.3, 0.3, 15.4),
    (1.3, 1.3, 13.4),
    (2.1, 2.1, 11.8),
    (2.6, 2.6, 10.8),
]

DIRS = [(1, 0), (-1, 0), (0, 1), (0, -1)]


def parse_board(svg: str):
    """Extract palette CSS and grid cells {(col, row): level} from snk SVG."""
    root_match = re.search(r':root\{([^}]+)\}', svg)
    if not root_match:
        raise ValueError('Could not find :root CSS variables in input SVG')
    root_css = root_match.group(1)

    level_by_class = dict(
        re.findall(r'\.c\.(c[0-9a-z]+)\{fill:var\(--c(\d)\)', svg)
    )

    grid = {}
    for cid, xs, ys in re.findall(
        r'<rect class="c(?: (c[0-9a-z]+))?" x="(\d+)" y="(\d+)"', svg
    ):
        col = (int(xs) - DOT_OFFSET) // CELL_SIZE
        row = (int(ys) - DOT_OFFSET) // CELL_SIZE
        lvl = int(level_by_class[cid]) if cid in level_by_class else 0
        grid[(col, row)] = lvl

    if not grid:
        raise ValueError('No contribution grid cells found in input SVG')

    return root_css, grid


def ordered_dirs(prefer_dir):
    if prefer_dir in DIRS:
        return [prefer_dir] + [d for d in DIRS if d != prefer_dir]
    return DIRS


def bfs_distances(start, blocked, valid_cells):
    """Compute shortest-path distances from start over valid_cells - blocked."""
    dist = {start: 0}
    q = deque([start])
    while q:
        x, y = q.popleft()
        d = dist[(x, y)] + 1
        for dx, dy in DIRS:
            nb = (x + dx, y + dy)
            if nb in valid_cells and nb not in blocked and nb not in dist:
                dist[nb] = d
                q.append(nb)
    return dist


def reachable_count(start, blocked, valid_cells, limit=8):
    """Count free cells reachable from start up to limit (trap avoidance)."""
    seen = {start}
    q = deque([start])
    while q and len(seen) < limit:
        x, y = q.popleft()
        for dx, dy in DIRS:
            nb = (x + dx, y + dy)
            if nb in valid_cells and nb not in blocked and nb not in seen:
                seen.add(nb)
                q.append(nb)
    return len(seen)


def has_escape(nxt, body, other_blocked, valid_cells):
    """Ensure stepping onto nxt leaves enough open space so the snake won't trap itself."""
    new_body = [nxt] + list(body[:-1])
    blocked = set(new_body) | other_blocked
    return reachable_count(nxt, blocked, valid_cells, limit=8) >= 6


def bfs_step_toward(head, body, targets, hard_blocked, valid_cells, prefer_dir=None, extra_avoid=frozenset(), allow_target_deadend=False):
    """Return the first step on a shortest safe path from head to any cell in targets."""
    if not targets:
        return None

    other_blocked = hard_blocked - set(body)
    for avoid in (extra_avoid, frozenset()):
        blocked = hard_blocked | avoid
        q = deque()
        visited = {head}
        for dx, dy in ordered_dirs(prefer_dir):
            nb = (head[0] + dx, head[1] + dy)
            if nb not in valid_cells or nb in blocked:
                continue
            if nb in targets:
                if allow_target_deadend or has_escape(nb, body, other_blocked, valid_cells):
                    return nb
                continue
            if not has_escape(nb, body, other_blocked, valid_cells):
                continue
            visited.add(nb)
            q.append((nb, nb))

        while q:
            cur, first = q.popleft()
            for dx, dy in DIRS:
                nb = (cur[0] + dx, cur[1] + dy)
                if nb not in valid_cells or nb in blocked or nb in visited:
                    continue
                if nb in targets:
                    return first
                visited.add(nb)
                q.append((nb, first))
    return None


def fallback_step(head, body, hard_blocked, valid_cells, prefer_dir=None, away_from=None):
    """Pick the safest legal move when temporarily blocked from reaching targets."""
    candidates = []
    other_blocked = hard_blocked - set(body)
    for dx, dy in ordered_dirs(prefer_dir):
        nb = (head[0] + dx, head[1] + dy)
        if nb not in valid_cells or nb in hard_blocked:
            continue
        new_body = [nb] + list(body[:-1])
        space = reachable_count(nb, set(new_body) | other_blocked, valid_cells, limit=16)
        dist_away = (
            abs(nb[0] - away_from[0]) + abs(nb[1] - away_from[1])
            if away_from is not None else 0
        )
        straight_bonus = 1 if (dx, dy) == prefer_dir else 0
        candidates.append((space, dist_away, straight_bonus, nb))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    return candidates[0][3]


def other_has_move(other_body, next_self, self_body, valid_cells):
    """Check that moving to next_self does not completely corner the other snake."""
    self_new = {next_self} | set(self_body[:-1])
    oh = other_body[0]
    other_set = set(other_body)
    for dx, dy in DIRS:
        nb = (oh[0] + dx, oh[1] + dy)
        if nb in valid_cells and nb not in other_set and nb not in self_new and nb != next_self:
            return True
    return False


def pick_dock_step(body, dock_cells, entry_cell, dock_seq, phase, other_blocked, soft_avoid, valid_cells, prefer_dir):
    """Advance a returning snake toward its home dock cleanly without colliding with its dock."""
    head = body[0]
    hard_blocked = set(body) | other_blocked
    dock_set = set(dock_cells)

    if phase == 'docked':
        return None, 'docked'

    if phase == 'docking':
        # Find where we are in dock_seq: entry_cell -> dock_seq[0] -> ... -> dock_seq[-1]
        if head == entry_cell:
            nxt = dock_seq[0]
        else:
            idx = dock_seq.index(head)
            nxt = dock_seq[idx + 1]
        if nxt not in other_blocked and nxt not in body:
            new_phase = 'docked' if nxt == dock_seq[-1] else 'docking'
            return nxt, new_phase
        # Other snake briefly obstructing our dock; step aside and re-approach.
        phase = 'approaching'

    # If still occupying any dock cell, first move out of the dock area (prefer rows >= 2).
    if set(body) & dock_set:
        escape_targets = {
            (c, r) for (c, r) in valid_cells
            if (c, r) not in dock_set and r >= 2
            and abs(c - entry_cell[0]) <= 6
        }
        nxt = bfs_step_toward(
            head, body, escape_targets, hard_blocked, valid_cells,
            prefer_dir=prefer_dir, extra_avoid=dock_set | soft_avoid,
        )
        if nxt is None:
            nxt = fallback_step(head, body, hard_blocked, valid_cells, prefer_dir=prefer_dir)
        return nxt, 'approaching'

    # If the other snake is currently inside our dock, wait at row >= 2 so it can exit freely.
    if dock_set & other_blocked:
        yield_targets = {
            (c, r) for (c, r) in valid_cells
            if (c, r) not in dock_set and r >= 2
            and abs(c - entry_cell[0]) <= 8
        }
        nxt = bfs_step_toward(
            head, body, yield_targets, hard_blocked, valid_cells,
            prefer_dir=prefer_dir, extra_avoid=dock_set | {entry_cell} | soft_avoid,
        )
        if nxt is None:
            nxt = fallback_step(head, body, hard_blocked, valid_cells, prefer_dir=prefer_dir)
        return nxt, 'approaching'

    # Ready to begin docking sequence!
    if head == entry_cell:
        nxt = dock_seq[0]
        if nxt not in other_blocked:
            return nxt, 'docking'

    # Approach entry_cell while strictly keeping dock_set clear.
    nxt = bfs_step_toward(
        head, body, {entry_cell}, hard_blocked, valid_cells,
        prefer_dir=prefer_dir, extra_avoid=dock_set | soft_avoid,
        allow_target_deadend=True,
    )
    if nxt is None:
        nxt = fallback_step(
            head, body, hard_blocked | dock_set, valid_cells, prefer_dir=prefer_dir
        )
    if nxt is None:
        nxt = fallback_step(head, body, hard_blocked, valid_cells, prefer_dir=prefer_dir)
    return nxt, 'approaching'


def simulate_two_snakes(grid):
    """Simulate Claude (left) and Gemini (right) eating all colored cells strictly inside the grid."""
    all_cells = set(grid.keys())
    max_col = max(c for c, _ in all_cells)

    # Identify any degree-1 leaf cell (only happens on Sunday when max_col has only row 0).
    leaf_cells = {
        p for p in all_cells
        if sum(1 for dx, dy in DIRS if (p[0] + dx, p[1] + dy) in all_cells) < 2
    }
    valid_cells = all_cells - leaf_cells

    right_col = max_col if (max_col, 1) in valid_cells else max_col - 1

    # Start poses strictly inside the box at opposite sides, facing inward.
    init_a = [(3, 0), (2, 0), (1, 0), (0, 0)]
    dock_seq_a = [(0, 0), (1, 0), (2, 0), (3, 0)]
    entry_a = (0, 1)

    init_b = [(right_col - 3, 0), (right_col - 2, 0), (right_col - 1, 0), (right_col, 0)]
    dock_seq_b = [(right_col, 0), (right_col - 1, 0), (right_col - 2, 0), (right_col - 3, 0)]
    entry_b = (right_col, 1)

    body_a = list(init_a)
    body_b = list(init_b)
    dir_a = (1, 0)
    dir_b = (-1, 0)

    remaining = {p: lvl for p, lvl in grid.items() if lvl > 0 and p in valid_cells}
    leaf_colored = {p: lvl for p, lvl in grid.items() if lvl > 0 and p in leaf_cells}

    history_a = [tuple(body_a)]
    history_b = [tuple(body_b)]
    eaten = []  # list of (tick, pos, level)

    phase_a = 'hunting'
    phase_b = 'hunting'
    tick = 0
    max_ticks = 2500

    while tick < max_ticks:
        if not remaining and phase_a == 'docked' and phase_b == 'docked':
            break

        tick += 1

        if not remaining:
            if phase_a == 'hunting':
                phase_a = 'approaching'
            if phase_b == 'hunting':
                phase_b = 'approaching'

        # Compute target sets when hunting.
        targets_a = set()
        targets_b = set()
        if remaining:
            cur_level = min(remaining.values())
            wave = {p for p, lvl in remaining.items() if lvl == cur_level}
            next_wave = {p for p, lvl in remaining.items() if lvl > cur_level}

            dist_a = bfs_distances(body_a[0], set(body_a) | set(body_b), valid_cells)
            dist_b = bfs_distances(body_b[0], set(body_b) | set(body_a), valid_cells)

            for p in wave:
                da = dist_a.get(p, 9999)
                db = dist_b.get(p, 9999)
                if da < db or (da == db and p[0] <= max_col // 2):
                    targets_a.add(p)
                else:
                    targets_b.add(p)

            # Keep both snakes active when one side clears its share of the wave.
            if not targets_a:
                targets_a = next_wave if next_wave else wave
            if not targets_b:
                targets_b = next_wave if next_wave else wave

        # Alternate move priority each tick for fair weaving.
        a_first = (tick % 2 == 1)
        order = ('a', 'b') if a_first else ('b', 'a')
        chosen = {}

        for who in order:
            if who == 'a':
                body, other_body = body_a, body_b
                phase, other_phase, prefer = phase_a, phase_b, dir_a
                targets = targets_a
                dock_cells, entry, dock_seq = init_a, entry_a, dock_seq_a
                other_next = chosen.get('b')
                other_dock = set(init_b) if phase_b != 'hunting' else frozenset()
            else:
                body, other_body = body_b, body_a
                phase, other_phase, prefer = phase_b, phase_a, dir_b
                targets = targets_b
                dock_cells, entry, dock_seq = init_b, entry_b, dock_seq_b
                other_next = chosen.get('a')
                other_dock = set(init_a) if phase_a != 'hunting' else frozenset()

            if phase == 'docked':
                chosen[who] = None
                continue

            other_blocked = set(other_body)
            if other_next is not None:
                other_blocked.add(other_next)

            if phase == 'hunting':
                hard_blocked = set(body) | other_blocked
                nxt = bfs_step_toward(
                    body[0], body, targets, hard_blocked, valid_cells, prefer_dir=prefer
                )
                if nxt is not None and other_next is None and other_phase != 'docked':
                    if not other_has_move(other_body, nxt, body, valid_cells):
                        nxt = bfs_step_toward(
                            body[0], body, targets, hard_blocked | {nxt}, valid_cells, prefer_dir=prefer
                        )
                if nxt is None:
                    nxt = fallback_step(
                        body[0], body, hard_blocked, valid_cells,
                        prefer_dir=prefer, away_from=other_body[0],
                    )
                chosen[who] = nxt
            else:
                nxt, new_phase = pick_dock_step(
                    body, dock_cells, entry, dock_seq, phase,
                    other_blocked, other_dock, valid_cells, prefer,
                )
                if nxt is not None and other_next is None and other_phase != 'docked' and new_phase == 'approaching':
                    if not other_has_move(other_body, nxt, body, valid_cells):
                        alt = fallback_step(
                            body[0], body, set(body) | other_blocked | {nxt},
                            valid_cells, prefer_dir=prefer, away_from=other_body[0],
                        )
                        if alt is not None:
                            nxt = alt
                chosen[who] = nxt
                if who == 'a':
                    phase_a = new_phase
                else:
                    phase_b = new_phase

        # Apply moves simultaneously.
        if chosen['a'] is not None:
            nxt_a = chosen['a']
            dir_a = (nxt_a[0] - body_a[0][0], nxt_a[1] - body_a[0][1])
            body_a = [nxt_a] + body_a[:-1]
            if nxt_a in remaining:
                eaten.append((tick, nxt_a, remaining.pop(nxt_a)))

        if chosen['b'] is not None:
            nxt_b = chosen['b']
            dir_b = (nxt_b[0] - body_b[0][0], nxt_b[1] - body_b[0][1])
            body_b = [nxt_b] + body_b[:-1]
            if nxt_b in remaining:
                eaten.append((tick, nxt_b, remaining.pop(nxt_b)))
            # Handle rare Sunday degree-1 leaf cell when Gemini passes right beside it.
            if leaf_colored:
                for lp in list(leaf_colored):
                    if abs(nxt_b[0] - lp[0]) + abs(nxt_b[1] - lp[1]) == 1:
                        eaten.append((tick, lp, leaf_colored.pop(lp)))

        history_a.append(tuple(body_a))
        history_b.append(tuple(body_b))

    if remaining:
        raise RuntimeError(f'Failed to eat all cells within {max_ticks} ticks ({len(remaining)} left)')
    if phase_a != 'docked' or phase_b != 'docked':
        raise RuntimeError(f'Failed to dock both snakes: a={phase_a}, b={phase_b}')

    # If a Sunday leaf cell somehow remained (e.g. Gemini never passed (max_col-1, 0)),
    # Gemini always passes (max_col-1, 0) while docking into right_col = max_col-1!
    assert not leaf_colored, f'Unreached leaf cells: {leaf_colored}'

    # Verify all invariants strictly.
    total_ticks = len(history_a) - 1
    assert history_a[0] == history_a[-1], 'Claude did not return to exact start pose'
    assert history_b[0] == history_b[-1], 'Gemini did not return to exact start pose'
    for t in range(total_ticks + 1):
        ha, hb = history_a[t], history_b[t]
        assert all(p in all_cells for p in ha), f'Claude left box at t={t}: {ha}'
        assert all(p in all_cells for p in hb), f'Gemini left box at t={t}: {hb}'
        assert len(set(ha) | set(hb)) == 2 * SNAKE_LEN, f'Collision at t={t}: {ha} vs {hb}'
        if t > 0:
            for k in range(SNAKE_LEN):
                da = abs(ha[k][0] - history_a[t - 1][k][0]) + abs(ha[k][1] - history_a[t - 1][k][1])
                db = abs(hb[k][0] - history_b[t - 1][k][0]) + abs(hb[k][1] - history_b[t - 1][k][1])
                assert da in (0, 1), f'Claude segment {k} jumped at t={t}'
                assert db in (0, 1), f'Gemini segment {k} jumped at t={t}'

    return history_a, history_b, eaten


def fmt_pct(tick: int, total_ticks: int) -> str:
    if tick <= 0:
        return '0%'
    if tick >= total_ticks:
        return '100%'
    s = f'{(tick / total_ticks) * 100:.2f}'.rstrip('0').rstrip('.')
    return s + '%'


def build_segment_keyframes(name: str, positions, total_ticks: int) -> str:
    """Compress collinear/stationary ticks into minimal exact linear CSS keyframes."""
    # Emit knot whenever velocity vector changes (plus start and end).
    knots = [0]
    for t in range(1, total_ticks):
        v_prev = (positions[t][0] - positions[t - 1][0], positions[t][1] - positions[t - 1][1])
        v_next = (positions[t + 1][0] - positions[t][0], positions[t + 1][1] - positions[t][1])
        if v_prev != v_next:
            knots.append(t)
    knots.append(total_ticks)

    # Group identical coordinates to keep CSS compact.
    by_pos = {}
    order = []
    for t in knots:
        pos = positions[t]
        pct = fmt_pct(t, total_ticks)
        if pos not in by_pos:
            by_pos[pos] = []
            order.append(pos)
        if not by_pos[pos] or by_pos[pos][-1] != pct:
            by_pos[pos].append(pct)

    frames = []
    for col, row in order:
        pcts = ','.join(by_pos[(col, row)])
        frames.append(f'{pcts}{{transform:translate({col * CELL_SIZE}px,{row * CELL_SIZE}px)}}')
    return f'@keyframes {name}{{{"".join(frames)}}}'


def base36(n: int) -> str:
    chars = '0123456789abcdefghijklmnopqrstuvwxyz'
    if n == 0:
        return '0'
    out = []
    while n:
        n, r = divmod(n, 36)
        out.append(chars[r])
    return ''.join(reversed(out))


def build_svg(root_css: str, grid, history_a, history_b, eaten) -> str:
    total_ticks = len(history_a) - 1
    dur_ms = max(total_ticks * TICK_MS, 1000)

    max_col = max(c for c, _ in grid)
    max_row = max(r for _, r in grid)
    board_w = (max_col + 1) * CELL_SIZE
    board_h = (max_row + 1) * CELL_SIZE
    pad = 8
    bar_y = board_h + 20
    bar_h = 12
    vb_x = -pad
    vb_y = -pad
    vb_w = board_w + 2 * pad
    vb_h = bar_y + bar_h + 2 * pad

    css = [
        f':root{{{root_css}}}',
        f'.c{{shape-rendering:geometricPrecision;fill:var(--ce);stroke-width:1px;'
        f'stroke:var(--cb);animation:none {dur_ms}ms linear infinite;width:{DOT_SIZE}px;height:{DOT_SIZE}px}}',
    ]

    eaten_tick = {pos: t for t, pos, _ in eaten}

    # Board cells + cell fade-out keyframes.
    cell_rects = []
    cid_idx = 0
    for (col, row) in sorted(grid.keys()):
        lvl = grid[(col, row)]
        x = col * CELL_SIZE + DOT_OFFSET
        y = row * CELL_SIZE + DOT_OFFSET
        if lvl > 0 and (col, row) in eaten_tick:
            cname = f'c{base36(cid_idx)}'
            cid_idx += 1
            t_eat = eaten_tick[(col, row)]
            p0 = fmt_pct(max(t_eat - 1, 0), total_ticks)
            p1 = fmt_pct(t_eat, total_ticks)
            if p0 == p1:
                # Edge case when tick 1 rounds identically; use 0.01% step.
                p0 = f'{max((t_eat / total_ticks) * 100 - 0.02, 0):.2f}%'
            css.append(
                f'@keyframes {cname}{{0%,{p0}{{fill:var(--c{lvl})}}'
                f'{p1},100%{{fill:var(--ce)}}}}'
                f'.c.{cname}{{fill:var(--c{lvl});animation-name:{cname}}}'
            )
            cell_rects.append(f'<rect class="c {cname}" x="{x}" y="{y}" rx="2" ry="2"/>')
        else:
            cell_rects.append(f'<rect class="c" x="{x}" y="{y}" rx="2" ry="2"/>')

    # Progress bar (.u) grouped into contiguous runs of the same contribution level.
    u_rects = []
    if eaten:
        css.append(
            f'.u{{transform-origin:0 0;transform:scale(0,1);'
            f'animation:none linear {dur_ms}ms infinite}}'
        )
        runs = []
        for t_eat, _pos, lvl in eaten:
            if runs and runs[-1][0] == lvl:
                runs[-1][1].append(t_eat)
            else:
                runs.append((lvl, [t_eat]))

        total_eaten = len(eaten)
        cursor = 0
        for idx, (lvl, ticks) in enumerate(runs):
            uname = f'u{base36(idx)}'
            run_len = len(ticks)
            x_start = (cursor / total_eaten) * board_w
            w_run = (run_len / total_eaten) * board_w
            # Slight overlap prevents subpixel hairlines between adjacent bars.
            w_draw = w_run + (0.6 if idx < len(runs) - 1 else 0.0)
            cursor += run_len

            # Build step growth keyframes for this run.
            kf_parts = []
            # Aggregate multiple cells eaten on the same tick.
            tick_counts = []
            for tk in ticks:
                if tick_counts and tick_counts[-1][0] == tk:
                    tick_counts[-1][1] += 1
                else:
                    tick_counts.append([tk, 1])

            first_t = tick_counts[0][0]
            p_before = fmt_pct(max(first_t - 1, 0), total_ticks)
            kf_parts.append(f'0%,{p_before}{{transform:scale(0,1)}}')

            done = 0
            for j, (tk, cnt) in enumerate(tick_counts):
                done += cnt
                frac = done / run_len
                p_cur = fmt_pct(tk, total_ticks)
                if j + 1 < len(tick_counts):
                    p_hold = fmt_pct(max(tick_counts[j + 1][0] - 1, tk), total_ticks)
                    if p_hold != p_cur:
                        kf_parts.append(f'{p_cur},{p_hold}{{transform:scale({frac:.3f},1)}}')
                    else:
                        kf_parts.append(f'{p_cur}{{transform:scale({frac:.3f},1)}}')
                else:
                    kf_parts.append(f'{p_cur},100%{{transform:scale(1,1)}}')

            css.append(
                f'@keyframes {uname}{{{"".join(kf_parts)}}}'
                f'.u.{uname}{{fill:var(--c{lvl});animation-name:{uname};'
                f'transform-origin:{x_start:.1f}px 0}}'
            )
            u_rects.append(
                f'<rect class="u {uname}" height="{bar_h}" width="{w_draw:.1f}" '
                f'x="{x_start:.1f}" y="{bar_y}"/>'
            )

    # Snake CSS (Claude = .s, Gemini = .g).
    css.append(
        f'.s{{shape-rendering:geometricPrecision;fill:var(--cs);'
        f'animation:none linear {dur_ms}ms infinite}}'
    )
    css.append(
        f'.g{{shape-rendering:geometricPrecision;'
        f'animation:none linear {dur_ms}ms infinite}}'
    )

    claude_els = []
    gemini_els = []
    for k in range(SNAKE_LEN):
        pos_a = [history_a[t][k] for t in range(total_ticks + 1)]
        pos_b = [history_b[t][k] for t in range(total_ticks + 1)]

        css.append(build_segment_keyframes(f's{k}', pos_a, total_ticks))
        c0, r0 = pos_a[0]
        css.append(
            f'.s.s{k}{{transform:translate({c0 * CELL_SIZE}px,{r0 * CELL_SIZE}px);'
            f'animation-name:s{k}}}'
        )

        css.append(build_segment_keyframes(f'g{k}', pos_b, total_ticks))
        c1, r1 = pos_b[0]
        css.append(
            f'.g.g{k}{{transform:translate({c1 * CELL_SIZE}px,{r1 * CELL_SIZE}px);'
            f'animation-name:g{k}}}'
        )

        ox_c, oy_c, w_c = CLAUDE_SPECS[k]
        ox_g, oy_g, w_g = GEMINI_SPECS[k]
        scale_c = round(w_c / CLAUDE_UNITS, 4)
        scale_g = round(w_g / GEMINI_UNITS, 4)
        claude_els.append(
            f'<g class="s s{k}"><use href="#cl" transform="translate({ox_c},{oy_c}) scale({scale_c})"/></g>'
        )
        gemini_els.append(
            f'<g class="g g{k}"><use href="#gm" transform="translate({ox_g},{oy_g}) scale({scale_g})"/></g>'
        )

    defs = (
        '<defs>'
        f'<path id="cl" d="{CLAUDE_LOGO}"/>'
        '<linearGradient id="gm-grad" x1="0%" y1="0%" x2="100%" y2="100%">'
        '<stop offset="0%" stop-color="#1BA1E3"/>'
        '<stop offset="45%" stop-color="#4285F4"/>'
        '<stop offset="78%" stop-color="#9B72CB"/>'
        '<stop offset="100%" stop-color="#D96570"/>'
        '</linearGradient>'
        f'<path id="gm" fill="url(#gm-grad)" d="{GEMINI_LOGO}"/>'
        '</defs>'
    )

    # Render tail-to-head so heads sit on top of trailing segments.
    snakes_markup = ''.join(reversed(claude_els)) + ''.join(reversed(gemini_els))

    return (
        f'<svg viewBox="{vb_x} {vb_y} {vb_w} {vb_h}" width="{vb_w}" height="{vb_h}" '
        f'xmlns="http://www.w3.org/2000/svg">'
        '<desc>Dual Claude &amp; Gemini contribution graph snakes</desc>'
        f'<style>{"".join(css)}</style>'
        f'{defs}'
        f'{"".join(cell_rects)}'
        f'{"".join(u_rects)}'
        f'{snakes_markup}'
        '</svg>'
    )


def snakeify(svg: str) -> str:
    root_css, grid = parse_board(svg)
    history_a, history_b, eaten = simulate_two_snakes(grid)
    return build_svg(root_css, grid, history_a, history_b, eaten)


def main(paths):
    for f in paths:
        with open(f, encoding='utf-8') as fh:
            s = fh.read()
        root_css, grid = parse_board(s)
        history_a, history_b, eaten = simulate_two_snakes(grid)
        out = build_svg(root_css, grid, history_a, history_b, eaten)
        with open(f, 'w', encoding='utf-8') as fh:
            fh.write(out)
        print(
            f'{f}: dual snakes simulated {len(history_a) - 1} ticks, '
            f'ate {len(eaten)} cells, {len(out) // 1024} KB'
        )


if __name__ == '__main__':
    args = sys.argv[1:] or sorted(glob.glob('dist/*.svg'))
    main(args)
