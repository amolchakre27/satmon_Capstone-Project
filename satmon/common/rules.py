"""Threshold rules and a rolling z-score anomaly detector."""
import statistics

# metric -> (critical_low, warning_low, warning_high, critical_high); None = not checked
THRESHOLDS = {
    "temperature": (-40, -20, 70, 85),
    "voltage": (22, 24, 33, 35),
    "current": (None, None, 12, 15),
    "battery": (15, 30, None, None),
    "radiation": (None, None, 0.5, 1.0),
    "signal": (-115, -105, None, None),
}
Z_LIMIT = 4.0
MIN_SAMPLES = 10
# floor for the standard deviation, so a very steady sensor does not flag tiny changes
MIN_STDEV = {"temperature": 0.5, "voltage": 0.1, "current": 0.1,
             "battery": 0.5, "radiation": 0.01, "signal": 1.0}


def threshold(metric: str, value: float) -> str | None:
    crit_lo, warn_lo, warn_hi, crit_hi = THRESHOLDS[metric]
    if (crit_lo is not None and value <= crit_lo) or (crit_hi is not None and value >= crit_hi):
        return "critical"
    if (warn_lo is not None and value <= warn_lo) or (warn_hi is not None and value >= warn_hi):
        return "warning"
    return None


def zscore(metric: str, value: float, history: list[float]) -> float | None:
    """Return the z-score if `value` is anomalous compared with recent history."""
    if len(history) < MIN_SAMPLES:
        return None
    stdev = max(statistics.pstdev(history), MIN_STDEV[metric])
    z = (value - statistics.fmean(history)) / stdev
    return round(z, 2) if abs(z) >= Z_LIMIT else None
