"""统一账务数据模型。

所有 dataclass 设为 frozen=True，防止后续流程原地篡改原始记录。
金额一律使用 Decimal，禁止二进制 float 参与控制总额、分配或差异计算。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal


AccountRole = Literal[
    "COGS",              # 主营业务成本
    "FINISHED_GOODS",    # 库存商品 / 产成品
    "GOODS_IN_TRANSIT",  # 发出商品
    "WIP",               # 生产成本 / 在产品
    "RAW_MATERIAL",      # 原材料
    "DIRECT_LABOR",      # 直接人工
    "MANUFACTURING_OVERHEAD",  # 制造费用
    "PURCHASED_GOODS",   # 外购产成品
    "ADJUSTMENT",        # 盘盈盘亏等调整
    "OTHER",             # 其他（不丢弃，保留为待确认）
]


@dataclass(frozen=True)
class SourceRef:
    """源文件定位，用于凭证追溯。"""
    file: Path
    sheet: str | None
    row: int


@dataclass(frozen=True)
class VoucherKey:
    """凭证唯一键。

    仅凭凭证编号分组会在跨月份、跨凭证类型或跨账套时串单，
    必须组合实体、账套、会计年度、期间、凭证类型、凭证号。
    """
    entity: str
    ledger: str
    fiscal_year: int
    period: int
    voucher_type: str
    voucher_no: str


@dataclass(frozen=True)
class JournalLine:
    """单条序时账记录（统一模型）。"""
    source: SourceRef
    voucher_key: VoucherKey
    line_no: str
    date: str
    summary: str
    account_code: str
    account_name: str
    parent_account: str
    debit: Decimal
    credit: Decimal
    auxiliary: str
    source_counterpart: str  # 源系统提供的对方科目或对方行标识


@dataclass(frozen=True)
class FlowEdge:
    """确定的成本流转边。

    determination 取值：
    - SIMPLE_VOUCHER: 凭证聚合后恰好一个借方角色、一个贷方角色且金额相等；
    - SOURCE_COUNTERPART: 源系统提供可验证的对方行标识，分配合计与凭证借贷金额一致。
    """
    voucher_key: VoucherKey
    source_line_refs: tuple[SourceRef, ...]
    debit_role: AccountRole
    credit_role: AccountRole
    amount: Decimal
    determination: Literal["SOURCE_COUNTERPART", "SIMPLE_VOUCHER"]


@dataclass(frozen=True)
class UnresolvedVoucher:
    """未分配凭证。复合凭证、映射歧义、借贷不平等事项。"""
    voucher_key: VoucherKey
    reason_code: str  # AMBIGUOUS_MULTI_LINE / UNBALANCED / ROLE_AMBIGUOUS / OUT_OF_SCOPE
    debit_total: Decimal
    credit_total: Decimal
    line_refs: tuple[SourceRef, ...]


@dataclass(frozen=True)
class RunResult:
    """一次运行的最终结果。"""
    mode: Literal["FLOW_ANALYSIS", "FULL_RECONCILIATION"]
    output_path: Path
    flow_edges: tuple[FlowEdge, ...]
    unresolved: tuple[UnresolvedVoucher, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class ReconciliationInputs:
    """完整倒扎附加输入。

    金额字段允许为 None，禁止用 0 代表"未提供"。
    None 表示未提供，0 表示明确为零。
    """
    finished_goods_open: Decimal | None = None       # 期初产成品
    finished_goods_close: Decimal | None = None      # 期末产成品
    wip_open: Decimal | None = None                  # 期初在产品
    wip_close: Decimal | None = None                 # 期末在产品
    completion_input: Decimal | None = None          # 完工入库（如能单独提供）
    purchased_goods: Decimal | None = None           # 外购产成品
    other_increase: Decimal | None = None            # 其他增加
    non_sales_issue: Decimal | None = None           # 非销售转出
    other_decrease: Decimal | None = None            # 其他减少
    direct_material: Decimal | None = None           # 直接材料投入
    direct_labor: Decimal | None = None              # 直接人工投入
    overhead_applied: Decimal | None = None          # 制造费用投入
    other_input: Decimal | None = None               # 其他投入
    non_completion_transfer: Decimal | None = None   # 非完工转出


@dataclass(frozen=True)
class ReconciliationResult:
    """倒扎勾稽结果。"""
    mode: Literal["FLOW_ANALYSIS", "FULL_RECONCILIATION"]
    sales_cost_difference: Decimal | None      # 销售成本差异（None=缺资料）
    completion_difference: Decimal | None      # 完工成本差异（None=缺资料）
    status: Literal["MATCHED", "DIFFERENCE", "MISSING_INPUT"]
    missing_items: tuple[str, ...]             # 缺失资料清单
    details: dict  # 供渲染使用的中间计算值
