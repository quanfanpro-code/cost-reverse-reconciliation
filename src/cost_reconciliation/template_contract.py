"""模板合同：定义默认模板结构和业务槽位映射。

默认模板含 8 个 Sheet（见 REQUIRED_SHEETS）。
模板内不得出现真实公司、人员、日期、金额和本机路径。
零合并单元格：横向用跨列居中（centerContinuous），纵向用独立行。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import yaml

from .errors import TemplateContractError

# 默认模板必需的 Sheet
# 主表"主营业务成本倒轧表"按参考模板 assets/templates/参考模板-主营业务成本倒轧表.xlsx 格式
# 辅助 Sheet 保留可追溯性（凭证追溯、成本流转等）
REQUIRED_SHEETS: Final[tuple[str, ...]] = (
    "主营业务成本倒轧表",
    "成本流转",
    "未分配事项",
    "凭证追溯",
    "科目映射",
    "原始控制总额",
)

# 业务槽位 -> Sheet 名（renderer 通过槽位名取 Sheet，不写死 Sheet 名）
SLOT_TO_SHEET: Final[dict[str, str]] = {
    "reconciliation_table": "主营业务成本倒轧表",
    "flow_table": "成本流转",
    "unresolved_table": "未分配事项",
    "source_trace_table": "凭证追溯",
    "account_mapping_sheet": "科目映射",
    "control_totals_sheet": "原始控制总额",
}

# 必需槽位（缺一不可）
REQUIRED_SLOTS: Final[tuple[str, ...]] = ("reconciliation_table", "flow_table", "source_trace_table")


@dataclass(frozen=True)
class TemplateMapping:
    """业务槽位到 Sheet 名的映射。"""
    slots: dict[str, str] = field(default_factory=lambda: dict(SLOT_TO_SHEET))


@dataclass(frozen=True)
class TemplateDescriptor:
    """验证后的模板描述。"""
    path: Path
    sheets: tuple[str, ...]
    mapping: TemplateMapping


def load_template_mapping(path: Path) -> TemplateMapping:
    """加载模板映射 YAML。

    YAML 格式：
        slots:
          flow_table: 成本流转
          source_trace_table: 凭证追溯
          ...
    """
    path = Path(path)
    if not path.exists():
        raise TemplateContractError(f"template mapping not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise TemplateContractError(f"invalid YAML in {path}: {exc}")

    if not isinstance(data, dict) or "slots" not in data:
        # 若 YAML 只是把槽位直接列在顶层
        if isinstance(data, dict) and all(k in SLOT_TO_SHEET for k in data):
            return TemplateMapping(slots=dict(data))
        raise TemplateContractError(f"{path} 缺少 'slots' 字段或槽位不合法")

    slots = data["slots"]
    if not isinstance(slots, dict):
        raise TemplateContractError(f"{path} slots 必须是字典")

    # 校验槽位名合法
    invalid = set(slots.keys()) - set(SLOT_TO_SHEET.keys())
    if invalid:
        raise TemplateContractError(f"{path} 含未知槽位：{', '.join(sorted(invalid))}")

    return TemplateMapping(slots=slots)


def validate_template(path: Path, mapping: TemplateMapping) -> TemplateDescriptor:
    """验证模板是否包含 mapping 中所有槽位对应的 Sheet。"""
    path = Path(path)
    if not path.exists():
        raise TemplateContractError(f"template not found: {path}")

    from openpyxl import load_workbook
    try:
        wb = load_workbook(path, read_only=True)
    except Exception as exc:
        raise TemplateContractError(f"cannot open template {path}: {exc}")

    actual_sheets = tuple(wb.sheetnames)
    wb.close()

    # 检查必需 Sheet：mapping 里缺槽位或模板里缺 Sheet 都算缺失
    missing: list[str] = []
    for slot in REQUIRED_SLOTS:
        if slot not in mapping.slots:
            missing.append(f"槽位 {slot} 未在 mapping 中定义")
        elif mapping.slots[slot] not in actual_sheets:
            missing.append(f"Sheet '{mapping.slots[slot]}'（槽位 {slot}）")
    if missing:
        raise TemplateContractError(
            f"模板 {path.name} 缺少必需 Sheet/槽位：{', '.join(missing)}"
        )

    return TemplateDescriptor(path=path, sheets=actual_sheets, mapping=mapping)


def build_default_template(path: Path) -> None:
    """构建默认模板：主表"主营业务成本倒轧表"（按参考模板格式）+ 辅助 Sheet。

    按参考模板 assets/templates/参考模板-主营业务成本倒轧表.xlsx 的真实结构生成：
    - 单表倒轧公式链（原材料→直接材料→产品生产成本→产成品成本→主营业务成本）
    - 列：项目内容/计算说明/数据来源/索引号/未审数/审计调整/审定数/上期数
    - 含 Excel 公式（一般行 G=E+F；小计行 E/F/G/H 加减公式）
    - 零合并单元格：标题用跨列居中，信息行用独立单元格
    - 审计说明/审计结论区域默认空白
    """
    path = Path(path)
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    from .reconciliation_table import (
        RECONCILIATION_TABLE_ROWS, TABLE_HEADERS, COLUMN_WIDTHS,
        ACCOUNTING_NUMBER_FORMAT, DATA_START_ROW, DATA_END_ROW,
    )

    wb = Workbook()
    wb.remove(wb.active)

    # 样式定义（还原参考模板）
    title_font = Font(name="Times New Roman", size=16, bold=True)
    header_font = Font(name="宋体", size=10, bold=False)
    header_fill = PatternFill(start_color="D9E2F3", end_color="D9E2F3", fill_type="solid")
    data_font_text = Font(name="宋体", size=10)
    data_font_num = Font(name="Arial Narrow", size=10)
    subtotal_font = Font(name="宋体", size=10, bold=True)
    subtotal_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    verified_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
    info_font = Font(name="Arial Narrow", size=10)
    note_font = Font(name="宋体", size=10, bold=True)
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    def _set_cell(ws, r, c, value, *, font=None, fill=None, fmt=None, align=None):
        cell = ws.cell(row=r, column=c, value=value)
        cell.font = font or data_font_text
        if fill:
            cell.fill = fill
        if fmt:
            cell.number_format = fmt
        cell.alignment = align or Alignment(vertical="center")
        cell.border = thin_border

    # ============ Sheet 1: 主营业务成本倒轧表（主表，按参考模板格式）============
    ws = wb.create_sheet("主营业务成本倒轧表")

    # R1 标题：跨列居中 A-H（不用合并单元格）
    ws.cell(row=1, column=1, value="主营业务成本倒轧表").font = title_font
    ws.cell(row=1, column=1).alignment = Alignment(horizontal="center", vertical="center")
    for c in range(2, 9):  # B-H 设跨列居中
        ws.cell(row=1, column=c).alignment = Alignment(horizontal="centerContinuous", vertical="center")
    ws.row_dimensions[1].height = 25.5

    # R2 信息行：被审计单位 | 编制人 | 日期 | 索引号（独立单元格，不合并）
    _set_cell(ws, 2, 1, "被审计单位：", font=info_font, align=Alignment(vertical="center"))
    _set_cell(ws, 2, 3, "编制人：", font=info_font, align=Alignment(vertical="center"))
    _set_cell(ws, 2, 5, "日期：", font=info_font, align=Alignment(vertical="center"))
    _set_cell(ws, 2, 7, "索引号：", font=info_font, align=Alignment(vertical="center"))
    ws.row_dimensions[2].height = 15.0

    # R3 信息行：财务报表截止日/期间 | 复核人 | 日期 | 页次
    _set_cell(ws, 3, 1, "财务报表截止日/期间：", font=info_font, align=Alignment(vertical="center"))
    _set_cell(ws, 3, 3, "复核人：", font=info_font, align=Alignment(vertical="center"))
    _set_cell(ws, 3, 5, "日期：", font=info_font, align=Alignment(vertical="center"))
    _set_cell(ws, 3, 7, "页次：", font=info_font, align=Alignment(vertical="center"))
    ws.row_dimensions[3].height = 15.0

    # R4 表头
    for c, h in enumerate(TABLE_HEADERS, 1):
        _set_cell(ws, 4, c, h, font=header_font, fill=header_fill,
                  align=Alignment(horizontal="center", vertical="center"))
    ws.row_dimensions[4].height = 23.2

    # R5-R25 倒轧公式数据行（模板保留所有行，行号固定）
    # 构建 row_id -> Excel 行号 映射（用于公式引用）
    row_id_to_excel = {row.row_id: DATA_START_ROW + idx for idx, row in enumerate(RECONCILIATION_TABLE_ROWS)}
    from .reconciliation_table import resolve_sum_formula

    for idx, row_def in enumerate(RECONCILIATION_TABLE_ROWS):
        r = DATA_START_ROW + idx  # Excel 行号
        is_subtotal = row_def.row_type in ("subtotal", "total")
        row_font = subtotal_font if is_subtotal else data_font_text
        row_fill = subtotal_fill if is_subtotal else None

        # A 项目内容
        _set_cell(ws, r, 1, row_def.label, font=row_font, fill=row_fill)
        # B 计算说明
        _set_cell(ws, r, 2, row_def.calc_note, font=row_font, fill=row_fill,
                  align=Alignment(horizontal="center", vertical="center"))
        # C 数据来源
        _set_cell(ws, r, 3, row_def.data_source, font=row_font, fill=row_fill)
        # D 索引号（空白，待填）
        _set_cell(ws, r, 4, "", font=row_font, fill=row_fill,
                  align=Alignment(horizontal="center", vertical="center"))

        # E 未审数 / F 审计调整 / G 审定数 / H 上期数
        # 所有行统一：E 留空待填，F 留空，G=E+F（同行公式），H 留空
        # 小计行的计算逻辑在 B 列（计算说明）描述，用户填完数据后自己加公式
        # 这样用户可自由增减行，不会破坏任何公式
        _set_cell(ws, r, 5, None, font=data_font_num, fill=row_fill, fmt=ACCOUNTING_NUMBER_FORMAT)
        _set_cell(ws, r, 6, None, font=data_font_num, fill=row_fill, fmt=ACCOUNTING_NUMBER_FORMAT)
        _set_cell(ws, r, 7, f"=E{r}+F{r}", font=data_font_num, fill=verified_fill, fmt=ACCOUNTING_NUMBER_FORMAT)
        _set_cell(ws, r, 8, None, font=data_font_num, fill=row_fill, fmt=ACCOUNTING_NUMBER_FORMAT)

        ws.row_dimensions[r].height = 18.0

    # R26 审计说明（空白区域）
    ws.cell(row=26, column=1, value="审计说明：").font = note_font
    ws.row_dimensions[26].height = 18.0
    ws.row_dimensions[27].height = 18.0

    # R28 审计结论（空白区域）
    ws.cell(row=28, column=1, value="审计结论：").font = note_font
    ws.row_dimensions[28].height = 18.0
    ws.row_dimensions[29].height = 18.0

    # R30 提示
    ws.cell(row=30, column=1, value="提示：具体包括直接材料、直接人工、制造费用等的发生额和生产成本转出情况").font = Font(name="宋体", size=9, italic=True, color="666666")

    # 列宽（参考模板）
    for col, width in COLUMN_WIDTHS.items():
        ws.column_dimensions[col].width = width

    # ============ 辅助 Sheet ============
    def _write_aux_sheet(name, title, headers):
        ws2 = wb.create_sheet(name)
        ws2.cell(row=1, column=1, value=title).font = Font(name="宋体", size=12, bold=True)
        ws2.cell(row=1, column=1).alignment = Alignment(horizontal="center", vertical="center")
        for c in range(2, len(headers) + 1):
            ws2.cell(row=1, column=c).alignment = Alignment(horizontal="centerContinuous", vertical="center")
        for c, h in enumerate(headers, 1):
            cell = ws2.cell(row=3, column=c, value=h)
            cell.font = Font(name="宋体", size=10, bold=True, color="FFFFFF")
            cell.fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = thin_border
        ws2.row_dimensions[1].height = 25
        ws2.row_dimensions[3].height = 22
        ws2.freeze_panes = "A4"
        # 审计说明空白区
        ws2.cell(row=5, column=1, value="项目人员备注（待填写）").font = Font(name="宋体", size=10, color="666666")
        return ws2

    _write_aux_sheet("成本流转", "成本流转（凭证级确定边）",
                     ["序号", "凭证编号", "借方角色", "贷方角色", "金额", "确定方式", "源文件", "源Sheet", "源行号", "业务说明"])
    _write_aux_sheet("未分配事项", "未分配事项（复合凭证/歧义/借贷不平）",
                     ["序号", "凭证编号", "原因代码", "借方合计", "贷方合计", "差额", "源文件", "源Sheet", "源行号列表", "说明"])
    _write_aux_sheet("凭证追溯", "凭证追溯底稿",
                     ["序号", "源文件", "源Sheet", "源行号", "凭证编号", "借方角色", "贷方角色", "金额", "确定方式", "对方科目"])
    _write_aux_sheet("科目映射", "科目角色映射",
                     ["科目编码", "科目名称", "上级科目", "映射角色", "确认来源", "发生额", "状态"])
    _write_aux_sheet("原始控制总额", "原始控制总额",
                     ["源文件", "期间", "借方合计", "贷方合计", "差额", "行数", "哈希"])

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
