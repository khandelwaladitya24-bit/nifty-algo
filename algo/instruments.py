"""NIFTY option contracts, strikes and the weekly expiry calendar."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True, order=True)
class OptionContract:
    expiry: date
    strike: int
    right: str                  # 'CE' or 'PE'
    underlying: str = "NIFTY"

    @property
    def symbol(self) -> str:
        """Readable id. Each broker adapter maps this to the broker's own trading symbol."""
        return f"{self.underlying}{self.expiry:%d%b%y}".upper() + f"{self.strike}{self.right}"

    def __str__(self) -> str:
        return self.symbol


def is_trading_day(d: date, holidays=()) -> bool:
    return d.weekday() < 5 and d not in holidays


def weekly_expiry(d: date, weekday: int = 1, holidays=()) -> date:
    """Expiry of the weekly contract that is live on date d.

    Expiry is `weekday` (Tuesday). If that day is a holiday, expiry moves to the
    previous trading day. If that shifted day is already behind d, roll a week.
    """
    for k in range(3):
        target = d + timedelta(days=(weekday - d.weekday()) % 7 + 7 * k)
        e = target
        while not is_trading_day(e, holidays):
            e -= timedelta(days=1)
        if e >= d:
            return e
    raise ValueError("could not resolve expiry")


def next_weekly_expiry(e: date, weekday_on=lambda d: 1, holidays=()) -> date:
    """The weekly expiry after `e`, by the weekday rule of the day after `e` (28 Aug 2025 -> 2 Sep 2025, a Tuesday)."""
    nxt = e + timedelta(days=1)
    return weekly_expiry(nxt, weekday_on(nxt), holidays)


def trade_expiry(d: date, long_premium_only: bool, avoid_expiry_day: bool,
                 weekday: int = 1, holidays=(), weekday_on=None) -> date:
    """`weekday_on`: date -> expiry weekday, when the rule changes over time (default: `weekday` throughout)."""
    e = weekly_expiry(d, weekday, holidays)
    if long_premium_only and avoid_expiry_day and e == d:
        e = next_weekly_expiry(d, weekday_on or (lambda _: weekday), holidays)
    return e


def atm_strike(spot: float, step: int = 50) -> int:
    return int(round(spot / step) * step)


def strike_for(atm: int, right: str, offset_steps: int, step: int = 50) -> int:
    """offset_steps > 0 = out of the money, < 0 = in the money, 0 = ATM."""
    return atm + offset_steps * step if right == "CE" else atm - offset_steps * step


def trading_days_to_expiry(d: date, expiry: date, holidays=()) -> int:
    n, x = 0, d
    while x < expiry:
        x += timedelta(days=1)
        if is_trading_day(x, holidays):
            n += 1
    return n
