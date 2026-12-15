#!/usr/bin/env python3
"""Generate an animated GitHub contribution snake SVG from real GitHub activity."""

from __future__ import annotations

import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USERNAME", "septilex")
OUTPUT_PATH = Path(os.environ.get("SNAKE_OUTPUT", "assets/contribution-snake.svg"))

# Near-black, muted gold, warm yellow, grey, charcoal, subtle orange palette
PALETTE = {
    "bg": "#0A0A0C",
    "panel_bg": "#0F0F13",
    "border": "#232329",
    "panel_border": "#1C1C22",
    "text_primary": "#EDEDEF",
    "text_muted": "#8B8E98",
    "text_dim": "#5A5D68",
    "accent_gold": "#C99A2E",
    "accent_yellow": "#F6C445",
    "accent_orange": "#D97724",
    "cell_empty": "#16161B",
    "cell_empty_stroke": "#1F1F26",
    "levels": {
        0: "#16161B",
        1: "#4D3B16",
        2: "#8F6A1E",
        3: "#D49B27",
        4: "#F6C445",
    },
    "snake_segments": [
        ("#FFE07D", "#D97724", 11.0, 3.5),  # Head (warm yellow + subtle orange rim)
        ("#F6C445", "#B8841B", 10.0, 3.0),
        ("#E0A42E", "#9C6B19", 9.4, 2.8),
        ("#D97724", "#8F4A14", 8.6, 2.6),   # Subtle orange mid-body accent
        ("#B5691D", "#784212", 7.8, 2.4),
        ("#8A5018", "#593210", 7.0, 2.2),
        ("#5C3714", "#3D230D", 6.2, 2.0),
    ],
}

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            contributionLevel
          }
        }
      }
    }
  }
}
"""

LEVEL_MAP = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}


def fetch_from_public_calendar(username: str) -> tuple[list[tuple[datetime.date, int, int]], int]:
    """Fetch daily contribution dates, levels (0-4), and exact counts from GitHub's calendar endpoint."""
    url = f"https://github.com/users/{username}/contributions"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "septilex-contribution-snake/1.0",
            "Accept": "text/html",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8")

    # Parse <td ... data-date="YYYY-MM-DD" id="..." ... data-level="N"> regardless of attribute order
    td_tags = re.findall(r"<td\b[^>]*ContributionCalendar-day[^>]*>", html)
    tips = dict(re.findall(r'for="([^"]+)"[^>]*>\s*([^<]+?)\s*</tool-tip>', html))

    days: list[tuple[datetime.date, int, int]] = []
    for tag in td_tags:
        date_m = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', tag)
        id_m = re.search(r'id="([^"]+)"', tag)
        lvl_m = re.search(r'data-level="(\d)"', tag)
        if not (date_m and id_m and lvl_m):
            continue
        dt = datetime.date.fromisoformat(date_m.group(1))
        lvl = int(lvl_m.group(1))
        tip_text = tips.get(id_m.group(1), "")
        cnt_m = re.match(r"^(\d[\d,]*)\s+contribution", tip_text)
        cnt = int(cnt_m.group(1).replace(",", "")) if cnt_m else 0
        days.append((dt, lvl, cnt))

    if not days:
        raise RuntimeError(f"Failed to parse contribution calendar days from {url}")

    days.sort(key=lambda item: item[0])
    total = sum(cnt for _, _, cnt in days)
    return days, total


