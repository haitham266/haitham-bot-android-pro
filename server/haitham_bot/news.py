"""High-impact economic events (weekly calendar published by Forex Factory / Fair Economy).

If the calendar cannot be loaded the app says so; the bot never pretends the filter is working.
"""
from __future__ import annotations

import datetime as dt
import logging
import time

import httpx

from .db import DB

log = logging.getLogger("news")
URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


class News:
    def __init__(self, db: DB, client: httpx.AsyncClient | None = None):
        self.db = db
        self.http = client or httpx.AsyncClient(timeout=15, follow_redirects=True)
        c = db.get("news") or {"ts": 0, "events": []}
        self.events, self.loaded = c["events"], c["ts"]
        self._next = 0.0
        self.error = ""

    async def refresh(self):
        now = time.time()
        if now < self._next or now - self.loaded < 4 * 3600:
            return
        self._next = now + 900
        try:
            r = await self.http.get(URL, headers={"User-Agent": "haitham-bot/1.0"})
            r.raise_for_status()
            ev = [dict(ts=dt.datetime.fromisoformat(e["date"]).timestamp(), cur=e["country"], title=e["title"])
                  for e in r.json() if e.get("impact") == "High"]
            self.events, self.loaded, self.error = ev, now, ""
            self.db.set("news", {"ts": now, "events": ev})
        except Exception as e:  # noqa: BLE001
            self.error = type(e).__name__
            log.warning("calendar: %s", e)

    @property
    def ok(self) -> bool:
        return time.time() - self.loaded < 24 * 3600

    @staticmethod
    def currencies(symbol: str) -> set[str]:
        u = symbol.upper()
        out = {c for c in ("USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "CNY") if c in u}
        for k, c in (("GER", "EUR"), ("DE30", "EUR"), ("DE40", "EUR"), ("UK100", "GBP"), ("JP225", "JPY")):
            if k in u:
                out.add(c)
        return out or {"USD"}                       # US indices, crypto and metals react to USD news

    def blocking(self, symbol: str, before_min: int, after_min: int) -> dict | None:
        now, cur = time.time(), self.currencies(symbol)
        return next((e for e in self.events if e["cur"] in cur and -after_min * 60 <= e["ts"] - now <= before_min * 60), None)

    def upcoming(self, n=5) -> list[dict]:
        now = time.time()
        return sorted((e for e in self.events if e["ts"] > now), key=lambda e: e["ts"])[:n]
