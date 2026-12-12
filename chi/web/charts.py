"""Server-rendered SVG charts. Every point plotted is a value from a cited source series."""
import math
from html import escape


def _nice_ticks(lo, hi, n=4):
    if lo == hi:
        lo, hi = (0, hi or 1) if hi >= 0 else (hi, 0)
    span = hi - lo
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v < hi + step * 0.999:
        ticks.append(round(v, 10))
        v += step
    return ticks


def fmt(v):
    if v is None:
        return "n/a"
    a = abs(v)
    if a >= 1e9:
        return "%.1fB" % (v / 1e9)
    if a >= 1e6:
        return "%.1fM" % (v / 1e6)
    if a >= 10000:
        return "{:,.0f}".format(v)
    if a >= 100:
        return "%.0f" % v
    return ("%.2f" % v).rstrip("0").rstrip(".")


def line_chart(points, label="", width=720, height=260):
    """points: [(year, value)] for one series. Returns an SVG string, or '' if there is nothing to plot."""
    pts = [(y, v) for y, v in points if v is not None]
    if not pts:
        return ""
    left, right, top, bottom = 56, 64, 16, 30
    w, h = width - left - right, height - top - bottom
    years = [y for y, _ in pts]
    vals = [v for _, v in pts]
    lo = 0 if min(vals) >= 0 and min(vals) < 0.6 * max(vals) else min(vals)
    ticks = _nice_ticks(lo, max(vals))
    y0, y1 = ticks[0], ticks[-1]
    x0, x1 = min(years), max(years)

    def X(year):
        return left + (w * (year - x0) / (x1 - x0) if x1 > x0 else w / 2)

    def Y(v):
        return top + h - h * (v - y0) / (y1 - y0)

    out = ['<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="%s">' % (width, height, escape(label, quote=True))]
    for t in ticks:
        out.append('<line class="grid" x1="%d" x2="%d" y1="%.1f" y2="%.1f"/>' % (left, left + w, Y(t), Y(t)))
        out.append('<text class="tick" x="%d" y="%.1f" text-anchor="end">%s</text>' % (left - 8, Y(t) + 4, fmt(t)))
    span = max(1, x1 - x0)
    step = next(s for s in (1, 2, 5, 10, 20) if span / s <= 8)
    first = x0 if len(set(years)) <= 8 else math.ceil(x0 / step) * step
    labelled = sorted(set(years)) if len(set(years)) <= 8 else list(range(first, x1 + 1, step))
    for yr in labelled:
        out.append('<text class="tick" x="%.1f" y="%d" text-anchor="middle">%d</text>' % (X(yr), top + h + 20, yr))
    if len(pts) > 1:
        out.append('<polyline class="series" points="%s"/>' % " ".join("%.1f,%.1f" % (X(y), Y(v)) for y, v in pts))
    sparse = len(pts) <= 12
    for yr, v in pts:
        if sparse:
            out.append('<circle class="marker" cx="%.1f" cy="%.1f" r="4"/>' % (X(yr), Y(v)))
        out.append('<circle class="hit" cx="%.1f" cy="%.1f" r="11"><title>%d: %s</title></circle>' % (X(yr), Y(v), yr, fmt(v)))
    ly, lv = pts[-1]
    if not sparse:
        out.append('<circle class="marker" cx="%.1f" cy="%.1f" r="4"/>' % (X(ly), Y(lv)))
    out.append('<text class="endlabel" x="%.1f" y="%.1f">%s</text>' % (X(ly) + 9, Y(lv) + 4, fmt(lv)))
    out.append("</svg>")
    return "".join(out)


def attach_charts(blocks):
    """Add an SVG to each national-context item, drawn from the corpus series it names."""
    from markupsafe import Markup

    from ..reference import index as ref_index
    for b in blocks:
        if b.get("type") != "national_context":
            continue
        for item in b["items"]:
            try:
                doc = ref_index.get(item["key"])
            except Exception:
                doc = None
            pts = None
            if doc:
                pts, _ = ref_index.plain_series(dict(doc["meta"], source=doc["source"], geo_level=doc["geo_level"]))
            item["svg"] = Markup(line_chart(pts, item["title"], height=200)) if pts else ""
    return blocks
