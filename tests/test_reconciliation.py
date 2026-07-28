"""倒扎勾稽测试。"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from cost_reconciliation.adapters import load_journal
from cost_reconciliation.account_mapping import resolve_account_roles, suggest_account_roles
from cost_reconciliation.flow_engine import build_flow_edges
from cost_reconciliation.models import ReconciliationInputs
from cost_reconciliation.reconciliation import build_reconciliation
from cost_reconciliation.vouchers import group_vouchers

FIXTURES = Path(__file__).parent / "fixtures"


def _build_flow_result():
    lines = load_journal(FIXTURES / "simple_flow_gbk.tsv", entity="测试", ledger="默认")
    groups = group_vouchers(lines)
    role_map = resolve_account_roles(suggest_account_roles(lines))
    return build_flow_edges(groups, role_map)


def test_missing_balances_downgrades_to_flow_analysis():
    """没有期初期末数据时降级为 FLOW_ANALYSIS。"""
    flow = _build_flow_result()
    result = build_reconciliation(flow, balances=None)
    assert result.mode == "FLOW_ANALYSIS"
    assert result.sales_cost_difference is None
    assert result.completion_difference is None
    assert result.status == "MISSING_INPUT"
    assert len(result.missing_items) > 0


def test_partial_balances_downgrades():
    """部分资料缺失也降级。"""
    flow = _build_flow_result()
    balances = ReconciliationInputs(
        finished_goods_open=Decimal("5000"),
        # 其他字段都缺
    )
    result = build_reconciliation(flow, balances)
    assert result.mode == "FLOW_ANALYSIS"
    assert result.status == "MISSING_INPUT"
    assert "期末产成品余额" in result.missing_items


def test_full_reconciliation_matched():
    """完整资料且差异为 0 时应为 MATCHED。"""
    flow = _build_flow_result()
    # simple_flow_gbk: 销售成本 1000，完工入库 500，原材料投入 300
    # 设计 balances 使差异为 0：
    # 产成品段：可供 = 期初 + 完工(500) + 外购(0) + 其他(0) = 期初+500
    #            预计转出 = 可供 - 期末 - 非销售(0) - 其他(0) = 期初+500-期末
    #            实际 = 1000，要差异 0 → 期初+500-期末 = 1000 → 期末 = 期初-500
    # 取期初=1500, 期末=1000
    # 生产成本段：可归集 = 期初在产品 + 直接材料(300) + 直接人工(0) + 制造费用(0) + 其他(0) = 期初在产品+300
    #             预计完工 = 可归集 - 期末在产品 - 非完工(0) = 期初在产品+300-期末在产品
    #             实际 = 500，要差异 0 → 期初在产品+300-期末在产品 = 500 → 期末在产品 = 期初在产品-200
    # 取期初在产品=200, 期末在产品=0
    balances = ReconciliationInputs(
        finished_goods_open=Decimal("1500"),
        finished_goods_close=Decimal("1000"),
        wip_open=Decimal("200"),
        wip_close=Decimal("0"),
        completion_input=Decimal("500"),
        purchased_goods=Decimal("0"),
        other_increase=Decimal("0"),
        non_sales_issue=Decimal("0"),
        other_decrease=Decimal("0"),
        direct_material=Decimal("300"),
        direct_labor=Decimal("0"),
        overhead_applied=Decimal("0"),
        other_input=Decimal("0"),
        non_completion_transfer=Decimal("0"),
    )
    result = build_reconciliation(flow, balances)
    assert result.mode == "FULL_RECONCILIATION"
    assert result.status == "MATCHED"
    assert result.sales_cost_difference == Decimal("0")
    assert result.completion_difference == Decimal("0")


def test_difference_detected_when_closing_changed():
    """期末产成品改 1 元，差异应准确变为 1 元。"""
    flow = _build_flow_result()
    balances = ReconciliationInputs(
        finished_goods_open=Decimal("1500"),
        finished_goods_close=Decimal("1001"),  # 比匹配值多 1
        wip_open=Decimal("200"),
        wip_close=Decimal("0"),
        completion_input=Decimal("500"),
        purchased_goods=Decimal("0"),
        other_increase=Decimal("0"),
        non_sales_issue=Decimal("0"),
        other_decrease=Decimal("0"),
        direct_material=Decimal("300"),
        direct_labor=Decimal("0"),
        overhead_applied=Decimal("0"),
        other_input=Decimal("0"),
        non_completion_transfer=Decimal("0"),
    )
    result = build_reconciliation(flow, balances)
    assert result.mode == "FULL_RECONCILIATION"
    assert result.status == "DIFFERENCE"
    # 期末多 1 → 预计转出少 1 → 实际 - 预计 = 0 - (-1) = 1... 
    # 实际 1000，预计 = 1500+500-1001 = 999，差异 = 1000-999 = 1
    assert result.sales_cost_difference == Decimal("1")
