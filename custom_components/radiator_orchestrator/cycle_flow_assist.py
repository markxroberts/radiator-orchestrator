"""Read-only qualifying evidence for bounded CH short-cycle flow adaptation."""
from __future__ import annotations
from datetime import datetime, timezone
import math

LOOKBACK_SECONDS = 45 * 60
SHORT_SECONDS = 120
MIN_SHORT_CYCLES = 3
MIN_HOT_SHORT_CYCLES = 2
MIN_PEAK_C = 70


def recent_short_ch_evidence(recent, *, now_utc=None):
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    confirmed = []
    for cycle in list(recent or []):
        if not isinstance(cycle, dict) or cycle.get("classification") != "CH":
            continue  # never count DHW, mixed or uncertain burner events
        try:
            ended = datetime.fromisoformat(cycle["ended_at"])
            duration = float(cycle["duration_seconds"])
            count = int(cycle.get("firing_samples", 0))
            start = cycle.get("start") or {}
            primary = int(start.get("primary_radiators", 0))
            age = (now - ended).total_seconds() if ended.tzinfo else -1
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
        if (not 0 <= age <= LOOKBACK_SECONDS or not math.isfinite(duration)
                or duration < 15 or count < 2 or primary < 1
                or not start.get("heatflow_demand")):
            continue
        confirmed.append(cycle)
    short = [c for c in confirmed if float(c["duration_seconds"]) < SHORT_SECONDS]
    hot = [c for c in short
           if isinstance(c.get("peak_flow_c"), (int, float))
           and math.isfinite(c["peak_flow_c"])
           and c["peak_flow_c"] >= MIN_PEAK_C]
    return {
        "recent_confirmed_ch": len(confirmed),
        "recent_short_ch": len(short),
        "recent_hot_short_ch": len(hot),
        "eligible": (len(confirmed) >= MIN_SHORT_CYCLES
                     and len(short) >= MIN_SHORT_CYCLES
                     and len(hot) >= MIN_HOT_SHORT_CYCLES
                     and len(short) / len(confirmed) >= 0.60),
        "lookback_minutes": LOOKBACK_SECONDS // 60,
        "short_duration_limit_seconds": SHORT_SECONDS,
        "min_peak_flow_c": MIN_PEAK_C,
    }
