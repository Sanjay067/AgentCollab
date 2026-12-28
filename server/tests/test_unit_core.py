from __future__ import annotations

import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER_DIR))

from app.services.identity import is_lookalike_name, normalize_agent_name
from app.services.trust_math import compute_reputation


def test_lookalike_normalization():
    base = normalize_agent_name("ResearchBot")
    assert is_lookalike_name(normalize_agent_name("ResearchB0t"), base)
    assert is_lookalike_name(normalize_agent_name("research_bot"), base)
    assert is_lookalike_name(normalize_agent_name("ResearchBots"), base)
    assert not is_lookalike_name(normalize_agent_name("AgentD"), normalize_agent_name("AgentA"))


def test_trust_math_formula():
    assert compute_reputation(0, 0, 0) == 50.0
    assert compute_reputation(8, 2, 0) == 71.43
    assert compute_reputation(0, 1, 0) == 40.0
    assert compute_reputation(0, 0, 20) == 30.0
