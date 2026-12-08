"""Pure-Python integer-kobo Money value object (INV-1, INV-13, AD-1)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Money:
    """Immutable monetary amount in integer minor units (kobo) with explicit currency."""

    amount_kobo: int
    currency: str = "NGN"

    def __post_init__(self) -> None:
        if isinstance(self.amount_kobo, bool) or not isinstance(self.amount_kobo, int):
            raise TypeError(
                "amount_kobo must be an int (not bool or float), "
                f"got {type(self.amount_kobo).__name__}"
            )
        if self.amount_kobo < 0:
            raise ValueError(f"amount_kobo must be non-negative, got {self.amount_kobo}")
        if not isinstance(self.currency, str):
            raise TypeError(f"currency must be a str, got {type(self.currency).__name__}")
        normalized = self.currency.strip().upper()
        if len(normalized) != 3 or not normalized.isalpha():
            raise ValueError(f"currency must be a 3-letter ISO code, got {self.currency!r}")
        object.__setattr__(self, "currency", normalized)

    @classmethod
    def zero(cls, currency: str = "NGN") -> Money:
        """Return a zero-amount Money instance in the given currency."""
        return cls(0, currency)

    def is_zero(self) -> bool:
        """Return True if amount_kobo is zero."""
        return self.amount_kobo == 0

    def _assert_same_currency(self, other: Money) -> None:
        if self.currency != other.currency:
            raise ValueError(
                f"Currency mismatch: cannot operate on {self.currency} and {other.currency}"
            )

    def __add__(self, other: object) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        self._assert_same_currency(other)
        return Money(self.amount_kobo + other.amount_kobo, self.currency)

    def __sub__(self, other: object) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        self._assert_same_currency(other)
        return Money(self.amount_kobo - other.amount_kobo, self.currency)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._assert_same_currency(other)
        return self.amount_kobo < other.amount_kobo

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._assert_same_currency(other)
        return self.amount_kobo <= other.amount_kobo

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._assert_same_currency(other)
        return self.amount_kobo > other.amount_kobo

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._assert_same_currency(other)
        return self.amount_kobo >= other.amount_kobo

    def format_ngn(self) -> str:
        """Format an NGN Money amount as Naira with 2 decimal places (e.g. '₦5,000.00')."""
        if self.currency != "NGN":
            raise ValueError(f"format_ngn requires NGN currency, got {self.currency}")
        naira, kobo = divmod(self.amount_kobo, 100)
        return f"₦{naira:,}.{kobo:02d}"

    def to_dict(self) -> dict[str, int | str]:
        """Serialize to a JSON-friendly dictionary."""
        return {
            "amount_kobo": self.amount_kobo,
            "currency": self.currency,
        }
