"""Dry-run report: per-source funnel counters, printed every run."""
from __future__ import annotations

STAGES = ["fetched", "new", "duplicate", "function", "seniority", "geo", "pay",
          "quality", "freshness", "negative", "domain", "unparsed", "queued"]

WIDTHS = {"source": 14}


def format_table(counters: dict[str, dict[str, int]]) -> str:
    sources = list(counters.keys())
    cols = STAGES
    header = f"{'SOURCE':<15}" + "".join(f"{c.upper():>11}" for c in cols)
    lines = [header, "-" * len(header)]
    total = {c: 0 for c in cols}
    for s in sources:
        row = counters[s]
        lines.append(f"{s:<15}" + "".join(f"{row.get(c, 0):>11}" for c in cols))
        for c in cols:
            total[c] += int(row.get(c, 0))
    lines.append("-" * len(header))
    lines.append(f"{'TOTAL':<15}" + "".join(f"{total[c]:>11}" for c in cols))
    return "\n".join(lines)


def format_rejects(counters: dict[str, dict[str, int]]) -> str:
    agg: dict[str, int] = {}
    for row in counters.values():
        for stage in ("function", "seniority", "geo", "pay", "quality",
                      "freshness", "negative", "domain", "unparsed"):
            agg[stage] = agg.get(stage, 0) + int(row.get(stage, 0))
    agg = {k: v for k, v in sorted(agg.items(), key=lambda kv: -kv[1]) if v}
    total = sum(agg.values()) or 1
    return "REJECTS: " + " · ".join(
        f"{k} {v} ({100 * v / total:.0f}%)" for k, v in agg.items()) if agg else "REJECTS: none"


def print_report(counters: dict[str, dict[str, int]], tiers: dict[str, int],
                 delivered: int = 0, csv_path: str = "") -> str:
    parts = [format_table(counters), format_rejects(counters),
             f"TIERS: A={tiers.get('A', 0)}  B={tiers.get('B', 0)}  C={tiers.get('C', 0)}"]
    if delivered:
        parts.append(f"DELIVERED: {delivered} cards")
    if csv_path:
        parts.append(f"CSV: {csv_path}")
    text = "\n".join(parts)
    print(text)
    return text
