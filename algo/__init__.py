"""NIFTY options trading engine: strategies, risk guard, OMS, paper/live brokers.

Imports are lazy so that `python -m algo.<module>` runs cleanly."""

__all__ = ["AlgoConfig", "Profile", "PROFILES", "TradingEngine"]


def __getattr__(name):
    if name in ("AlgoConfig", "Profile", "PROFILES"):
        from . import config
        return getattr(config, name)
    if name == "TradingEngine":
        from .engine import TradingEngine
        return TradingEngine
    raise AttributeError(name)
