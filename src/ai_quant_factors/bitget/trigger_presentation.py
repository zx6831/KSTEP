"""Read-only trigger annotations; never used to decide or execute orders."""
from datetime import datetime

STEP = 900


def entry_cooldown(runtime, boundary):
    """Estimate from the saved decision, including V13/V14's strict > gate."""
    if not runtime or any(key not in runtime for key in ("index", "cool_until", "core_qty")):
        return None
    if runtime["core_qty"] or boundary is None:
        return None
    remaining = max(0, int(runtime["cool_until"]) - int(runtime["index"]) + 1)
    if not remaining:
        return None
    return {"remaining_bars": remaining, "remaining_seconds": remaining * STEP,
            "eligible_at": int(boundary) + remaining * STEP}


def cooldown_duration(cooldown):
    minutes = int(cooldown["remaining_seconds"]) // 60
    days, minutes = divmod(minutes, 1440)
    hours, minutes = divmod(minutes, 60)
    return "".join(f"{value}{unit}" for value, unit in
                   ((days, "天"), (hours, "小时"), (minutes, "分钟")) if value) or "不足1分钟"


def with_entry_cooldown(points, runtime, latest):
    """Annotate only the matching current decision; keep cached points intact."""
    cooldown = entry_cooldown(runtime, latest)
    if not cooldown:
        return points
    if runtime.get("last_when") and int(datetime.fromisoformat(runtime["last_when"]).timestamp()) != latest:
        return points
    return [dict(point, cooldown=cooldown,
                 condition=f"主仓冷却 · 预计剩余 {cooldown_duration(cooldown)}")
            if point["time"] == latest and point["score"] == 0 else point for point in points]
