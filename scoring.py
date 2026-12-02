"""Scoring for the Smart Blade Sleeve. Training score only, not a clinical measure.
Every number lives in the config so it can be changed and versioned."""

# STARTING VALUES. Force limits are placeholders: agree them with a neonatologist/trainer.
DEFAULT_CONFIG = {
    "thresholds": {
        "amber_N": 2.0,          # PLACEHOLDER: force above this is "caution"
        "red_N": 4.0,            # PLACEHOLDER: force at/above this scores 0 for peak
        "force_peak_weight": 0.5,  # force score = this*peak score + (1-this)*safe-time share
        "time_full_s": 25,       # full marks up to here
        "time_partial_s": 30,    # neonatal resuscitation guidance limit
        "time_partial_score": 50,  # score at time_partial_s
        "time_zero_s": 60,       # zero from here
        "fail_cap": 60,          # max total for a failed attempt
    },
    "weights": {"force": 0.4, "angle": 0.3, "time": 0.3},
}


def _clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def _lin(x, x0, x1, y0, y1):
    if x1 == x0:
        return y1
    return y0 + (y1 - y0) * (x - x0) / (x1 - x0)


def force_score(a, t):
    peak = max(a["peak_tip_N"], a["peak_gum_N"])
    if peak <= t["amber_N"]:
        peak_s = 100.0
    else:
        peak_s = _clamp(_lin(peak, t["amber_N"], t["red_N"], 100, 0))
    dur = a["duration_ms"]
    # time_over_amber_ms counts all time at or above amber (red time included)
    share = 100.0 if dur <= 0 else _clamp(100.0 * (1 - a["time_over_amber_ms"] / dur))
    w = t["force_peak_weight"]
    return w * peak_s + (1 - w) * share


def angle_score(a, t):
    dur = a["duration_ms"]
    if dur <= 0:
        return 100.0
    return _clamp(100.0 * (1 - a["lever_ms"] / dur))  # provisional until expert data


def time_score(a, t):
    s = a["duration_ms"] / 1000.0
    if s <= t["time_full_s"]:
        return 100.0
    if s <= t["time_partial_s"]:
        return _lin(s, t["time_full_s"], t["time_partial_s"], 100, t["time_partial_score"])
    if s <= t["time_zero_s"]:
        return _lin(s, t["time_partial_s"], t["time_zero_s"], t["time_partial_score"], 0)
    return 0.0


def score_attempt(a, cfg):
    """a needs: peak_tip_N, peak_gum_N, time_over_amber_ms, lever_ms, duration_ms, outcome."""
    t, w = cfg["thresholds"], cfg["weights"]
    f, ang, tm = force_score(a, t), angle_score(a, t), time_score(a, t)
    total = (w["force"] * f + w["angle"] * ang + w["time"] * tm) / (w["force"] + w["angle"] + w["time"])
    if a.get("outcome") == "fail":
        total = min(total, t["fail_cap"])
    r = lambda v: round(v, 1)
    return {"force_score": r(f), "angle_score": r(ang), "time_score": r(tm), "total_score": r(total)}
def evaluate_frame(data: dict) -> dict:
    """Evaluates live ESP32 laryngoscope telemetry (angle, stability, and FSR forces)."""
    angle = float(data.get("handle_angle_deg", data.get("pitch", 0.0)))
    tip_force = float(data.get("tip_force_N", 0.0))
    gum_force = float(data.get("gum_force_N", 0.0))
    tip_level = data.get("tip_level", "GREEN")
    gum_level = data.get("gum_level", "GREEN")
    imu_state = data.get("imu_state", "IDLE")
    attempt_active = bool(data.get("attempt_active", False))

    # Deduct points for excessive force, levering, or unsteady movement
    score = 100.0
    score -= tip_force * 4.0
    score -= gum_force * 12.0
    if imu_state == "LEVER_CANDIDATE":
        score -= 25.0
    elif imu_state == "UNSTEADY":
        score -= 10.0
    score = max(0.0, round(score, 1))

    # Prioritize clinical safety feedback
    if tip_level == "RED" or gum_level == "RED":
        feedback = "RED ALERT: Excessive Force!"
    elif imu_state == "LEVER_CANDIDATE":
        feedback = "WARNING: Levering Detected (Lift, Don't Rock)"
    elif tip_level == "AMBER" or gum_level == "AMBER":
        feedback = "AMBER: Moderate Force — Ease Pressure"
    elif imu_state == "UNSTEADY":
        feedback = "Unsteady Grip — Stabilize Blade"
    elif not attempt_active:
        feedback = f"Ready ({imu_state}) — Press START on Device"
    else:
        feedback = f"Good Technique ({angle:+.1f}°)"

    return {"score": score, "feedback": feedback}