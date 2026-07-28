"""主营业务成本倒轧表行结构定义。

按参考模板 assets/templates/参考模板-主营业务成本倒轧表.xlsx 的真实结构定义：
- 单 Sheet"主营业务成本倒轧表"
- R1 标题 | R2-R3 被审计单位/编制复核信息 | R4 表头
- R5-R25 倒轧公式数据行（21 行）
- R26-R27 审计说明 | R28-R29 审计结论 | R30 提示

列结构：A项目内容 | B计算说明 | C数据来源 | D索引号 | E未审数 | F审计调整 | G审定数 | H上期数
公式：一般行 G=E+F；小计行 E/F/G/H 按加减公式。

行标识系统：
- 每行有唯一 row_id（如 raw_material_open）
- 小计行的 sum_formula 用 row_id 引用（非固定行号）
- 渲染时根据数据动态过滤行，公式自动重算（跳过的行不引用，当0处理）
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

RowType = Literal["input", "subtotal", "total", "detail"]


@dataclass(frozen=True)
class ReconciliationRow:
    """倒轧表单行定义。"""
    row_id: str           # 唯一行标识（用于公式引用）
    label: str            # 项目内容（A列）
    calc_note: str        # 计算说明（B列，如 ⑴ ⑹=⑴+⑵+⑶-⑷-⑸）
    data_source: str      # 数据来源（C列）
    row_type: RowType     # input/subtotal/total/detail
    # 小计/总计行的公式引用（用 row_id，如 "raw_material_open+raw_material_purchase-raw_material_close"）
    # None 表示普通行（G=E+F）
    sum_formula: str | None = None
    # 该行对应的输入字段名（用于判断是否有数据 + 填充 E 列）
    input_field: str | None = None


# 倒轧表 21 行数据定义
# sum_formula 用 row_id 引用，渲染时动态映射到实际 Excel 行号
RECONCILIATION_TABLE_ROWS: tuple[ReconciliationRow, ...] = (
    # === 原材料段 ===
    ReconciliationRow("raw_material_open", "期初原材料余额", "⑴", "总账“材料”账户期初余额", "input",
                      input_field="raw_material_open"),
    ReconciliationRow("raw_material_purchase", "加：本期购入材料净额", "⑵", "“材料”借方购入额扣退货折让金额", "input",
                      input_field="raw_material_purchase"),
    ReconciliationRow("raw_material_other_increase", "加：其他增加额", "⑶", "“材料”借方其他发生额", "input",
                      input_field="raw_material_other_increase"),
    ReconciliationRow("raw_material_close", "减：期末原材料余额", "⑷", "总账“材料”账户年末余额", "input",
                      input_field="raw_material_close"),
    ReconciliationRow("raw_material_other_issue", "减：其他原材料发出额", "⑸", "“材料”贷方其他发生额", "input",
                      input_field="raw_material_other_issue"),
    # 直接材料成本（小计）
    ReconciliationRow("direct_material_cost", "直接材料成本", "⑹=⑴+⑵+⑶-⑷-⑸", "生产成本明细账", "subtotal",
                      sum_formula="raw_material_open+raw_material_purchase+raw_material_other_increase-raw_material_close-raw_material_other_issue"),
    # === 生产成本构成段 ===
    ReconciliationRow("direct_labor", "加：直接人工成本", "⑺", "生产成本明细账", "input",
                      input_field="direct_labor"),
    ReconciliationRow("overhead", "加：制造费用", "⑻", "生产成本明细账", "input",
                      input_field="overhead_applied"),
    ReconciliationRow("material_in_overhead", "其中：材料费用", "", "“材料”转入“制造费用”借方金额", "detail"),
    ReconciliationRow("special_tools", "专用工模具", "⑼", "生产成本明细账", "input",
                      input_field="special_tools"),
    # 产品生产成本（小计）
    ReconciliationRow("production_cost", "产品生产成本", "⑽=⑹+⑺+⑻+⑼", "“生产成本”借方发生额", "subtotal",
                      sum_formula="direct_material_cost+direct_labor+overhead+special_tools"),
    # === 在产品段 ===
    ReconciliationRow("wip_open", "加：在产品期初余额", "⑾", "“生产成本”期初余额", "input",
                      input_field="wip_open"),
    ReconciliationRow("wip_close", "减：在产品期末余额", "⑿", "“生产成本”期末余额", "input",
                      input_field="wip_close"),
    # 产成品（库存商品）成本（小计）
    ReconciliationRow("finished_goods_cost", "产成品（库存商品）成本", "⒀=⑽+⑾-⑿", "“生产成本”转入“产成品”借方金额", "subtotal",
                      sum_formula="production_cost+wip_open-wip_close"),
    # === 产成品段 ===
    ReconciliationRow("finished_goods_open", "加：产成品期初余额", "⒁", "“产成品”账户期初余额", "input",
                      input_field="finished_goods_open"),
    ReconciliationRow("finished_goods_other_increase", "加：其他增加额", "⒂", "", "input",
                      input_field="finished_goods_other_increase"),
    ReconciliationRow("finished_goods_close", "减：产成品期末余额", "⒃", "“产成品”账户期末余额", "input",
                      input_field="finished_goods_close"),
    ReconciliationRow("self_made_self_used", "减：自制自用产品成本", "⒄", "“产成品”转入“生产成本”借方金额", "input",
                      input_field="self_made_self_used"),
    ReconciliationRow("internal_usage", "减：内部领用产品成本", "⒅", "内部领用记录", "input",
                      input_field="internal_usage"),
    ReconciliationRow("finished_goods_other_issue", "减：其他产成品发出额", "⑲", "产成品折价、盘亏、废损会计记录", "input",
                      input_field="finished_goods_other_issue"),
    # 主营业务成本（总计）
    ReconciliationRow("cogs", "主营业务成本", "⑳=⒀+⒁+⒂-⒃-⒄-⒅-⑲", "", "total",
                      sum_formula="finished_goods_cost+finished_goods_open+finished_goods_other_increase-finished_goods_close-self_made_self_used-internal_usage-finished_goods_other_issue"),
)

# 表头行（R4）
TABLE_HEADERS: tuple[str, ...] = (
    "项目内容", "计算说明", "数据来源", "索引号",
    "未审数", "审计调整", "审定数", "上期数"
)

# 列宽（参考模板）
COLUMN_WIDTHS: dict[str, float] = {
    "A": 22.6, "B": 16.1, "C": 33.1, "D": 10.6,
    "E": 16.0, "F": 14.4, "G": 16.9, "H": 16.4,
}

# 会计数字格式（参考模板）
ACCOUNTING_NUMBER_FORMAT = '_ * #,##0.00_ ;_ * \\-#,##0.00_ ;_ * "-"??_ ;_ @_ '

# 数据起始行（R5）
DATA_START_ROW = 5
# 数据结束行（R5 + 21行 - 1 = R25，模板保留所有行时）
DATA_END_ROW = DATA_START_ROW + len(RECONCILIATION_TABLE_ROWS) - 1


def resolve_sum_formula(
    sum_formula: str,
    row_id_to_excel_row: dict[str, int],
    column: str,
) -> str:
    """把 row_id 引用的公式转成 Excel 单元格引用公式。

    Args:
        sum_formula: 如 "raw_material_open+raw_material_purchase-raw_material_close"
        row_id_to_excel_row: row_id -> Excel 行号 映射（只含实际显示的行）
        column: 列字母（E/F/G/H）

    Returns:
        Excel 公式，如 "=E5+E6-E8"。跳过的行不引用（当0处理）。
        若无任何依赖行匹配，返回空字符串（渲染时留空）。
    """
    tokens = re.findall(r'([+-]?)([a-z_]+)', sum_formula)
    parts: list[str] = []
    for sign, row_id in tokens:
        if row_id in row_id_to_excel_row:
            excel_row = row_id_to_excel_row[row_id]
            prefix = "-" if sign == "-" else ""
            parts.append(f"{prefix}{column}{excel_row}")
    if not parts:
        return ""  # 无依赖行匹配，返回空
    return "=" + "+".join(parts).replace("+-", "-")


def filter_rows_by_data(
    rows: tuple[ReconciliationRow, ...],
    has_data: dict[str, bool],
) -> tuple[ReconciliationRow, ...]:
    """根据数据情况过滤行，返回实际显示的行。

    规则：
    - input 行：有数据则保留，无数据则跳过
    - detail 行：跳过（仅说明性）
    - subtotal 行：依赖行至少一个保留则保留（迭代传播）
    - total 行：始终保留（主营业务成本必须有）

    迭代传播：小计行可能依赖其他小计行，需多轮判断直到稳定。
    """
    kept: set[str] = set()
    # 第一轮：保留有数据的 input 行 + total 行
    for row in rows:
        if row.row_type == "total":
            kept.add(row.row_id)
        elif row.row_type == "input" and has_data.get(row.row_id, False):
            kept.add(row.row_id)

    # 迭代传播：小计行如果依赖至少一个已保留行则保留
    changed = True
    while changed:
        changed = False
        for row in rows:
            if row.row_id in kept or row.row_type != "subtotal":
                continue
            if row.sum_formula:
                dep_ids = re.findall(r'[a-z_]+', row.sum_formula)
                if any(did in kept for did in dep_ids):
                    kept.add(row.row_id)
                    changed = True

    return tuple(row for row in rows if row.row_id in kept)
