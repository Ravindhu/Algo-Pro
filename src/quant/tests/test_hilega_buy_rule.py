"""Hilega-Milega buy rule: RSI(9) above its EMA(3) and RSI at/below 30 on the newest bar."""
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "src"))

from quant.engines.alpha.indicators.hilega_milega import buy_ready  # noqa: E402


def test_recovery_from_oversold_passes():
    # 20 falling closes, then one up close: RSI(9) jumps off a floor and sits at/below 30.
    closes = [100.0 - i for i in range(20)] + [82.0]
    assert buy_ready(closes) is True


def test_steady_uptrend_fails_the_oversold_leg():
    closes = [100.0 + i for i in range(30)]
    assert buy_ready(closes) is False


def test_too_little_history_fails_closed():
    assert buy_ready([100.0, 99.0, 101.0]) is False


def test_bad_value_fails_closed():
    assert buy_ready([100.0] * 12 + [None] * 2) is False
