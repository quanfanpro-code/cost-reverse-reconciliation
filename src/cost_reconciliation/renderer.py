"""工作簿渲染器：可追溯、原子写入、零合并单元格。

特性：
- 原子写入：NamedTemporaryFile → 保存 → 语义检查 → os.replace；失败删临时文件，原文件不变；
- 输出已存在时抛 InputContractError，建议新文件名；
- 公式注入防护：=HYPERLINK、+CMD、-1+2、@SUM 等作为纯文本写入；
- 零合并单元格：横向用跨列居中（centerContinuous），纵向用独立行；
- 人工结论区域标题为"项目人员备注（待填写）"，默认空白；
- 每个金额均可追溯到源文件/Sheet/行号。
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Final

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .errors import InputContractError, TemplateContractError
from .models import FlowEdge, ReconciliationInputs, ReconciliationResult, RunResult, UnresolvedVoucher
from .reconciliation_table import (
    RECONCILIATION_TABLE_ROWS, TABLE_HEADERS, COLUMN_WIDTHS,
    ACCOUNTING_NUMBER_FORMAT, DATA_START_ROW,
)
from .template_contract import TemplateDescriptor

# 公式注入危险前缀
FORMULA_PREFIXES: Final[tuple[str, ...]] = ("=", "+", "-", "@")
# 白名单公式（程序自己生成的，允许以 = 开头）
ALLOWED_FORMULAS: Final[tuple[str, ...]] = ("=SUM(", "=ROUND(", "=IF(")

TITLE_FONT = Font(name="宋体", size=14, bold=True, color="1F4E79")
HEADER_FONT = Font(name="宋体", size=10, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
DATA_FONT = Font(name="宋体", size=10)
NOTE_FONT = Font(name="宋体", size=9, italic=True, color="666666")
TOTAL_FILL = PatternFill(start_color="D6E4F0", end_color="D6E4F0", fill_type="solid")
THIN_BORDER = Border(
    left=Side(style="thin", color="B4C6E7"),
    right=Side(style="thin", color="B4C6E7"),
    top=Side(style="thin", color="B4C6E7"),
    bottom=Side(style="thin", color="B4C6E7"),
)

MONEY_FMT = "#,##0.00"


def _safe_text(value: object) -> object:
    """防公式注入：危险前缀的字符串转纯文本。

    =HYPERLINK、+CMD、-1+2、@SUM 等必须作为纯文本写入。
    允许程序自己生成的单元格引用公式（如 =E5+F5）和白名单公式。
    """
    if not isinstance(value, str):
        return value
    stripped = value.lstrip()
    if not stripped:
        return value
    if stripped[0] in FORMULA_PREFIXES:
        # 允许白名单公式
        upper = stripped.upper()
        if stripped[0] == "=" and any(upper.startswith(af.upper()) for af in ALLOWED_FORMULAS):
            return value
        # 允许单元格引用公式（如 =E5+F5-G8），不转义
        import re
        if stripped[0] == "=" and re.match(r'^=[A-Z]+\d+([+\-*/][A-Z]+\d+)*$', stripped):
            return value
        # 其他危险前缀转纯文本
        return "'" + value
    return value


def _set_cell(ws, row: int, col: int, value: object, *, font=None, fill=None,
              fmt: str | None = None, align=None, border=True) -> None:
    """写入单元格并应用样式。值经过公式注入防护。"""
    cell = ws.cell(row=row, column=col, value=_safe_text(value))
    if font:
        cell.font = font
    else:
        cell.font = DATA_FONT
    if fill:
        cell.fill = fill
    if fmt:
        cell.number_format = fmt
    if align:
        cell.alignment = align
    else:
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    if border:
        cell.border = THIN_BORDER


def _write_title(ws, title: str, col_span: int = 10) -> None:
    """写标题，跨列居中（不用合并单元格）。"""
    ws.cell(row=1, column=1, value=title).font = TITLE_FONT
    ws.cell(row=1, column=1).alignment = Alignment(horizontal="center", vertical="center")
    # 跨列居中：B 到 col_span 设 centerContinuous
    for c in range(2, col_span + 1):
        ws.cell(row=1, column=c).alignment = Alignment(horizontal="centerContinuous", vertical="center")
    ws.row_dimensions[1].height = 28


def _write_header_row(ws, row: int, headers: list[str]) -> None:
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row=row, column=c, value=h)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = THIN_BORDER
    ws.row_dimensions[row].height = 22


def _write_note_area(ws, start_row: int) -> int:
    """在指定行写入"项目人员备注（待填写）"空白区域，返回下一可用行。"""
    ws.cell(row=start_row, column=1, value="项目人员备注（待填写）").font = Font(name="宋体", size=10, bold=True, color="666666")
    return start_row + 3  # 留两行空白


@dataclass
class RendererInput:
    """渲染器输入，聚合所有需要写入工作簿的数据。"""
    run_result: RunResult
    reconciliation: ReconciliationResult
    account_mapping_rows: tuple[tuple[str, str, str, str, str, Decimal, str], ...]
    control_totals: tuple[tuple[str, str, Decimal, Decimal, Decimal, int, str], ...]
    data_quality_rows: tuple[tuple[str, str, str], ...]
    balances: ReconciliationInputs | None = None
    # 明细展开数据：行标识 -> ((明细名称, 金额), ...)
    # 用于在指定行后插入明细行（增行），该行公式改成引用明细行合计
    row_details: dict[str, tuple[tuple[str, Decimal], ...]] = field(default_factory=dict)
    company: str = ""
    period_desc: str = ""


def render_workbook(
    data: RendererInput,
    template: TemplateDescriptor | None,
    output_path: Path,
) -> Path:
    """渲染工作簿并原子写入。

    Args:
        data: 渲染输入数据。
        template: 模板描述符。None 时使用默认布局。
        output_path: 输出路径。

    Returns:
        实际输出路径。

    Raises:
        InputContractError: 输出已存在。
    """
    output_path = Path(output_path)
    if output_path.exists():
        raise InputContractError(
            f"输出文件已存在：{output_path}。请使用新文件名，本技能默认不覆盖已有文件。"
        )

    wb = _build_workbook(data, template)

    # 原子写入：先写临时文件，验证后再 os.replace
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_path = tempfile.mkstemp(
        suffix=".xlsx", prefix=".tmp-", dir=str(output_path.parent)
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_path)

    try:
        wb.save(tmp_path)
        # 验证临时文件可被重新打开
        _verify_workbook(tmp_path)
        os.replace(tmp_path, output_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise

    return output_path


def _build_workbook(data: RendererInput, template: TemplateDescriptor | None) -> Workbook:
    """构建工作簿：主表（参考模板格式）+ 辅助 Sheet。

    主表"主营业务成本倒轧表"按 assets/templates/参考模板-主营业务成本倒轧表.xlsx 格式：
    - R1 标题 | R2-R3 信息行 | R4 表头 | R5-R25 倒轧公式 | R26-R29 审计说明/结论 | R30 提示
    - E 未审数从 balances 填充，F 审计调整留空，G=E+F 公式，H 上期数留空
    - 零合并单元格（标题跨列居中，信息行独立单元格）
    """
    wb = Workbook()
    wb.remove(wb.active)

    rr = data.run_result
    balances = data.balances

    # 主表样式（还原参考模板）
    title_font = Font(name="Times New Roman", size=16, bold=True)
    header_font = Font(name="宋体", size=10)
    header_fill = PatternFill(start_color="D9E2F3", end_color="D9E2F3", fill_type="solid")
    data_font_text = Font(name="宋体", size=10)
    data_font_num = Font(name="Arial Narrow", size=10)
    subtotal_font = Font(name="宋体", size=10, bold=True)
    subtotal_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    verified_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
    info_font = Font(name="Arial Narrow", size=10)
    note_font = Font(name="宋体", size=10, bold=True)
    thin = Border(left=Side(style="thin"), right=Side(style="thin"),
                  top=Side(style="thin"), bottom=Side(style="thin"))

    def sc(ws, r, c, v, font=None, fill=None, fmt=None, align=None):
        cell = ws.cell(row=r, column=c, value=_safe_text(v))
        cell.font = font or data_font_text
        if fill:
            cell.fill = fill
        if fmt:
            cell.number_format = fmt
        cell.alignment = align or Alignment(vertical="center")
        cell.border = thin

    # ============ Sheet 1: 主营业务成本倒轧表（主表，参考模板格式）============
    ws = wb.create_sheet("主营业务成本倒轧表")

    # R1 标题（跨列居中 A-H，不用合并单元格）
    ws.cell(row=1, column=1, value="主营业务成本倒轧表").font = title_font
    ws.cell(row=1, column=1).alignment = Alignment(horizontal="center", vertical="center")
    for c in range(2, 9):
        ws.cell(row=1, column=c).alignment = Alignment(horizontal="centerContinuous", vertical="center")
    ws.row_dimensions[1].height = 25.5

    # R2 信息行（独立单元格，不合并）
    sc(ws, 2, 1, f"被审计单位：{data.company}", font=info_font)
    sc(ws, 2, 3, "编制人：", font=info_font)
    sc(ws, 2, 5, "日期：", font=info_font)
    sc(ws, 2, 7, "索引号：", font=info_font)
    ws.row_dimensions[2].height = 15.0

    # R3 信息行
    sc(ws, 3, 1, f"财务报表截止日/期间：{data.period_desc}", font=info_font)
    sc(ws, 3, 3, "复核人：", font=info_font)
    sc(ws, 3, 5, "日期：", font=info_font)
    sc(ws, 3, 7, "页次：", font=info_font)
    ws.row_dimensions[3].height = 15.0

    # R4 表头
    for c, h in enumerate(TABLE_HEADERS, 1):
        sc(ws, 4, c, h, font=header_font, fill=header_fill,
           align=Alignment(horizontal="center", vertical="center"))
    ws.row_dimensions[4].height = 23.2

    # 主营业务成本金额（从 flow_edges 提取 COGS 借方）
    cogs_amount = sum((e.amount for e in rr.flow_edges if e.debit_role == "COGS"), Decimal("0"))

    # 动态行：根据数据情况过滤行，无数据的可选行跳过
    # 1. 构建 has_data 字典
    has_data: dict[str, bool] = {}
    for row_def in RECONCILIATION_TABLE_ROWS:
        if row_def.row_type in ("subtotal", "total"):
            has_data[row_def.row_id] = True  # 小计/总计始终保留
        elif row_def.row_type == "detail":
            has_data[row_def.row_id] = False  # detail 行默认跳过
        else:  # input
            if row_def.row_type == "total":
                has_data[row_def.row_id] = True
            elif row_def.input_field == "cogs" or row_def.row_id == "cogs":
                has_data[row_def.row_id] = cogs_amount != 0
            elif balances and row_def.input_field:
                val = getattr(balances, row_def.input_field, None)
                has_data[row_def.row_id] = val is not None
            else:
                has_data[row_def.row_id] = False

    # 2. 过滤行
    from .reconciliation_table import filter_rows_by_data, resolve_sum_formula
    display_rows = filter_rows_by_data(RECONCILIATION_TABLE_ROWS, has_data)

    # 3. 构建扩展行列表（含明细行 = 增行）+ 分配行号
    # 用户可在 Excel 里自由增减行，公式不受影响（小计行填值不填跨行公式）
    expanded: list[tuple] = []
    row_id_to_excel: dict[str, int] = {}
    excel_row = DATA_START_ROW

    for row_def in display_rows:
        data_r = excel_row
        row_id_to_excel[row_def.row_id] = data_r
        expanded.append(("data", row_def, data_r))
        excel_row += 1

        # 如果该行有明细数据，插入明细行（增行）
        details = data.row_details.get(row_def.row_id)
        if details:
            for d_label, d_amount in details:
                expanded.append(("detail", d_label, d_amount, excel_row))
                excel_row += 1

    # 4. 预算每行 E 列值（填值不填跨行公式，用户增减行不受影响）
    import re as _re
    e_values: dict[str, Decimal | None] = {}
    for row_def in display_rows:
        if row_def.row_id == "cogs":
            e_values[row_def.row_id] = cogs_amount
        elif balances and row_def.input_field:
            e_values[row_def.row_id] = getattr(balances, row_def.input_field, None)
        else:
            e_values[row_def.row_id] = None
        # 有明细的行：E 值 = 明细合计
        details = data.row_details.get(row_def.row_id)
        if details:
            e_values[row_def.row_id] = sum((d[1] for d in details), Decimal("0"))

    # 算小计/总计行的值（从依赖行 E 值加减）
    for row_def in display_rows:
        if row_def.sum_formula:
            tokens = _re.findall(r'([+-]?)([a-z_]+)', row_def.sum_formula)
            total = Decimal("0")
            has_any = False
            for sign, rid in tokens:
                if rid in e_values and e_values[rid] is not None:
                    has_any = True
                    if sign == "-":
                        total -= e_values[rid]
                    else:
                        total += e_values[rid]
            e_values[row_def.row_id] = total if has_any else None

    # 5. 渲染所有行（数据行 + 明细行）
    # 核心原则：E 列填值（不写跨行公式），G 列 = E+F（同行公式，永远不受增减行影响）
    for item in expanded:
        if item[0] == "detail":
            # 明细行：缩进显示，E=金额，G=E+F（同行）
            _, d_label, d_amount, r = item
            sc(ws, r, 1, f"    其中：{d_label}", font=data_font_text,
               align=Alignment(vertical="center"))
            sc(ws, r, 2, "", align=Alignment(horizontal="center", vertical="center"))
            sc(ws, r, 3, "")
            sc(ws, r, 4, "", align=Alignment(horizontal="center", vertical="center"))
            sc(ws, r, 5, d_amount, font=data_font_num, fmt=ACCOUNTING_NUMBER_FORMAT)
            sc(ws, r, 6, None, font=data_font_num, fmt=ACCOUNTING_NUMBER_FORMAT)
            sc(ws, r, 7, f"=E{r}+F{r}", font=data_font_num, fill=verified_fill, fmt=ACCOUNTING_NUMBER_FORMAT)
            sc(ws, r, 8, None, font=data_font_num, fmt=ACCOUNTING_NUMBER_FORMAT)
            ws.row_dimensions[r].height = 18.0
            continue

        _, row_def, r = item
        is_sub = row_def.row_type in ("subtotal", "total")
        rf = subtotal_font if is_sub else data_font_text
        rfill = subtotal_fill if is_sub else None

        sc(ws, r, 1, row_def.label, font=rf, fill=rfill)
        # B 列保留计算说明（如 ⑹=⑴+⑵+⑶-⑷-⑸），方便用户手动加公式
        sc(ws, r, 2, row_def.calc_note, font=rf, fill=rfill,
           align=Alignment(horizontal="center", vertical="center"))
        sc(ws, r, 3, row_def.data_source, font=rf, fill=rfill)
        sc(ws, r, 4, "", font=rf, fill=rfill,
           align=Alignment(horizontal="center", vertical="center"))

        # E 列填预算好的值（不写跨行公式，用户增减行不受影响）
        e_val = e_values.get(row_def.row_id)
        sc(ws, r, 5, e_val, font=data_font_num, fill=rfill, fmt=ACCOUNTING_NUMBER_FORMAT)
        # F 列审计调整留空
        sc(ws, r, 6, None, font=data_font_num, fill=rfill, fmt=ACCOUNTING_NUMBER_FORMAT)
        # G 列审定数 = E+F（同行公式，永远正确，不受增减行影响）
        sc(ws, r, 7, f"=E{r}+F{r}", font=data_font_num, fill=verified_fill, fmt=ACCOUNTING_NUMBER_FORMAT)
        # H 列上期数留空
        sc(ws, r, 8, None, font=data_font_num, fill=rfill, fmt=ACCOUNTING_NUMBER_FORMAT)

        ws.row_dimensions[r].height = 18.0

    # 审计说明/结论区域（紧跟所有行之后）
    audit_note_row = excel_row + 1
    ws.cell(row=audit_note_row, column=1, value="审计说明：").font = note_font
    ws.row_dimensions[audit_note_row].height = 18.0
    ws.row_dimensions[audit_note_row + 1].height = 18.0
    ws.cell(row=audit_note_row + 2, column=1, value="审计结论：").font = note_font
    ws.row_dimensions[audit_note_row + 2].height = 18.0
    ws.row_dimensions[audit_note_row + 3].height = 18.0
    ws.cell(row=audit_note_row + 4, column=1, value="提示：具体包括直接材料、直接人工、制造费用等的发生额和生产成本转出情况").font = Font(name="宋体", size=9, italic=True, color="666666")

    # 列宽（参考模板）
    for col, width in COLUMN_WIDTHS.items():
        ws.column_dimensions[col].width = width

    # ============ 辅助 Sheet ============
    # 成本流转
    ws2 = wb.create_sheet("成本流转")
    _write_title(ws2, "成本流转（凭证级确定边）", 10)
    _write_header_row(ws2, 3, ["序号", "凭证编号", "借方角色", "贷方角色", "金额", "确定方式", "源文件", "源Sheet", "源行号", "业务说明"])
    row = 4
    for i, e in enumerate(rr.flow_edges, 1):
        ref = e.source_line_refs[0] if e.source_line_refs else None
        sc(ws2, row, 1, i); sc(ws2, row, 2, e.voucher_key.voucher_no)
        sc(ws2, row, 3, e.debit_role); sc(ws2, row, 4, e.credit_role)
        sc(ws2, row, 5, e.amount, fmt=MONEY_FMT); sc(ws2, row, 6, e.determination)
        sc(ws2, row, 7, str(ref.file.name) if ref else "")
        sc(ws2, row, 8, ref.sheet if ref else "")
        sc(ws2, row, 9, ref.row if ref else "")
        sc(ws2, row, 10, "")
        row += 1
    if rr.flow_edges:
        sc(ws2, row, 4, "合计", font=subtotal_font, fill=TOTAL_FILL)
        sc(ws2, row, 5, sum((e.amount for e in rr.flow_edges), Decimal("0")), fmt=MONEY_FMT, font=subtotal_font, fill=TOTAL_FILL)
    row = _write_note_area(ws2, row + 2)
    ws2.freeze_panes = "A4"

    # 未分配事项
    ws3 = wb.create_sheet("未分配事项")
    _write_title(ws3, "未分配事项（复合凭证/歧义/借贷不平）", 10)
    _write_header_row(ws3, 3, ["序号", "凭证编号", "原因代码", "借方合计", "贷方合计", "差额", "源文件", "源Sheet", "源行号列表", "说明"])
    row = 4
    for i, u in enumerate(rr.unresolved, 1):
        ref = u.line_refs[0] if u.line_refs else None
        sc(ws3, row, 1, i); sc(ws3, row, 2, u.voucher_key.voucher_no)
        sc(ws3, row, 3, u.reason_code)
        sc(ws3, row, 4, u.debit_total, fmt=MONEY_FMT)
        sc(ws3, row, 5, u.credit_total, fmt=MONEY_FMT)
        sc(ws3, row, 6, u.debit_total - u.credit_total, fmt=MONEY_FMT)
        sc(ws3, row, 7, str(ref.file.name) if ref else "")
        sc(ws3, row, 8, ref.sheet if ref else "")
        sc(ws3, row, 9, ", ".join(str(r.row) for r in u.line_refs))
        sc(ws3, row, 10, "")
        row += 1
    row = _write_note_area(ws3, row + 2)
    ws3.freeze_panes = "A4"

    # 凭证追溯
    ws4 = wb.create_sheet("凭证追溯")
    _write_title(ws4, "凭证追溯底稿", 10)
    _write_header_row(ws4, 3, ["序号", "源文件", "源Sheet", "源行号", "凭证编号", "借方角色", "贷方角色", "金额", "确定方式", "对方科目"])
    row = 4
    idx = 1
    for e in rr.flow_edges:
        for ref in e.source_line_refs:
            sc(ws4, row, 1, idx); sc(ws4, row, 2, str(ref.file.name))
            sc(ws4, row, 3, ref.sheet or ""); sc(ws4, row, 4, ref.row)
            sc(ws4, row, 5, e.voucher_key.voucher_no)
            sc(ws4, row, 6, e.debit_role); sc(ws4, row, 7, e.credit_role)
            sc(ws4, row, 8, e.amount, fmt=MONEY_FMT)
            sc(ws4, row, 9, e.determination); sc(ws4, row, 10, "")
            row += 1; idx += 1
    for u in rr.unresolved:
        for ref in u.line_refs:
            sc(ws4, row, 1, idx); sc(ws4, row, 2, str(ref.file.name))
            sc(ws4, row, 3, ref.sheet or ""); sc(ws4, row, 4, ref.row)
            sc(ws4, row, 5, u.voucher_key.voucher_no)
            sc(ws4, row, 6, "未分配"); sc(ws4, row, 7, "未分配")
            sc(ws4, row, 8, "", fmt=MONEY_FMT)
            sc(ws4, row, 9, u.reason_code); sc(ws4, row, 10, "")
            row += 1; idx += 1
    row = _write_note_area(ws4, row + 2)
    ws4.freeze_panes = "A4"

    # 科目映射
    ws5 = wb.create_sheet("科目映射")
    _write_title(ws5, "科目角色映射", 7)
    _write_header_row(ws5, 3, ["科目编码", "科目名称", "上级科目", "映射角色", "确认来源", "发生额", "状态"])
    row = 4
    for code, name, parent, role, source, occ, status in data.account_mapping_rows:
        sc(ws5, row, 1, code); sc(ws5, row, 2, name); sc(ws5, row, 3, parent)
        sc(ws5, row, 4, role or ""); sc(ws5, row, 5, source)
        sc(ws5, row, 6, occ, fmt=MONEY_FMT); sc(ws5, row, 7, status)
        row += 1
    row = _write_note_area(ws5, row + 2)
    ws5.freeze_panes = "A4"

    # 原始控制总额
    ws6 = wb.create_sheet("原始控制总额")
    _write_title(ws6, "原始控制总额", 7)
    _write_header_row(ws6, 3, ["源文件", "期间", "借方合计", "贷方合计", "差额", "行数", "哈希"])
    row = 4
    for f, p, d, cr, diff, rc, h in data.control_totals:
        sc(ws6, row, 1, f); sc(ws6, row, 2, p)
        sc(ws6, row, 3, d, fmt=MONEY_FMT); sc(ws6, row, 4, cr, fmt=MONEY_FMT)
        sc(ws6, row, 5, diff, fmt=MONEY_FMT); sc(ws6, row, 6, rc); sc(ws6, row, 7, h)
        row += 1
    row = _write_note_area(ws6, row + 2)
    ws6.freeze_panes = "A4"

    return wb



def _verify_workbook(path: Path) -> None:
    """验证工作簿可被重新打开且含必需 Sheet。"""
    try:
        wb = load_workbook(path, read_only=True)
    except Exception as exc:
        raise TemplateContractError(f"工作簿验证失败，无法重新打开：{exc}")
    actual = set(wb.sheetnames)
    wb.close()
    from .template_contract import REQUIRED_SHEETS
    missing = [s for s in REQUIRED_SHEETS if s not in actual]
    if missing:
        raise TemplateContractError(f"工作簿缺少必需 Sheet：{', '.join(missing)}")


def extract_workbook_semantics(path: Path) -> dict:
    """提取工作簿语义（仅供测试）：Sheet、表头、关键值、行数。"""
    wb = load_workbook(path, read_only=True, data_only=True)
    semantics: dict = {"sheets": {}}
    for ws in wb.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        headers = [str(c) if c is not None else "" for c in rows[1]] if len(rows) > 1 else []
        semantics["sheets"][ws.title] = {
            "row_count": len(rows),
            "headers": headers,
            "first_data_row": [str(c) if c is not None else "" for c in rows[2]] if len(rows) > 2 else [],
        }
    wb.close()
    return semantics
