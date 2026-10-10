from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class ProductScrapeResult:
    price: float
    quantity: int
    online: int
    title: str

    @classmethod
    def from_tuple(cls, values: Iterable[Any]) -> "ProductScrapeResult":
        price, quantity, online, title = values
        return cls(price=price, quantity=quantity, online=online, title=title)

    def as_dict(self) -> dict:
        return {
            "price": self.price,
            "quantity": self.quantity,
            "title": self.title,
            "online": self.online,
        }
