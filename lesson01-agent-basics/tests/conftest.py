import sys
from pathlib import Path

# steps/ 下是脚本不是包，测试里要 import 它们
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "steps"))

import pytest  # noqa: E402

from trip_planner import mock_api  # noqa: E402


@pytest.fixture(autouse=True)
def _calm_market():
    """有的测试会让市场涨价、售罄，测完恢复原样。"""
    yield
    mock_api.simulate_market()
