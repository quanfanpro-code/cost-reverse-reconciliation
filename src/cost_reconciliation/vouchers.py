"""凭证分组与数据质量校验。

核心修复：
- 用 VoucherKey（实体+账套+年度+期间+凭证类型+凭证号）分组，防止跨月同号串单；
- 借贷差额超过容差进入 unbalanced；
- 完全相同来源哈希和业务字段的行进入 duplicate_candidates，但不得未经确认自动删除。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from .models import JournalLine, SourceRef, VoucherKey

DEFAULT_TOLERANCE: Final[Decimal] = Decimal("0.01")


@dataclass(frozen=True)
class VoucherValidationReport:
    """凭证校验报告。"""
    total_vouchers: int
    total_lines: int
    unbalanced: tuple[tuple[VoucherKey, Decimal, Decimal, Decimal], ...]  # key, debit, credit, diff
    duplicate_candidates: tuple[tuple[VoucherKey, tuple[SourceRef, ...]], ...]
    zero_amount_lines: int


def group_vouchers(lines: list[JournalLine]) -> dict[VoucherKey, tuple[JournalLine, ...]]:
    """按 VoucherKey 分组。

    跨月份、跨凭证类型、跨账套的同号凭证不会合并。
    """
    from collections import defaultdict
    groups: dict[VoucherKey, list[JournalLine]] = defaultdict(list)
    for line in lines:
        groups[line.voucher_key].append(line)
    return {k: tuple(v) for k, v in groups.items()}


def _line_fingerprint(line: JournalLine) -> str:
    """生成行指纹，用于重复行检测（不含 source.row，允许不同来源的相同业务行）。"""
    raw = "|".join([
        line.voucher_key.entity, line.voucher_key.ledger,
        str(line.voucher_key.fiscal_year), str(line.voucher_key.period),
        line.voucher_key.voucher_type, line.voucher_key.voucher_no,
        line.line_no, line.date, line.summary,
        line.account_code, line.account_name, line.parent_account,
        str(line.debit), str(line.credit),
    ])
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def validate_vouchers(
    groups: dict[VoucherKey, tuple[JournalLine, ...]],
    tolerance: Decimal = DEFAULT_TOLERANCE,
) -> VoucherValidationReport:
    """校验凭证借贷平衡和重复行。"""
    unbalanced: list[tuple[VoucherKey, Decimal, Decimal, Decimal]] = []
    duplicate_candidates: list[tuple[VoucherKey, tuple[SourceRef, ...]]] = []
    zero_lines = 0
    total_lines = 0

    for key, lines in groups.items():
        debit_total = Decimal("0")
        credit_total = Decimal("0")
        fingerprints: dict[str, list[SourceRef]] = {}

        for line in lines:
            total_lines += 1
            debit_total += line.debit
            credit_total += line.credit
            if line.debit == 0 and line.credit == 0:
                zero_lines += 1
            fp = _line_fingerprint(line)
            fingerprints.setdefault(fp, []).append(line.source)

        diff = debit_total - credit_total
        if abs(diff) > tolerance:
            unbalanced.append((key, debit_total, credit_total, diff))

        for fp, refs in fingerprints.items():
            if len(refs) > 1:
                duplicate_candidates.append((key, tuple(refs)))

    return VoucherValidationReport(
        total_vouchers=len(groups),
        total_lines=total_lines,
        unbalanced=tuple(unbalanced),
        duplicate_candidates=tuple(duplicate_candidates),
        zero_amount_lines=zero_lines,
    )
