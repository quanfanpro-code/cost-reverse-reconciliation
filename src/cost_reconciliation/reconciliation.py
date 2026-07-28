"""资料驱动的倒扎勾稽。

两种模式：
- FLOW_ANALYSIS：缺期初期末存货/在产品资料时降级，倒扎公式字段为 None，警告列出缺失项；
- FULL_RECONCILIATION：资料完整时计算两段差异（销售成本差异 + 完工成本差异）。

默认公式（来自审计实务）：

产成品段：
  产成品可供销售成本 = 期初产成品 + 完工入库 + 外购产成品 + 其他增加
  预计销售成本转出 = 产成品可供销售成本 - 期末产成品 - 非销售转出 - 其他减少
  销售成本差异 = 序时账中存货转主营成本金额 - 预计销售成本转出

生产成本段：
  生产成本可归集额 = 期初在产品 + 直接材料 + 直接人工 + 制造费用 + 其他投入
  预计完工入库 = 生产成本可归集额 - 期末在产品 - 非完工转出
  完工成本差异 = 序时账中生产成本转产成品金额 - 预计完工入库

状态仅使用 MATCHED / DIFFERENCE / MISSING_INPUT。不得输出"审计无异常"等文字。
"""
from __future__ import annotations

from decimal import Decimal
from typing import Literal

from .models import FlowEdge, ReconciliationInputs, ReconciliationResult
from .flow_engine import FlowBuildResult


def _is_complete_sales_side(b: ReconciliationInputs) -> bool:
    """产成品段所需资料是否齐全。"""
    return all(v is not None for v in [
        b.finished_goods_open, b.finished_goods_close,
        b.completion_input, b.purchased_goods,
        b.other_increase, b.non_sales_issue, b.other_decrease,
    ])


def _is_complete_production_side(b: ReconciliationInputs) -> bool:
    """生产成本段所需资料是否齐全。"""
    return all(v is not None for v in [
        b.wip_open, b.wip_close,
        b.direct_material, b.direct_labor, b.overhead_applied,
        b.other_input, b.non_completion_transfer,
    ])


def _sum_flow_amount(edges: tuple[FlowEdge, ...], debit_role: str, credit_role: str) -> Decimal:
    """汇总指定借贷角色组合的流转边金额。"""
    total = Decimal("0")
    for e in edges:
        if e.debit_role == debit_role and e.credit_role == credit_role:
            total += e.amount
    return total


def build_reconciliation(
    flow_result: FlowBuildResult,
    balances: ReconciliationInputs | None,
) -> ReconciliationResult:
    """构建倒扎勾稽结果。

    Args:
        flow_result: 流转引擎输出。
        balances: 完整倒扎附加输入。None 或缺字段时降级。

    Returns:
        ReconciliationResult。
    """
    edges = flow_result.edges

    if balances is None:
        return ReconciliationResult(
            mode="FLOW_ANALYSIS",
            sales_cost_difference=None,
            completion_difference=None,
            status="MISSING_INPUT",
            missing_items=(
                "期初产成品余额", "期末产成品余额", "期初在产品余额", "期末在产品余额",
                "完工入库金额", "外购产成品金额", "直接材料投入", "直接人工投入",
                "制造费用投入", "其他调整项",
            ),
            details={"reason": "未提供任何倒扎附加输入，降级为成本流转分析"},
        )

    missing: list[str] = []
    if not _is_complete_sales_side(balances):
        missing.extend([
            f for f, v in [
                ("期初产成品余额", balances.finished_goods_open),
                ("期末产成品余额", balances.finished_goods_close),
                ("完工入库金额", balances.completion_input),
                ("外购产成品金额", balances.purchased_goods),
                ("其他增加", balances.other_increase),
                ("非销售转出", balances.non_sales_issue),
                ("其他减少", balances.other_decrease),
            ] if v is None
        ])

    if not _is_complete_production_side(balances):
        missing.extend([
            f for f, v in [
                ("期初在产品余额", balances.wip_open),
                ("期末在产品余额", balances.wip_close),
                ("直接材料投入", balances.direct_material),
                ("直接人工投入", balances.direct_labor),
                ("制造费用投入", balances.overhead_applied),
                ("其他投入", balances.other_input),
                ("非完工转出", balances.non_completion_transfer),
            ] if v is None
        ])

    if missing:
        return ReconciliationResult(
            mode="FLOW_ANALYSIS",
            sales_cost_difference=None,
            completion_difference=None,
            status="MISSING_INPUT",
            missing_items=tuple(missing),
            details={"reason": f"缺少 {len(missing)} 项倒扎资料，降级为成本流转分析"},
        )

    # 资料齐全，计算两段差异
    assert balances.finished_goods_open is not None
    assert balances.finished_goods_close is not None
    assert balances.completion_input is not None
    assert balances.purchased_goods is not None
    assert balances.other_increase is not None
    assert balances.non_sales_issue is not None
    assert balances.other_decrease is not None
    assert balances.wip_open is not None
    assert balances.wip_close is not None
    assert balances.direct_material is not None
    assert balances.direct_labor is not None
    assert balances.overhead_applied is not None
    assert balances.other_input is not None
    assert balances.non_completion_transfer is not None

    # 产成品段
    available_cost = (
        balances.finished_goods_open
        + balances.completion_input
        + balances.purchased_goods
        + balances.other_increase
    )
    expected_sales_cost = (
        available_cost
        - balances.finished_goods_close
        - balances.non_sales_issue
        - balances.other_decrease
    )
    # 实际销售成本 = 借COGS/贷FINISHED_GOODS + 借COGS/贷GOODS_IN_TRANSIT
    actual_sales_cost = _sum_flow_amount(edges, "COGS", "FINISHED_GOODS") + _sum_flow_amount(edges, "COGS", "GOODS_IN_TRANSIT")
    sales_diff = actual_sales_cost - expected_sales_cost

    # 生产成本段
    production_collectable = (
        balances.wip_open
        + balances.direct_material
        + balances.direct_labor
        + balances.overhead_applied
        + balances.other_input
    )
    expected_completion = (
        production_collectable
        - balances.wip_close
        - balances.non_completion_transfer
    )
    # 实际完工入库 = 借FINISHED_GOODS/贷WIP + 借GOODS_IN_TRANSIT/贷WIP
    actual_completion = _sum_flow_amount(edges, "FINISHED_GOODS", "WIP") + _sum_flow_amount(edges, "GOODS_IN_TRANSIT", "WIP")
    completion_diff = actual_completion - expected_completion

    # 状态判定
    tolerance = Decimal("0.01")
    has_diff = abs(sales_diff) > tolerance or abs(completion_diff) > tolerance
    status: Literal["MATCHED", "DIFFERENCE", "MISSING_INPUT"] = "DIFFERENCE" if has_diff else "MATCHED"

    return ReconciliationResult(
        mode="FULL_RECONCILIATION",
        sales_cost_difference=sales_diff,
        completion_difference=completion_diff,
        status=status,
        missing_items=(),
        details={
            "产成品可供销售成本": str(available_cost),
            "预计销售成本转出": str(expected_sales_cost),
            "序时账实际销售成本": str(actual_sales_cost),
            "生产成本可归集额": str(production_collectable),
            "预计完工入库": str(expected_completion),
            "序时账实际完工入库": str(actual_completion),
        },
    )
