"""What happened while NIFTY was closed: world markets and headlines, each with the time it became known.

`change since the last NIFTY session` is the one definition used everywhere. In a replay it is built
from daily bars, and only from bars that had ended (or, for Asia, opened) by 09:00 IST. Live, it is the
latest price against the price at NIFTY's last close.
"""
from __future__ import annotations

import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

UA = {"User-Agent": "Mozilla/5.0"}
IST = "Asia/Kolkata"
# name: (Yahoo symbol, what it is). Asia trades on the same morning before NIFTY opens; the rest ends the night before.
WEST = {"us500": ("ES%3DF", "US S&P 500 future"), "nasdaq": ("NQ%3DF", "US Nasdaq future"), "us_vix": ("%5EVIX", "US fear index"),
        "us10y": ("%5ETNX", "US 10-year yield"), "dollar": ("DX-Y.NYB", "Dollar index"), "usdinr": ("INR%3DX", "Rupees per dollar"),
        "crude": ("BZ%3DF", "Brent crude"), "gold": ("GC%3DF", "Gold"), "india_etf": ("INDA", "India fund in New York"),
        "hdfc_adr": ("HDB", "HDFC Bank in New York"), "icici_adr": ("IBN", "ICICI Bank in New York"),
        "infy_adr": ("INFY", "Infosys in New York")}
ASIA = {"nikkei": ("%5EN225", "Japan Nikkei"), "hangseng": ("%5EHSI", "Hong Kong Hang Seng")}
FACTORS = {**WEST, **ASIA}
FEEDS = {"Economic Times": "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
         "Mint": "https://www.livemint.com/rss/markets", "RBI": "https://www.rbi.org.in/pressreleases_rss.xml",
         "CNBC": "https://www.cnbc.com/id/100003114/device/rss/rss.html",
         "Google News": "https://news.google.com/rss/search?q=Nifty+OR+RBI+OR+Sensex+when:1d&hl=en-IN&gl=IN&ceid=IN:en"}


def _get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=20) as r:
        return r.read()


