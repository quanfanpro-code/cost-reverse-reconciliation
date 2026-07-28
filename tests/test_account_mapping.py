"""科目角色映射测试。"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from cost_reconciliation.account_mapping import (
    resolve_account_roles,
    suggest_account_roles,
)
from cost_reconciliation.adapters import load_journal
from cost_reconciliation.errors import InputContractError

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def simple_lines():
    return load_journal(FIXTURES / "simple_flow_gbk.tsv", entity="测试", ledger="默认")


def test_code_mapping_priority_over_name(simple_lines):
    """科目编码前缀映射优先于名称关键词。"""
    suggestions = suggest_account_roles(simple_lines)
    by_code = {s.account_code: s for s in suggestions}
    # 6401 应映射为 COGS
    assert by_code["6401"].suggested_role == "COGS"
    assert by_code["6401"].status == "UNIQUE"
    # 1405 库存商品 → FINISHED_GOODS
    assert by_code["1405"].suggested_role == "FINISHED_GOODS"
    # 5001 生产成本 → WIP
    assert by_code["5001"].suggested_role == "WIP"
    # 1403 原材料 → RAW_MATERIAL
    assert by_code["1403"].suggested_role == "RAW_MATERIAL"


def test_ambiguous_account_detected():
    """一个科目同时命中生产成本和制造费用时应为歧义。"""
    from cost_reconciliation.models import JournalLine, SourceRef, VoucherKey

    src = SourceRef(Path("t.tsv"), None, 1)
    key = VoucherKey("E", "L", 2025, 1, "记", "1")
    # 名称同时含"生产成本"和"制造费用"，编码用未在 CODE_PREFIX_ROLES 的 9999
    line = JournalLine(
        source=src, voucher_key=key, line_no="1", date="2025-01-01",
        summary="测试", account_code="9999", account_name="生产成本-制造费用转入",
        parent_account="生产成本", debit=Decimal("100"), credit=Decimal("0"),
        auxiliary="", source_counterpart="",
    )
    suggestions = suggest_account_roles([line])
    amb = [s for s in suggestions if s.status == "AMBIGUOUS"]
    assert len(amb) == 1
    assert "WIP" in amb[0].ambiguous_candidates
    assert "MANUFACTURING_OVERHEAD" in amb[0].ambiguous_candidates


def test_resolve_raises_on_ambiguous_without_confirmation():
    """歧义未确认时 resolve 必须抛 InputContractError。"""
    from cost_reconciliation.models import JournalLine, SourceRef, VoucherKey

    src = SourceRef(Path("t.tsv"), None, 1)
    key = VoucherKey("E", "L", 2025, 1, "记", "1")
    line = JournalLine(
        source=src, voucher_key=key, line_no="1", date="2025-01-01",
        summary="测试", account_code="9999", account_name="生产成本-制造费用转入",
        parent_account="生产成本", debit=Decimal("100"), credit=Decimal("0"),
        auxiliary="", source_counterpart="",
    )
    suggestions = suggest_account_roles([line])
    with pytest.raises(InputContractError, match="9999"):
        resolve_account_roles(suggestions)


def test_resolve_with_confirmation_succeeds():
    """用户提供确认后 resolve 应成功。"""
    from cost_reconciliation.models import JournalLine, SourceRef, VoucherKey

    src = SourceRef(Path("t.tsv"), None, 1)
    key = VoucherKey("E", "L", 2025, 1, "记", "1")
    line = JournalLine(
        source=src, voucher_key=key, line_no="1", date="2025-01-01",
        summary="测试", account_code="9999", account_name="生产成本-制造费用转入",
        parent_account="生产成本", debit=Decimal("100"), credit=Decimal("0"),
        auxiliary="", source_counterpart="",
    )
    suggestions = suggest_account_roles([line])
    role_map = resolve_account_roles(suggestions, confirmations={"9999": "WIP"})
    assert role_map["9999"] == "WIP"
