"""炉线名称归一。

Operators speak in 炉线乙 while the plant tables store 二号线 (and the hang tag
may say either).  Every plate lookup must compare normalised lane names, or a
hanging plate becomes invisible to the opening path.
"""
from __future__ import annotations

_LANE_ALIASES = {
    "一号线": "一号线",
    "炉线甲": "一号线",
    "甲线": "一号线",
    "二号线": "二号线",
    "炉线乙": "二号线",
    "乙线": "二号线",
    "三号线": "三号线",
    "炉线丙": "三号线",
    "丙线": "三号线",
}


def normalize_lane(lane: str | None) -> str:
    text = (lane or "").strip()
    return _LANE_ALIASES.get(text, text)
