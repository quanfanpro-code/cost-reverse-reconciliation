"""流转引擎测试：禁止复合凭证重复计算。"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from cost_reconciliation.adapters import load_journal
from cost_reconciliation.account_mapping import resolve_account_roles, suggest_account_roles
from cost_reconciliation.flow_engine import build_flow_edges
from cost_reconciliation.vouchers import group_vouchers

FIXTURES = Path(__file__).parent / "fixtures"


def _build_role_map(lines):
    suggestions = suggest_account_roles(lines)
    return resolve_account_roles(suggestions)


def test_simple_voucher_produces_one_edge():
    """一借一贷简单凭证应产生一条确定边。"""
    lines = load_journal(FIXTURES / "simple_flow_gbk.tsv", entity="测试", ledger="默认")
    groups = group_vouchers(lines)
    role_map = _build_role_map(lines)
    result = build_flow_edges(groups, role_map)
    # 三张凭证：记-1(库存→主营成本)、记-2(生产成本→库存)、记-3(原材料→生产成本)
    assert len(result.edges) == 3
    # 记-1 应是 借COGS/贷FINISHED_GOODS，金额 1000（库存商品转主营业务成本）
    cogs_edges = [e for e in result.edges if e.debit_role == "COGS"]
    assert len(cogs_edges) == 1
    assert cogs_edges[0].amount == Decimal("1000")
    assert cogs_edges[0].credit_role == "FINISHED_GOODS"
    assert cogs_edges[0].determination == "SIMPLE_VOUCHER"


def test_two_debits_one_credit_does_not_duplicate_amount():
    """100元复合凭证（借60+借40/贷100）不应生成200元。"""
    lines = load_journal(FIXTURES / "compound_ambiguous_utf8.tsv", entity="测试", ledger="默认")
    groups = group_vouchers(lines)
    role_map = _build_role_map(lines)
    result = build_flow_edges(groups, role_map)

    # 复合凭证应全部进入未分配
    assert len(result.edges) == 0
    assert len(result.unresolved) == 1
    assert result.unresolved[0].reason_code == "AMBIGUOUS_MULTI_LINE"
    # 借方合计 100（60+40），贷方合计 100
    assert result.unresolved[0].debit_total == Decimal("100")
    assert result.unresolved[0].credit_total == Decimal("100")
    # 确定边总额为 0，没有重复计算
    assert sum(e.amount for e in result.edges) == Decimal("0")


def test_unresolved_voucher_has_source_refs():
    """未分配凭证应包含源行引用，便于追溯。"""
    lines = load_journal(FIXTURES / "compound_ambiguous_utf8.tsv", entity="测试", ledger="默认")
    groups = group_vouchers(lines)
    role_map = _build_role_map(lines)
    result = build_flow_edges(groups, role_map)
    assert len(result.unresolved) == 1
    assert len(result.unresolved[0].line_refs) == 3  # 三行
    for ref in result.unresolved[0].line_refs:
        assert ref.row > 0


def test_flow_edges_target_classification():
    """流转边应识别目标分类。"""
    lines = load_journal(FIXTURES / "simple_flow_gbk.tsv", entity="测试", ledger="默认")
    groups = group_vouchers(lines)
    role_map = _build_role_map(lines)
    result = build_flow_edges(groups, role_map)
    pairs = {(e.debit_role, e.credit_role) for e in result.edges}
    assert ("COGS", "FINISHED_GOODS") in pairs
    assert ("FINISHED_GOODS", "WIP") in pairs
    assert ("WIP", "RAW_MATERIAL") in pairs
