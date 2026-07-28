"""凭证分组与校验测试。"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from cost_reconciliation.adapters import load_journal
from cost_reconciliation.models import SourceRef, VoucherKey
from cost_reconciliation.vouchers import group_vouchers, validate_vouchers

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def repeated_lines():
    return load_journal(FIXTURES / "repeated_voucher_numbers.xlsx", entity="测试", ledger="默认")


def test_same_voucher_number_in_two_periods_is_not_merged(repeated_lines):
    """跨月同号凭证不应合并。"""
    groups = group_vouchers(repeated_lines)
    assert len(groups) == 2
    assert {key.period for key in groups} == {1, 2}


def test_validate_reports_unbalanced():
    """借贷不平的凭证应进入 unbalanced。"""
    from cost_reconciliation.models import JournalLine

    src = SourceRef(Path("t.tsv"), None, 1)
    key = VoucherKey("E", "L", 2025, 1, "记", "1")
    # 借 100 / 贷 99，差 1，超过容差 0.01
    lines = [
        JournalLine(src, key, "1", "2025-01-01", "测试", "6401", "主营业务成本",
                    "主营业务成本", Decimal("100"), Decimal("0"), "", ""),
        JournalLine(src, key, "2", "2025-01-01", "测试", "1405", "库存商品",
                    "库存商品", Decimal("0"), Decimal("99"), "", ""),
    ]
    groups = {key: tuple(lines)}
    report = validate_vouchers(groups, tolerance=Decimal("0.01"))
    assert len(report.unbalanced) == 1
    assert report.unbalanced[0][3] == Decimal("1")


def test_validate_balanced_voucher(repeated_lines):
    groups = group_vouchers(repeated_lines)
    report = validate_vouchers(groups)
    assert len(report.unbalanced) == 0
    assert report.total_vouchers == 2
    assert report.total_lines == 4


def test_duplicate_candidates_not_auto_deleted():
    """重复行候选不应被自动删除。"""
    from cost_reconciliation.models import JournalLine

    src1 = SourceRef(Path("t.tsv"), None, 1)
    src2 = SourceRef(Path("t2.tsv"), None, 1)
    key = VoucherKey("E", "L", 2025, 1, "记", "1")
    # 两行完全相同的业务字段
    line1 = JournalLine(src1, key, "1", "2025-01-01", "测试", "6401", "主营业务成本",
                        "主营业务成本", Decimal("100"), Decimal("0"), "", "")
    line2 = JournalLine(src2, key, "1", "2025-01-01", "测试", "6401", "主营业务成本",
                        "主营业务成本", Decimal("100"), Decimal("0"), "", "")
    groups = {key: (line1, line2)}
    report = validate_vouchers(groups)
    assert len(report.duplicate_candidates) >= 1