def fetch_from_graphql(username: str, token: str) -> tuple[list[tuple[datetime.date, int, int]], int]:
    """Fetch contribution calendar via GitHub GraphQL API when a token is provided."""
    payload = json.dumps({"query": GRAPHQL_QUERY, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "septilex-contribution-snake/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    cal = data["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    days: list[tuple[datetime.date, int, int]] = []
    for week in cal["weeks"]:
        for day in week["contributionDays"]:
            dt = datetime.date.fromisoformat(day["date"])
            lvl = LEVEL_MAP[day["contributionLevel"]]
            cnt = int(day["contributionCount"])
            days.append((dt, lvl, cnt))
    days.sort(key=lambda item: item[0])
    return days, int(cal["totalContributions"])


def fetch_contributions(username: str) -> tuple[list[tuple[datetime.date, int, int]], int]:
    """Retrieve real daily contribution data, preferring public profile calendar for full accuracy."""
    try:
        return fetch_from_public_calendar(username)
    except Exception as public_err:
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            try:
                return fetch_from_graphql(username, token)
            except Exception as gql_err:
                raise RuntimeError(
                    f"Public fetch failed ({public_err}); GraphQL fallback failed ({gql_err})"
                ) from gql_err
        raise


def bfs_nearest(
    start: tuple[int, int],
    targets: set[tuple[int, int]],
    max_w: int,
    prev_dir: tuple[int, int],
) -> list[tuple[int, int]]:
    """Find shortest orthogonal path to the nearest unvisited active cell."""
    dirs = [(0, 1), (0, -1), (1, 0), (-1, 0)]
    if prev_dir in dirs:
        dirs = [prev_dir] + [d for d in dirs if d != prev_dir]

    q = deque([(start, [start])])
    seen = {start}
    while q:
        cur, path = q.popleft()
        if cur in targets:
            return path
        cx, cy = cur
        for dx, dy in dirs:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx <= max_w and 0 <= ny <= 6 and (nx, ny) not in seen:
                seen.add((nx, ny))
                q.append(((nx, ny), path + [(nx, ny)]))
    raise RuntimeError("No orthogonal path found to remaining targets")


def bfs_to(
    start: tuple[int, int],
    goal: tuple[int, int],
    max_w: int,
    forbidden_last_from: tuple[int, int] | None = None,
) -> list[tuple[int, int]]:
    """Find shortest orthogonal path between two grid coordinates, avoiding a 180-degree reversal."""
    q = deque([(start, [start])])
    seen = {start}
    while q:
        cur, path = q.popleft()
        cx, cy = cur
        for dx, dy in [(0, -1), (-1, 0), (0, 1), (1, 0)]:
            nx, ny = cx + dx, cy + dy
            if (nx, ny) == goal:
                if forbidden_last_from is not None and cur == forbidden_last_from:
                    continue
                return path + [goal]
            if 0 <= nx <= max_w and 0 <= ny <= 6 and (nx, ny) not in seen and (nx, ny) != goal:
                seen.add((nx, ny))
                q.append(((nx, ny), path + [(nx, ny)]))
    raise RuntimeError("No return path found")


def plan_snake_tour(
    grid: dict[tuple[int, int], tuple[datetime.date, int, int]], max_w: int
) -> tuple[list[tuple[int, int]], dict[tuple[int, int], int]]:
    """Build a closed orthogonal loop visiting every non-zero contribution cell."""
    active = {pos for pos, (_, lvl, cnt) in grid.items() if cnt > 0 or lvl > 0}
    start = (0, 0)
    if start not in grid:
        start = min(grid.keys())

    full_path = [start]
    eat_step: dict[tuple[int, int], int] = {}
    remaining = set(active)
    if start in remaining:
        remaining.remove(start)
        eat_step[start] = 0

    cur = start
    prev_dir = (0, 1)
    while remaining:
        seg = bfs_nearest(cur, remaining, max_w, prev_dir)
        for pos in seg[1:]:
            prev_dir = (pos[0] - full_path[-1][0], pos[1] - full_path[-1][1])
            full_path.append(pos)
            idx = len(full_path) - 1
            if pos in remaining:
                remaining.remove(pos)
                eat_step[pos] = idx
        cur = full_path[-1]

    ret = bfs_to(cur, start, max_w, forbidden_last_from=full_path[1] if len(full_path) > 1 else None)
    for pos in ret[1:]:
        full_path.append(pos)

    return full_path, eat_step


def compress_path_corners(path: list[tuple[int, int]]) -> list[tuple[int, tuple[int, int]]]:
    """Keep start, corner/turn vertices, and end so linear CSS interpolation stays exact."""
    if len(path) <= 2:
        return list(enumerate(path))
    points: list[tuple[int, tuple[int, int]]] = [(0, path[0])]
    for i in range(1, len(path) - 1):
        dx1 = path[i][0] - path[i - 1][0]
        dy1 = path[i][1] - path[i - 1][1]
        dx2 = path[i + 1][0] - path[i][0]
        dy2 = path[i + 1][1] - path[i][1]
        if (dx1, dy1) != (dx2, dy2):
            points.append((i, path[i]))
    points.append((len(path) - 1, path[-1]))
    return points


def build_svg(
    username: str,
    days: list[tuple[datetime.date, int, int]],
    total_contributions: int,
) -> str:
    """Render the self-contained animated SVG with zero JavaScript."""
    start_date = days[0][0]
    end_date = days[-1][0]
    # Align grid columns to Sunday-Saturday weeks matching GitHub's calendar
    grid_origin_date = start_date - datetime.timedelta(days=(start_date.weekday() + 1) % 7)

    grid: dict[tuple[int, int], tuple[datetime.date, int, int]] = {}
    for dt, lvl, cnt in days:
        offset = (dt - grid_origin_date).days
        w = offset // 7
        d = offset % 7
        grid[(w, d)] = (dt, lvl, cnt)

    max_w = max(w for w, _ in grid)
    active_days = sum(1 for _, lvl, cnt in days if cnt > 0 or lvl > 0)

    # Layout constants
    width = 826
    height = 222
    grid_x = 58
    grid_y = 76
    cell_size = 11
    cell_gap = 3
    step = cell_size + cell_gap  # 14px

    def cell_xy(col: int, row: int) -> tuple[int, int]:
        return grid_x + col * step, grid_y + row * step

    def cell_center(col: int, row: int) -> tuple[float, float]:
        x, y = cell_xy(col, row)
        return x + cell_size / 2.0, y + cell_size / 2.0

    # Plan snake tour & animations
    tour, eat_step = plan_snake_tour(grid, max_w)
    total_steps = len(tour) - 1
    duration_sec = round(max(28.0, total_steps * 0.095), 2)
    step_sec = duration_sec / total_steps

    corner_points = compress_path_corners(tour)
    snake_kf_parts = []
    for step_idx, (col, row) in corner_points:
        pct = round(100.0 * step_idx / total_steps, 3)
        cx, cy = cell_center(col, row)
        pct_str = f"{pct:g}%"
        snake_kf_parts.append(f"{pct_str}{{transform:translate({cx:g}px,{cy:g}px)}}")
    snake_keyframes = "@keyframes snk{" + "".join(snake_kf_parts) + "}"

    # Cell eat animations (grouped cleanly per unique step index)
    eat_kf_rules = []
    step_to_class: dict[int, str] = {}
    for pos, s_idx in sorted(eat_step.items(), key=lambda kv: kv[1]):
        if s_idx in step_to_class:
            continue
        cls = f"e{s_idx}"
        step_to_class[s_idx] = cls
        pct = 100.0 * s_idx / total_steps
        if s_idx == 0:
            rule = f"@keyframes {cls}{{0%,92%{{opacity:0}}97%,100%{{opacity:1}}}}.{cls}{{animation:{cls} {duration_sec:g}s linear infinite}}"
        else:
            p1 = round(pct, 2)
            p2 = round(min(pct + 0.35, 91.5), 2)
            rule = (
                f"@keyframes {cls}{{0%,{p1:g}%{{opacity:1}}"
                f"{p2:g}%,92%{{opacity:0}}97%,100%{{opacity:1}}}}"
                f".{cls}{{animation:{cls} {duration_sec:g}s linear infinite}}"
            )
        eat_kf_rules.append(rule)

    # Month labels placed on the first week column where each month begins
    month_labels_svg = []
    seen_months: set[tuple[int, int]] = set()
    last_label_x = -999
    for w in range(max_w + 1):
        # Find first date present in this week column
        week_dates = [grid[(w, d)][0] for d in range(7) if (w, d) in grid]
        if not week_dates:
            continue
        first_dt = week_dates[0]
        # Prefer labeling the week containing day 1..7 of a month
        month_dt = next((dt for dt in week_dates if dt.day <= 7), first_dt)
        ym = (month_dt.year, month_dt.month)
        if ym not in seen_months:
            seen_months.add(ym)
            lx = grid_x + w * step
            if lx - last_label_x >= 26:
                label = month_dt.strftime("%b").upper()
                month_labels_svg.append(
                    f'<text x="{lx}" y="63" class="lbl">{label}</text>'
                )
                last_label_x = lx

    # Day labels (Mon, Wed, Fri)
    day_labels_svg = [
        f'<text x="48" y="{grid_y + 1 * step + 9}" text-anchor="end" class="lbl">MON</text>',
        f'<text x="48" y="{grid_y + 3 * step + 9}" text-anchor="end" class="lbl">WED</text>',
        f'<text x="48" y="{grid_y + 5 * step + 9}" text-anchor="end" class="lbl">FRI</text>',
    ]

    # Grid cells: base empty sockets + animated active contribution overlays
    base_cells_svg = []
    active_by_level: dict[int, list[str]] = {1: [], 2: [], 3: [], 4: []}
    for w in range(max_w + 1):
        for d in range(7):
            if (w, d) not in grid:
                continue
            dt, lvl, cnt = grid[(w, d)]
            x, y = cell_xy(w, d)
            base_cells_svg.append(
                f'<rect x="{x}" y="{y}" width="{cell_size}" height="{cell_size}" rx="2.5"/>'
            )
            if cnt > 0 or lvl > 0:
                eff_lvl = max(1, min(4, lvl if lvl > 0 else 1))
                s_idx = eat_step[(w, d)]
                cls = step_to_class[s_idx]
                active_by_level[eff_lvl].append(
                    f'<rect x="{x}" y="{y}" width="{cell_size}" height="{cell_size}" rx="2.5" class="{cls}"/>'
                )

    active_groups_svg = [
        f'<g fill="{PALETTE["levels"][lvl]}">{"".join(rects)}</g>'
        for lvl, rects in active_by_level.items()
        if rects
    ]

    # Snake segments (tail-to-head render order so head renders on top)
    snake_segments_svg = []
    segs = PALETTE["snake_segments"]
    for idx in range(len(segs) - 1, -1, -1):
        fill, stroke, size, rx = segs[idx]
        half = size / 2.0
        delay = -idx * step_sec
        delay_attr = f"animation-delay:{delay:.3f}s" if idx > 0 else ""
        style_val = f"animation:snk {duration_sec:g}s linear infinite;{delay_attr}".rstrip(";")
        snake_segments_svg.append(
            f'<g style="{style_val}">'
            f'<rect x="{-half:g}" y="{-half:g}" width="{size:g}" height="{size:g}" rx="{rx:g}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="0.9"/>'
            f'</g>'
        )

    # Intensity legend
    legend_x_end = 797
    legend_y = 191
    legend_cells = []
    swatch_start_x = legend_x_end - 34 - 5 * 14
    legend_cells.append(
        f'<text x="{swatch_start_x - 8}" y="{legend_y + 9}" text-anchor="end" class="lbl">LESS</text>'
    )
    for lvl in range(5):
        sx = swatch_start_x + lvl * 14
        stroke_attr = (
            f' stroke="{PALETTE["cell_empty_stroke"]}" stroke-width="0.6"' if lvl == 0 else ""
        )
        legend_cells.append(
            f'<rect x="{sx}" y="{legend_y}" width="11" height="11" rx="2.5" '
            f'fill="{PALETTE["levels"][lvl]}"{stroke_attr}/>'
        )
    legend_cells.append(
        f'<text x="{legend_x_end}" y="{legend_y + 9}" text-anchor="end" class="lbl">MORE</text>'
    )

    date_span = f"{start_date.strftime('%b %Y').upper()} – {end_date.strftime('%b %Y').upper()}"
    panel_w = (max_w + 1) * step - cell_gap + 14
    panel_h = 7 * step - cell_gap + 14

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="Contribution Activity Snake for @{username}">
  <style>
    .title{{font:700 12px/1 'Inter',-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;letter-spacing:.14em;fill:{PALETTE["text_primary"]}}}
    .handle{{font:600 11px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;fill:{PALETTE["accent_gold"]}}}
    .meta{{font:500 10.5px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;fill:{PALETTE["text_muted"]}}}
    .meta-strong{{font:700 10.5px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;fill:{PALETTE["accent_yellow"]}}}
    .lbl{{font:500 9.5px/1 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;fill:{PALETTE["text_dim"]};letter-spacing:.05em}}
    {snake_keyframes}
    {"".join(eat_kf_rules)}
  </style>

  <!-- Card Surface -->
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" fill="{PALETTE["bg"]}" stroke="{PALETTE["border"]}" stroke-width="1"/>
  <line x1="24" y1="1" x2="180" y2="1" stroke="{PALETTE["accent_gold"]}" stroke-width="1.5" stroke-opacity="0.7"/>

  <!-- Header -->
  <circle cx="30" cy="30" r="3.5" fill="{PALETTE["accent_yellow"]}"/>
  <circle cx="30" cy="30" r="6" fill="{PALETTE["accent_orange"]}" fill-opacity="0.18"/>
  <text x="44" y="34" class="title">CONTRIBUTION ACTIVITY<tspan dx="10" class="handle">@{username}</tspan></text>

  <text x="797" y="34" text-anchor="end" class="meta"><tspan class="meta-strong">{total_contributions:,}</tspan> CONTRIBUTIONS · <tspan class="meta-strong">{active_days}</tspan> ACTIVE DAYS · {date_span}</text>

  <!-- Grid Panel -->
  <rect x="{grid_x - 7}" y="{grid_y - 7}" width="{panel_w}" height="{panel_h}" rx="7" fill="{PALETTE["panel_bg"]}" stroke="{PALETTE["panel_border"]}" stroke-width="1"/>

  <!-- Axes Labels -->
  {"".join(month_labels_svg)}
  {"".join(day_labels_svg)}

  <!-- Contribution Cells -->
  <g fill="{PALETTE["cell_empty"]}" stroke="{PALETTE["cell_empty_stroke"]}" stroke-width="0.6">{"".join(base_cells_svg)}</g>
  {"".join(active_groups_svg)}

  <!-- Animated Snake -->
  {"".join(snake_segments_svg)}

  <!-- Footer -->
  <text x="58" y="{legend_y + 9}" class="lbl">@{username} · LIVE CONTRIBUTION TELEMETRY</text>
  {"".join(legend_cells)}
</svg>"""
    return svg


def main() -> int:
    days, total = fetch_contributions(USERNAME)
    svg = build_svg(USERNAME, days, total)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(svg, encoding="utf-8")
    print(
        f"Generated {OUTPUT_PATH} for @{USERNAME}: "
        f"{len(days)} days, {total} contributions, {OUTPUT_PATH.stat().st_size} bytes"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
