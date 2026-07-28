"""模板合同测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from cost_reconciliation.template_contract import (
    REQUIRED_SHEETS,
    REQUIRED_SLOTS,
    SLOT_TO_SHEET,
    TemplateMapping,
    build_default_template,
    load_template_mapping,
    validate_template,
)
from cost_reconciliation.errors import TemplateContractError

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATE = SKILL_ROOT / "assets" / "templates" / "cost-reconciliation-standard-v1.xlsx"
DEFAULT_MAPPING = SKILL_ROOT / "assets" / "templates" / "template-map-standard-v1.yaml"


def test_default_template_contains_all_required_sheets():
    if not DEFAULT_TEMPLATE.exists():
        build_default_template(DEFAULT_TEMPLATE)
    mapping = load_template_mapping(DEFAULT_MAPPING)
    desc = validate_template(DEFAULT_TEMPLATE, mapping)
    for sheet in REQUIRED_SHEETS:
        assert sheet in desc.sheets, f"默认模板缺少 Sheet: {sheet}"


def test_default_template_has_no_real_customer_data():
    """模板内不得出现真实公司、人员、日期、金额和本机路径。"""
    if not DEFAULT_TEMPLATE.exists():
        build_default_template(DEFAULT_TEMPLATE)
    from openpyxl import load_workbook
    wb = load_workbook(DEFAULT_TEMPLATE, read_only=True)
    forbidden = ["C:\\\\", "D:\\\\", "Desktop", "27651", "可以确认", "未发现异常", "已检查", "无异常"]
    found_forbidden = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for cell in row:
                if cell and isinstance(cell, str):
                    for kw in forbidden:
                        if kw in cell:
                            found_forbidden.append((ws.title, kw, cell[:50]))
    wb.close()
    assert not found_forbidden, f"模板含禁止内容: {found_forbidden}"


def test_default_template_uses_no_merged_cells():
    """默认模板不得使用合并单元格。"""
    if not DEFAULT_TEMPLATE.exists():
        build_default_template(DEFAULT_TEMPLATE)
    from openpyxl import load_workbook
    wb = load_workbook(DEFAULT_TEMPLATE)
    for ws in wb.worksheets:
        assert len(ws.merged_cells.ranges) == 0, f"Sheet {ws.title} 含合并单元格"
    wb.close()


def test_load_mapping_yaml():
    mapping = load_template_mapping(DEFAULT_MAPPING)
    for slot in REQUIRED_SLOTS:
        assert slot in mapping.slots
    assert mapping.slots["flow_table"] == "成本流转"
    assert mapping.slots["source_trace_table"] == "凭证追溯"


def test_user_template_missing_required_slot_raises():
    """用户模板缺 flow_table 或 source_trace_table 时应精确报错。"""
    from openpyxl import Workbook
    import tempfile
    # 构造一个只含部分 Sheet 的用户模板
    wb = Workbook()
    wb.remove(wb.active)
    wb.create_sheet("使用说明")
    wb.create_sheet("数据质量")
    # 缺"成本流转"和"凭证追溯"
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
        path = Path(f.name)
    wb.save(path)
    wb.close()
    try:
        mapping = TemplateMapping(slots={
            "instruction_sheet": "使用说明",
            "data_quality_sheet": "数据质量",
            # 故意缺少 flow_table 和 source_trace_table
        })
        with pytest.raises(TemplateContractError, match="缺少必需 Sheet"):
            validate_template(path, mapping)
    finally:
        path.unlink()
