#!/usr/bin/env python3
"""
生成中国节假日日历 SVG（当月 + 下月）
数据源: NateScarlet/holiday-cn (GitHub)，失败时 fallback 到硬编码数据
用法: python3 generate-holiday-svg.py
输出: holiday/holiday-calendar.svg，并同步 README 中的日历版本号
"""

import datetime
import calendar
import hashlib
from pathlib import Path
import json
import os
import re
import ssl
import sys
import urllib.request
import urllib.error

# ========== 远程数据源 ==========
HOLIDAY_CN_URL = "https://raw.githubusercontent.com/NateScarlet/holiday-cn/master/{year}.json"
# ========== 本地缓存目录（远程拉取成功后自动保存，作为下次 fallback）==========
CACHE_DIR = os.path.join(os.path.dirname(__file__), "cache")


def save_year_cache(year: int, data: dict):
    """把远程拉到的 {date_str: (name, is_off)} 保存为本地 JSON 缓存"""
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR, f"{year}.json")
    serializable = {d: list(v) for d, v in data.items()}
    with open(cache_path, "w") as f:
        json.dump(serializable, f, ensure_ascii=False, indent=2)
    print(f"  💾 缓存 {year} 年数据 → {cache_path}")


def load_year_cache(year: int):
    """从本地缓存加载某年份数据，返回 {date_str: (name, is_off)} 或 None"""
    cache_path = os.path.join(CACHE_DIR, f"{year}.json")
    if not os.path.isfile(cache_path):
        return None
    try:
        raw = json.load(open(cache_path))
        result = {d: tuple(v) for d, v in raw.items()}
        print(f"  📂 {year} 年数据: {len(result)} 条 (source: 本地缓存)")
        return result
    except Exception as e:
        print(f"  ⚠️  {year} 年缓存损坏: {e}")
        return None


