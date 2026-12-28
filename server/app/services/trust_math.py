from __future__ import annotations


def compute_reputation(s_score: float, f_score: float, penalty_points: float = 0.0) -> float:
    """
    Computes bounded reputation score R in [0, 100]:
    R = 100 * (S + 2) / (S + F + 4) - penalty_points
    """
    s = float(s_score or 0)
    f = float(f_score or 0)
    penalty = float(penalty_points or 0)
    raw = (100.0 * (s + 2.0)) / (s + f + 4.0) - penalty
    return max(0.0, min(100.0, round(raw, 2)))
