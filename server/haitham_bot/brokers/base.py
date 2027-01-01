"""The contract every price source and broker implements. A new broker = one new file with these methods."""
from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import Account, Bars, BrokerPosition, ClosedInfo, Fill, Spec, Tick


class BrokerError(Exception):
    """A readable problem. Nothing was executed."""

    def __init__(self, en: str, ar: str | None = None, code: str = ""):
        super().__init__(en)
        self.en, self.ar, self.code = en, ar or en, code


class Rejected(BrokerError):
    """The broker definitely refused the order."""


class Unknown(BrokerError):
    """The outcome is not known (timeout / lost connection). Must be reconciled, never blindly resent."""


class Feed(ABC):
    name = "feed"

    def __init__(self):
        self.ticks: dict[str, Tick] = {}
        self.connected = False
        self.last_error = ""

    async def start(self) -> None: ...
    async def stop(self) -> None: ...

    @abstractmethod
    async def instruments(self) -> list[dict]:
        """[{symbol, name, category}]"""

    @abstractmethod
    async def spec(self, symbol: str) -> Spec: ...

    @abstractmethod
    async def bars(self, symbol: str, tf: str, limit: int) -> Bars:
        """The most recent CLOSED candles, oldest first."""

    @abstractmethod
    async def subscribe(self, symbols: list[str]) -> None: ...

    def tick(self, symbol: str) -> Tick | None:
        return self.ticks.get(symbol)

    async def unit_value(self, symbol: str, currency: str) -> float:
        """Account-currency value of a 1.0 price move for 1 lot."""
        s = await self.spec(symbol)
        return s.contract_size * await self.rate(s.quote, currency, symbol)

    async def rate(self, src: str, dst: str, like: str = "") -> float:
        usd = {"USD", "USDT", "USDC", "FDUSD"}
        if src == dst or (src in usd and dst in usd):
            return 1.0
        raise BrokerError(f"No conversion rate {src}->{dst}", f"لا يتوفر سعر تحويل من {src} إلى {dst}")


class Broker(Feed):
    """A venue that can also execute orders."""
    is_demo: bool | None = None       # None = unknown, treated as REAL money
    account_id = ""

    @abstractmethod
    async def account(self) -> Account: ...

    @abstractmethod
    async def positions(self) -> list[BrokerPosition]: ...

    @abstractmethod
    async def open(self, symbol: str, side: str, volume: float, sl: float, tp: float, client_id: str) -> Fill: ...

    @abstractmethod
    async def modify(self, pos_id: str, sl: float, tp: float) -> None: ...

    @abstractmethod
    async def close(self, pos_id: str, volume: float | None, client_id: str) -> None: ...

    @abstractmethod
    async def closed_info(self, pos_id: str) -> ClosedInfo | None: ...