def _chart(symbol: str, interval: str, rng: str) -> pd.DataFrame:
    d = json.loads(_get(f"https://query2.finance.yahoo.com/v8/finance/chart/{symbol}?interval={interval}&range={rng}"))["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    ts = pd.to_datetime(d["timestamp"], unit="s", utc=True)
    return pd.DataFrame({"open": q["open"], "close": q["close"]}, index=ts).dropna()


# ------------------------------------------------------------------ history, for replays
def fetch_history(path: str = "data/external/world.csv") -> pd.DataFrame:
    def one(item):
        name, (sym, _) = item
        d = _chart(sym, "1d", "6y")
        d.index = d.index.date          # every session here starts and is dated on its own UTC day
        d = d[~d.index.duplicated(keep="last")]
        return d.rename(columns=lambda c: f"{name}_{c}")
    with ThreadPoolExecutor(6) as p:
        t = pd.concat(p.map(one, FACTORS.items()), axis=1).sort_index()
    t.index.name = "day"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    t.to_csv(path)
    return t


def load_history(path: str = "data/external/world.csv") -> pd.DataFrame:
    t = pd.read_csv(path)
    t.index = [date.fromisoformat(x) for x in t.pop("day")]
    return t


def night_changes(t: pd.DataFrame, days: list) -> pd.DataFrame:
    """Per NIFTY day D with previous session P: % change of each factor from P's afternoon to D's 09:00.
    West: last close dated before D against last close dated before P (P's own evening comes after NIFTY shuts).
    Asia: D's open against the last close up to P."""
    out = {}
    for prev, day in zip(days[:-1], days[1:]):
        row = {}
        for n in FACTORS:
            c = t[f"{n}_close"].dropna()
            if n in ASIA:
                o = t[f"{n}_open"].dropna()
                now = o[o.index == day] if (o.index == day).any() else c[c.index < day]
                then = c[c.index <= prev]
            else:
                now, then = c[c.index < day], c[c.index < prev]
            row[n] = (now.iloc[-1] / then.iloc[-1] - 1) * 100 if len(now) and len(then) else np.nan
        out[day] = row
    return pd.DataFrame.from_dict(out, orient="index")


class NightModel:
    """How far NIFTY should open from its last close, in %, given the night. Ridge without a constant:
    a quiet night means no expected gap."""

    def fit(self, X: pd.DataFrame, gap: pd.Series) -> "NightModel":
        ok = gap.notna()
        X, y = X[ok], gap[ok].clip(-3, 3)
        self.sd = X.std().replace(0, 1).fillna(1)
        Z = (X / self.sd).clip(-4, 4).fillna(0.0).to_numpy()
        self.w = np.linalg.solve(Z.T @ Z + 0.05 * len(Z) * np.eye(Z.shape[1]), Z.T @ y.to_numpy())
        return self

    def parts(self, x: pd.Series) -> pd.Series:
        return ((x / self.sd).clip(-4, 4).fillna(0.0) * self.w).sort_values(key=abs, ascending=False)

    def predict(self, X: pd.DataFrame) -> pd.Series:
        return ((X / self.sd).clip(-4, 4).fillna(0.0) * self.w).sum(axis=1)


def night_forecast(X: pd.DataFrame, gap: pd.Series, min_days: int = 100) -> pd.Series:
    """Expected gap for each day from a model fitted on days before that month."""
    out = pd.Series(np.nan, index=X.index)
    month = pd.Index([(d.year, d.month) for d in X.index])
    for m in sorted(set(month)):
        tr = X.index < date(*m, 1)
        if tr.sum() >= min_days:
            out[month == m] = NightModel().fit(X[tr], gap[tr]).predict(X[month == m])
    return out


# ------------------------------------------------------------------ live
def snapshot(now: datetime, prev: date) -> dict:
    """Latest price, its time, the last hour's move and the price at the previous session. A dead feed is left out."""
    return snapshot_at(charts(), now, prev)


def live_changes(t: pd.DataFrame, snap: dict, prev: date) -> pd.Series:
    """The same measure as night_changes, with the latest price in place of the night's last close."""
    out = {}
    for n in FACTORS:
        c = t[f"{n}_close"].dropna()
        then = c[c.index <= prev] if n in ASIA else c[c.index < prev]
        x = snap.get(n)
        # both ends from one series: Yahoo's daily and 5-minute prices can belong to different futures contracts
        base = x.get("base") if x else None
        base = base or (then.iloc[-1] if len(then) else None)
        out[n] = (x["price"] / base - 1) * 100 if x and x["time"].date() >= prev and base else np.nan
    return pd.Series(out)


# A sudden move in the last hour that endangers one side. Set by judgement: there is no free history to test them on.
SHOCKS = [("us500", -1.0, 1), ("us500", 1.0, -1), ("nasdaq", -1.5, 1), ("nasdaq", 1.5, -1), ("crude", 4.0, 1),
          ("usdinr", 0.7, 1), ("hangseng", -2.0, 1), ("nikkei", -2.0, 1)]


def shocks(snap: dict, now: datetime) -> list[tuple[int, str]]:
    """(endangered direction, reason) for moves whose last price is at most 30 minutes old."""
    out = []
    for name, limit, side in SHOCKS:
        x = snap.get(name)
        if x and now - x["time"] <= timedelta(minutes=30) and (x["hour_pct"] <= limit if limit < 0 else x["hour_pct"] >= limit):
            out.append((side, f"shock: {FACTORS[name][1]} moved {x['hour_pct']:+.1f}% within an hour"))
    return out


def charts(days: int = 5) -> dict:
    """5-minute prices of the last days for every factor, to replay the world on a virtual clock."""
    def one(item):
        try:
            d = _chart(item[1][0], "5m", f"{days}d")
            d.index = d.index.tz_convert(IST).tz_localize(None)
            return item[0], d
        except Exception:
            return item[0], None
    with ThreadPoolExecutor(6) as p:
        return {n: d for n, d in p.map(one, FACTORS.items()) if d is not None}


def snapshot_at(ch: dict, now: datetime, prev: date | None = None) -> dict:
    """What snapshot() would have shown at `now`: only 5-minute bars that had ended by then."""
    out = {}
    for n, d in ch.items():
        d = d[d.index + pd.Timedelta(minutes=5) <= now]
        if len(d):
            ago = d.close[d.index <= d.index[-1] - pd.Timedelta(minutes=60)]
            out[n] = dict(price=float(d.close.iloc[-1]), time=(d.index[-1] + pd.Timedelta(minutes=5)).to_pydatetime(),
                          hour_pct=float((d.close.iloc[-1] / ago.iloc[-1] - 1) * 100) if len(ago) else 0.0)
            if prev is not None:       # the West's night before `prev` had ended by 04:00 IST; Asia: NIFTY's close on `prev`
                cut = pd.Timestamp(prev) + (pd.Timedelta(hours=15, minutes=30) if n in ASIA else pd.Timedelta(hours=4))
                then = d.close[d.index < cut]
                out[n]["base"] = float(then.iloc[-1]) if len(then) else None
    return out
