"""严格金额解析。

规则：
- 空值、None、纯空白、单横线 "-" 视为 0；
- 千分位逗号必须正确剥离；
- 括号负数 "(1,234.56)" 解析为 -1234.56；
- 红字负数（前置负号）正确处理；
- 全角空格 \\u3000 与半角空格统一剥离；
- 非法金额（如 "abc"）抛 DataQualityError，绝不静默归零；
- 所有金额在计算层使用 Decimal，禁用二进制 float。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Final

from .errors import DataQualityError
from .models import SourceRef

# 金额量化精度：分（两位小数）
MONEY_QUANT: Final[Decimal] = Decimal("0.01")

# 视为零值的"空"输入
_EMPTY_AMOUNT_TOKENS: Final[frozenset[str]] = frozenset({"", "-", "—", "－", "null", "None", "N/A", "n/a"})

# 全角空格与各种空白
_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"[\s\u3000]+")


def parse_amount(value: object, *, source: SourceRef, field: str) -> Decimal:
    """把任意来源的金额文本解析为 Decimal。

    Args:
        value: 原始值，可能是 str / int / float / Decimal / None。
        source: 源文件定位，用于错误信息定位到具体行。
        field: 字段名（如 "debit"），用于错误信息。

    Returns:
        解析后的 Decimal。

    Raises:
        DataQualityError: 值非空但无法解析为金额。
    """
    if value is None:
        return Decimal("0")

    if isinstance(value, Decimal):
        return value

    if isinstance(value, (int,)):
        return Decimal(value)

    if isinstance(value, float):
        # float 直接转 Decimal 会带入二进制误差，先转字符串
        if value != value:  # NaN
            raise DataQualityError(
                f"{source.file} row {source.row} field '{field}': NaN is not a valid amount"
            )
        return Decimal(str(value))

    if not isinstance(value, str):
        raise DataQualityError(
            f"{source.file} row {source.row} field '{field}': unsupported type {type(value).__name__}"
        )

    # 统一空白
    text = _WHITESPACE_RE.sub("", value).replace('"', "").replace("'", "")

    if text in _EMPTY_AMOUNT_TOKENS:
        return Decimal("0")

    # 括号负数：(1,234.56) -> -1234.56
    is_negative = False
    if text.startswith("(") and text.endswith(")"):
        is_negative = True
        text = text[1:-1]
        text = _WHITESPACE_RE.sub("", text)

    # 剥离千分位逗号
    text = text.replace(",", "")

    # 剥离货币符号
    for sym in ("¥", "￥", "$", "€", "£"):
        text = text.replace(sym, "")

    # 处理前置正负号
    if text.startswith("-"):
        is_negative = not is_negative
        text = text[1:]
    elif text.startswith("+"):
        text = text[1:]

    text = text.strip()
    if text in _EMPTY_AMOUNT_TOKENS:
        return Decimal("0")

    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        raise DataQualityError(
            f"{source.file} row {source.row} field '{field}': cannot parse '{value}' as amount"
        )

    if is_negative:
        amount = -amount

    return amount


def quantize_money(value: Decimal) -> Decimal:
    """把金额量化到分（两位小数）。"""
    return value.quantize(MONEY_QUANT)