def fetch_year_holidays(year: int):
    """从远程 API 拉取指定年份的节假日数据，返回 {date_str: (name, is_off_day)}"""
    url = HOLIDAY_CN_URL.format(year=year)
    for use_ssl_ctx in (True, False):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "holiday-svg-generator"})
            if use_ssl_ctx:
                ctx = ssl.create_default_context()
            else:
                ctx = ssl._create_unverified_context()
            with urllib.request.urlopen(req, timeout=10, context=ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            result = {}
            for d in data.get("days", []):
                result[d["date"]] = (d["name"], d["isOffDay"])
            print(f"  ✅ {year} 年数据: {len(result)} 条 (source: holiday-cn)")
            save_year_cache(year, result)
            return result
        except Exception as e:
            last_error = e
    print(f"  ⚠️  {year} 年远程拉取失败: {last_error}")
    return None


def build_holiday_map(today: datetime.date):
    """合并前年(仅 1 月需要) + 当前年 + 下一年，返回 {date: (name, is_off_day)}
    1 月要带上前年，避免 跨年假期（12/31–1/2）被裁掉真实起点。"""
    current_year = today.year
    years = [current_year, current_year + 1]
    if today.month == 1:
        years = [current_year - 1, current_year, current_year + 1]

    holiday_map = {}
    source_used = "holiday-cn"

    for year in years:
        remote = fetch_year_holidays(year)
        if remote:
            for date_str, (name, is_off) in remote.items():
                d = datetime.date.fromisoformat(date_str)
                holiday_map[d] = (name, is_off)
        else:
            # 远程失败 → 尝试本地缓存
            cached = load_year_cache(year)
            if cached:
                source_used = source_used if source_used != "holiday-cn" else "hybrid"
                for date_str, (name, is_off) in cached.items():
                    d = datetime.date.fromisoformat(date_str)
                    holiday_map[d] = (name, is_off)
            else:
                print(f"  ⚠️  {year} 年无远程数据也无本地缓存，跳过")

    return holiday_map, source_used


def get_holiday_info(d: datetime.date, holiday_map: dict):
    """返回 (类型, 节日名) 类型: 'holiday' | 'makeup' | 'weekend' | 'workday'"""
    if d in holiday_map:
        name, is_off = holiday_map[d]
        if is_off:
            return "holiday", name
        else:
            return "makeup", name
    # 周末
    if d.weekday() >= 5:
        return "weekend", None
    return "workday", None


_CN_DIGITS = "零一二三四五六七八九十"


def cn_day_word(n: int) -> str:
    """1 → 一, 10 → 十, 11 → 十一。法定假期通常不超过 10 天。"""
    if n <= 10:
        return _CN_DIGITS[n]
    if n < 20:
        return "十" + (_CN_DIGITS[n - 10] if n > 10 else "")
    tens, ones = divmod(n, 10)
    return _CN_DIGITS[tens] + "十" + (_CN_DIGITS[ones] if ones else "")


def off_day_spans(holiday_map: dict):
    """从全量放假日切出「同名 + 日期连续」的假期段。调休上班日不入段。

    输入: { date: (name, is_off) }
    演变: 放假日按日期排序 → 同名且相差 1 天则并入当前段 → 否则新开一段
    输出: [(name, [date, ...]), ...]  段内连续、按起点排序
    """
    off_days = sorted((d, name) for d, (name, is_off) in holiday_map.items() if is_off)
    spans = []
    one_day = datetime.timedelta(days=1)
    for d, name in off_days:
        if spans:
            prev_name, prev_dates = spans[-1]
            if name == prev_name and d == prev_dates[-1] + one_day:
                prev_dates.append(d)
                continue
        spans.append((name, [d]))
    return spans


def display_window(today: datetime.date, months_ahead: int):
    """展示窗口：本月 1 号 → 往后 months_ahead 个月的月末。
    只决定底部要不要出现这段假期，不裁切假期的真实起止日。"""
    window_start = today.replace(day=1)
    y, m = today.year, today.month
    for _ in range(months_ahead - 1):
        m += 1
        if m > 12:
            m = 1
            y += 1
    window_end = datetime.date(y, m, calendar.monthrange(y, m)[1])
    return window_start, window_end


def collect_upcoming_holidays(today: datetime.date, holiday_map: dict, months_ahead: int = 2):
    """收集窗口内尚未结束的假期段。

    每条:
      name / start / end  — 真实假期（不被窗口裁切）
      total_days          — 放假天数（连续段长度）
      days_until          — 未开始时的倒计时；进行中为 0
      day_n               — 0=未开始；1=第一天；2=第二天…
    """
    window_start, window_end = display_window(today, months_ahead)
    result = []
    for name, dates in off_day_spans(holiday_map):
        start, end = dates[0], dates[-1]
        if end < today:
            continue
        if end < window_start or start > window_end:
            continue
        in_progress = start <= today
        result.append({
            "name": name,
            "start": start,
            "end": end,
            "total_days": len(dates),
            "days_until": 0 if in_progress else (start - today).days,
            "day_n": (dates.index(today) + 1) if in_progress else 0,
        })
    return result


def format_holiday_line(item: dict) -> str:
    """底部提示 / 日志共用同一条文案，避免两处各算各的。"""
    name, start, end = item["name"], item["start"], item["end"]
    total, day_n = item["total_days"], item["day_n"]
    if day_n == 0:
        return (
            f"📅 {name} ({start.month}/{start.day}–{end.month}/{end.day})"
            f" · 还有 {item['days_until']} 天 · 共 {total} 天"
        )
    return f"🎉 今天是 {name} 假期第{cn_day_word(day_n)}天！共 {total} 天"


def month_calendar(year: int, month: int):
    cal = calendar.Calendar(firstweekday=0)
    return cal.monthdatescalendar(year, month)


# ========== SVG 参数 ==========
CELL_W = 48
CELL_H = 44
DAY_LABEL_H = 22
MONTH_TITLE_H = 48
GAP = 24
PADDING = 20

COLORS = {
    "bg": "#ffffff",
    "text": "#24292f",
    "muted": "#57606a",
    "weekend": "#57606a",
    "holiday_bg": "#ffe5e5",
    "holiday_fg": "#cf222e",
    "makeup_bg": "#ddf4ff",
    "makeup_fg": "#0969da",
    "today_bg": "#1f883d",
    "today_fg": "#ffffff",
    "cross_month": "#d0d7de",
}


def render_month(target_year, target_month, x_offset, today, holiday_map):
    weeks = month_calendar(target_year, target_month)
    y = MONTH_TITLE_H + DAY_LABEL_H + PADDING

    chinese_months = ["一月", "二月", "三月", "四月", "五月", "六月",
                       "七月", "八月", "九月", "十月", "十一月", "十二月"]
    parts = [
        f'<text x="{x_offset + PADDING}" y="{MONTH_TITLE_H}" font-size="20" font-weight="600" fill="{COLORS["text"]}">{target_year}年 {chinese_months[target_month - 1]}</text>'
    ]

    week_labels = ["一", "二", "三", "四", "五", "六", "日"]
    for i, label in enumerate(week_labels):
        cx = x_offset + PADDING + i * CELL_W + CELL_W / 2
        cy = MONTH_TITLE_H + DAY_LABEL_H / 2 + 12
        color = COLORS["holiday_fg"] if i >= 5 else COLORS["muted"]
        parts.append(
            f'<text x="{cx}" y="{cy}" font-size="13" fill="{color}" text-anchor="middle" font-weight="500">{label}</text>'
        )

    holiday_group_start = {}

    for row_idx, week in enumerate(weeks):
        for col_idx, d in enumerate(week):
            cx = x_offset + PADDING + col_idx * CELL_W
            cy = y + row_idx * CELL_H
            cell_x = cx + 2
            cell_y = cy + 2
            cw = CELL_W - 4
            ch = CELL_H - 4
            radius = 6

            info_type, holiday_name = get_holiday_info(d, holiday_map)
            is_today = (d == today)
            in_this_month = (d.month == target_month)

            if not in_this_month:
                parts.append(
                    f'<text x="{cx + CELL_W / 2}" y="{cy + CELL_H / 2 + 5}" font-size="14" fill="{COLORS["cross_month"]}" text-anchor="middle">{d.day}</text>'
                )
                continue

            bg = None
            fg = COLORS["text"]

            if is_today:
                bg = COLORS["today_bg"]
                fg = COLORS["today_fg"]
            elif info_type == "holiday":
                bg = COLORS["holiday_bg"]
                fg = COLORS["holiday_fg"]
            elif info_type == "makeup":
                bg = COLORS["makeup_bg"]
                fg = COLORS["makeup_fg"]
            elif info_type == "weekend":
                fg = COLORS["weekend"]

            if bg:
                parts.append(
                    f'<rect x="{cell_x}" y="{cell_y}" width="{cw}" height="{ch}" rx="{radius}" ry="{radius}" fill="{bg}" />'
                )

            fw = "600" if is_today or info_type in ("holiday", "makeup") else "400"
            parts.append(
                f'<text x="{cx + CELL_W / 2}" y="{cy + CELL_H / 2 + 5}" font-size="15" font-weight="{fw}" fill="{fg}" text-anchor="middle">{d.day}</text>'
            )

            # 假期第一天格子内部顶部居中标节日名
            if info_type == "holiday" and holiday_name and holiday_name not in holiday_group_start:
                holiday_group_start[holiday_name] = True
                parts.append(
                    f'<text x="{cx + CELL_W / 2}" y="{cell_y + 11}" font-size="9" fill="{fg}" text-anchor="middle" font-weight="600">{holiday_name}</text>'
                )

            if info_type == "makeup":
                parts.append(
                    f'<text x="{cx + CELL_W / 2}" y="{cy + CELL_H - 6}" font-size="9" fill="{COLORS["makeup_fg"]}" text-anchor="middle" font-weight="500">班</text>'
                )

    return "\n".join(parts), len(weeks)


README_PATH = Path(__file__).resolve().parents[1] / "README.md"
CALENDAR_URL = "https://cdn.jsdelivr.net/gh/hoochanlon/hoochanlon@master/holiday/holiday-calendar.svg"


def find_visible_calendar(readme_path=README_PATH):
    """仅返回 README 中未注释的节假日日历标签。"""
    try:
        readme = readme_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"⚠️ 无法读取 README.md，跳过日历更新: {exc}")
        return None

    img_match = re.search(r'<img\b[^>]*alt=["\']节假日日历["\'][^>]*>', readme)
    if not img_match:
        print("⛔ README 中没有节假日日历块，跳过 SVG 更新")
        return None

    div_start = readme.rfind("<div", 0, img_match.start())
    div_end = readme.find("</div>", img_match.end())
    if div_start == -1 or div_end == -1:
        print("⛔ 未找到完整的节假日日历容器，跳过 SVG 更新")
        return None

    div_end += len("</div>")
    for comment in re.finditer(r"<!--[\s\S]*?-->", readme):
        if comment.start() <= div_start and div_end <= comment.end():
            print("⛔ README 中的节假日日历已注释，跳过 SVG 更新")
            return None

    return img_match


