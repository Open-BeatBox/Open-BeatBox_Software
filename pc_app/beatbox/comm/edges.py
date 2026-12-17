from __future__ import annotations

from enum import Enum


class Edge(Enum):
    RISING = 'rising'
    FALLING = 'falling'
    BOTH = 'both'
