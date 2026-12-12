"""German number formatting shared by the render layer and the CLI (D-16)."""

from __future__ import annotations


def german_decimal(value: float, digits: int) -> str:
    """A fixed-decimal figure with a decimal comma and no unit (D-16)."""

    return f"{value:.{digits}f}".replace(".", ",")