def sync_calendar_url(image, svg_content, readme_path=README_PATH):
    """jsDelivr 清缓存不会清除 GitHub 图片代理和浏览器的缓存。"""
    version = hashlib.sha256(svg_content.encode("utf-8")).hexdigest()[:12]
    url = f"{CALENDAR_URL}?v={version}"
    tag, count = re.subn(
        rf'(?<=src=["\']){re.escape(CALENDAR_URL)}(?:\?v=[\w-]+)?(?=["\'])',
        url, image.group(), count=1,
    )
    if not count:
        print("⚠️ 日历未使用指定的 jsDelivr 地址，跳过 CDN 刷新")
        return
    if tag != image.group():
        updated = image.string[:image.start()] + tag + image.string[image.end():]
        readme_path.write_text(updated, encoding="utf-8")

    if output := os.getenv("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as f:
            print(f"cdn_url={url}", file=f)


def main():
    image = find_visible_calendar()
    if image is None:
        return

    today = datetime.date.today()
    next_month = today.month % 12 + 1
    next_year = today.year + (1 if today.month == 12 else 0)

    print(f"📅 今日: {today} ({today.strftime('%A')})")
    print(f"🔄 拉取节假日数据...")

    holiday_map, source_used = build_holiday_map(today)
    print(f"📊 数据源: {source_used}, 共 {len(holiday_map)} 条")

    # 先收集假期，算行数
    upcoming = collect_upcoming_holidays(today, holiday_map)
    upcoming_lines = len(upcoming)

    # 渲染
    left_x = PADDING
    right_x = PADDING + 7 * CELL_W + GAP + PADDING * 2

    month_height = MONTH_TITLE_H + DAY_LABEL_H + 6 * CELL_H + PADDING * 2 + 24
    footer_area = 24 + upcoming_lines * 20 + 56  # 图例 + 假期行 + 数据来源底部留白
    svg_h = month_height + footer_area

    body_parts = []

    left_svg, rows_left = render_month(today.year, today.month, left_x, today, holiday_map)
    right_svg, rows_right = render_month(next_year, next_month, right_x, today, holiday_map)

    body_parts.append(left_svg)
    body_parts.append(right_svg)

    footer_y = month_height + 12
    legend_x = PADDING

    body_parts.append(f'<text x="{legend_x}" y="{footer_y}" font-size="11" fill="{COLORS["muted"]}">图例:</text>')

    legend_items = [
        ("放假", COLORS["holiday_bg"], COLORS["holiday_fg"]),
        ("调休上班", COLORS["makeup_bg"], COLORS["makeup_fg"]),
        ("今天", COLORS["today_bg"], COLORS["today_fg"]),
    ]
    lx = legend_x + 44
    for label, bg, fg in legend_items:
        body_parts.append(
            f'<rect x="{lx}" y="{footer_y - 12}" width="14" height="14" rx="3" fill="{bg}" />'
        )
        body_parts.append(
            f'<text x="{lx + 18}" y="{footer_y}" font-size="11" fill="{COLORS["text"]}">{label}</text>'
        )
        lx += 14 + len(label) * 13 + 18

    # 两个月内所有假期提示
    count_y = footer_y + 24
    for i, item in enumerate(upcoming):
        cy = count_y + i * 20
        body_parts.append(
            f'<text x="{legend_x}" y="{cy}" font-size="13" fill="{COLORS["holiday_fg"]}" font-weight="600">{format_holiday_line(item)}</text>'
        )

    # 数据来源（动态 y 坐标）
    source_y = count_y + upcoming_lines * 20 + 24
    body_parts.append(
        f'<text x="796" y="{source_y}" font-size="10" fill="{COLORS["muted"]}" text-anchor="end">数据来源: 国务院办公厅 {today.year}</text>'
    )
    body_parts.append("</svg>")

    svg_parts = [
        f'<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" viewBox="0 0 816 {svg_h}" role="img" aria-label="中国节假日日历">',
        "<style><![CDATA[",
        '  text { font-family: "PingFang SC", "Microsoft YaHei", sans-serif; }',
        "]]></style>",
        f'<rect width="100%" height="100%" fill="{COLORS["bg"]}" />',
    ] + body_parts

    svg_content = "\n".join(svg_parts)

    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "holiday-calendar.svg")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(svg_content)

    sync_calendar_url(image, svg_content)
    print(f"✅ 已生成: {out_path}")
    for item in upcoming:
        print(f"   {format_holiday_line(item)}")

    # 供 GitHub Actions 判断是否有变化
    if "--check" in sys.argv:
        sys.exit(0)


if __name__ == "__main__":
    main()
