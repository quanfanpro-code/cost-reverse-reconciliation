"""金额解析边界测试。"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from cost_reconciliation.amounts import parse_amount, quantize_money
from cost_reconciliation.errors import DataQualityError
from cost_reconciliation.models import SourceRef

SRC = SourceRef(Path("ledger.tsv"), None, 2)


@pytest.mark.parametrize(("raw", "expected"), [
    ("1,234.56", Decimal("1234.56")),
    ("(1,234.56)", Decimal("-1234.56")),
    ("-458309.96", Decimal("-458309.96")),
    ("", Decimal("0")),
    (None, Decimal("0")),
    ("-", Decimal("0")),
    ("—", Decimal("0")),
    ("1\u3000000.00", Decimal("1000.00")),  # 全角空格
    ("¥1,234.56", Decimal("1234.56")),
    ("(458309.96)", Decimal("-458309.96")),
    ("+100.00", Decimal("100.00")),
    ("  1,234.56  ", Decimal("1234.56")),
    (1234, Decimal("1234")),
    (Decimal("99.99"), Decimal("99.99")),
])
def test_parse_amount(raw, expected):
    assert parse_amount(raw, source=SRC, field="debit") == expected


def test_invalid_amount_is_not_silently_zero():
    with pytest.raises(DataQualityError, match=r"ledger\.tsv.*row 2.*debit"):
        parse_amount("abc", source=SRC, field="debit")


def test_nan_float_raises():
    with pytest.raises(DataQualityError):
        parse_amount(float("nan"), source=SRC, field="debit")


def test_quantize_money():
    assert quantize_money(Decimal("1234.567")) == Decimal("1234.57")
    assert quantize_money(Decimal("1234.5")) == Decimal("1234.50")
