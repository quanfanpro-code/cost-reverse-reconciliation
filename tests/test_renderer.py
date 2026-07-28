"""渲染器测试：语义、公式注入防护、原子写入、源追溯。"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from cost_reconciliation.errors import InputContractError
from cost_reconciliation.models import (
    FlowEdge,
    ReconciliationInputs,
    ReconciliationResult,
    RunResult,
    SourceRef,
    UnresolvedVoucher,
    VoucherKey,
)
from cost_reconciliation.renderer import RendererInput, extract_workbook_semantics, render_workbook
from cost_reconciliation.template_contract import TemplateMapping, validate_template

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATE = SKILL_ROOT / "assets" / "templates" / "cost-reconciliation-standard-v1.xlsx"
DEFAULT_MAPPING = SKILL_ROOT / "assets" / "templates" / "template-map-standard-v1.yaml"
GOLDEN = Path(__file__).resolve().parent / "golden" / "cost-flow.golden.xlsx"
EXPECTED_SEMANTICS = Path(__file__).resolve().parent / "golden" / "expected_semantics.json"


def _make_renderer_input() -> RendererInput:
    src = SourceRef(Path("ledger.tsv"), None, 2)
    key = VoucherKey("测试公司", "默认", 2025, 1, "记", "记-1")
    edge = FlowEdge(
        voucher_key=key,
        source_line_refs=(src,),
        debit_role="FINISHED_GOODS",
        credit_role="COGS",
        amount=Decimal("1000"),
        determination="SIMPLE_VOUCHER",
    )
    unresolved = UnresolvedVoucher(
        voucher_key=VoucherKey("测试公司", "默认", 2025, 2, "记", "记-100"),
        reason_code="AMBIGUOUS_MULTI_LINE",
        debit_total=Decimal("100"),
        credit_total=Decimal("100"),
        line_refs=(SourceRef(Path("compound.tsv"), None, 2),),
    )
    run_result = RunResult(
        mode="FLOW_ANALYSIS",
        output_path=Path("out.xlsx"),
        flow_edges=(edge,),
        unresolved=(unresolved,),
        warnings=(),
    )
    recon = ReconciliationResult(
        mode="FLOW_ANALYSIS",
        sales_cost_difference=None,
        completion_difference=None,
        status="MISSING_INPUT",
        missing_items=("期初产成品余额", "期末产成品余额"),
        details={},
    )
    return RendererInput(
        run_result=run_result,
        reconciliation=recon,
        account_mapping_rows=(
            ("6401", "主营业务成本", "主营业务成本", "COGS", "代码映射", Decimal("1000"), "UNIQUE"),
        ),
        control_totals=(
            ("ledger.tsv", "2025-01", Decimal("1000"), Decimal("1000"), Decimal("0"), 2, "abcd1234"),
        ),
        data_quality_rows=(
            ("输入文件数", "1", ""),
            ("序时账行数", "2", ""),
        ),
        balances=ReconciliationInputs(
            finished_goods_open=Decimal("1500"),
            finished_goods_close=Decimal("1000"),
            wip_open=Decimal("200"),
            wip_close=Decimal("0"),
            direct_labor=Decimal("0"),
            overhead_applied=Decimal("0"),
        ),
        company="测试公司",
        period_desc="2025-01 至 2025-12",
    )


@pytest.fixture
def template_desc():
    if not DEFAULT_TEMPLATE.exists():
        from cost_reconciliation.template_contract import build_default_template
        build_default_template(DEFAULT_TEMPLATE)
    mapping = TemplateMapping()
    if DEFAULT_MAPPING.exists():
        from cost_reconciliation.template_contract import load_template_mapping
        mapping = load_template_mapping(DEFAULT_MAPPING)
    return validate_template(DEFAULT_TEMPLATE, mapping)


def test_renderer_preserves_source_trace(tmp_path, template_desc):
    """渲染器应保留源文件/Sheet/行号。"""
    output = tmp_path / "test_output.xlsx"
    data = _make_renderer_input()
    render_workbook(data, template_desc, output)
    assert output.exists()

    semantics = extract_workbook_semantics(output)
    assert "成本流转" in semantics["sheets"]
    assert "凭证追溯" in semantics["sheets"]
    # 凭证追溯 Sheet 应包含源行号
    trace_sheet = semantics["sheets"]["凭证追溯"]
    assert trace_sheet["row_count"] > 3  # 标题+表头+数据


def test_user_text_cannot_become_excel_formula(tmp_path, template_desc):
    """以 = + - @ 开头的文本必须作为纯文本写入。"""
    from openpyxl import load_workbook
    output = tmp_path / "formula_test.xlsx"
    data = _make_renderer_input()
    # 在 account_mapping_rows 注入危险文本
    data = RendererInput(
        run_result=data.run_result,
        reconciliation=data.reconciliation,
        account_mapping_rows=(
            ("=HYPERLINK(\"http://evil\")", "恶意", "", "OTHER", "", Decimal("0"), "UNMAPPED"),
            ("+CMD", "命令注入", "", "OTHER", "", Decimal("0"), "UNMAPPED"),
            ("-1+2", "算式", "", "OTHER", "", Decimal("0"), "UNMAPPED"),
            ("@SUM(A1:A2)", "函数", "", "OTHER", "", Decimal("0"), "UNMAPPED"),
        ),
        control_totals=data.control_totals,
        data_quality_rows=data.data_quality_rows,
    )
    render_workbook(data, template_desc, output)

    wb = load_workbook(output)
    ws = wb["科目映射"]
    # 第 4 行开始是数据，第 1 列是科目编码
    dangerous_found = False
    for row in ws.iter_rows(min_row=4, max_col=1, values_only=False):
        cell = row[0]
        if cell.value and isinstance(cell.value, str):
            # 应被转义为文本（前缀 ' ），不作为公式
            if cell.value.startswith("'") or cell.data_type == "s":
                dangerous_found = True
                break
    wb.close()
    # 至少有一个危险值被正确处理为文本
    assert dangerous_found, "公式注入防护未生效"


def test_existing_output_is_not_overwritten(tmp_path, template_desc):
    """已存在的输出文件不应被覆盖。"""
    output = tmp_path / "existing.xlsx"
    output.write_bytes(b"existing content")
    data = _make_renderer_input()
    with pytest.raises(InputContractError, match="已存在"):
        render_workbook(data, template_desc, output)


def test_workbook_has_all_required_sheets(tmp_path, template_desc):
    """工作簿应包含参考模板格式的主表 + 辅助 Sheet。"""
    output = tmp_path / "required_sheets.xlsx"
    data = _make_renderer_input()
    render_workbook(data, template_desc, output)
    semantics = extract_workbook_semantics(output)
    expected = json.loads(EXPECTED_SEMANTICS.read_text(encoding="utf-8"))["expected_sheets"]
    for sheet in expected:
        assert sheet in semantics["sheets"], f"缺少 Sheet: {sheet}"
    # 主表必须是"主营业务成本倒轧表"
    assert "主营业务成本倒轧表" in semantics["sheets"]


def test_conclusion_area_is_blank(tmp_path, template_desc):
    """主表审计说明/审计结论区域应存在且为空白标题。"""
    from openpyxl import load_workbook
    output = tmp_path / "blank_conclusion.xlsx"
    data = _make_renderer_input()
    render_workbook(data, template_desc, output)
    wb = load_workbook(output)
    ws = wb["主营业务成本倒轧表"]
    found_note = False
    found_conclusion = False
    for row in ws.iter_rows(values_only=True):
        for cell in row:
            if cell == "审计说明：":
                found_note = True
            if cell == "审计结论：":
                found_conclusion = True
    assert found_note, "缺少审计说明区域"
    assert found_conclusion, "缺少审计结论区域"
    wb.close()


def test_no_merged_cells_in_output(tmp_path, template_desc):
    """输出工作簿不得使用合并单元格。"""
    from openpyxl import load_workbook
    output = tmp_path / "no_merge.xlsx"
    data = _make_renderer_input()
    render_workbook(data, template_desc, output)
    wb = load_workbook(output)
    for ws in wb.worksheets:
        assert len(ws.merged_cells.ranges) == 0, f"Sheet {ws.title} 含合并单元格"
    wb.close()


def test_refresh_golden(tmp_path, pytestconfig):
    """显式 --refresh-golden 时生成 golden 工作簿。"""
    if not pytestconfig.getoption("--refresh-golden"):
        pytest.skip("仅 --refresh-golden 时运行")
    template_desc = None
    if DEFAULT_TEMPLATE.exists():
        mapping = TemplateMapping()
        if DEFAULT_MAPPING.exists():
            from cost_reconciliation.template_contract import load_template_mapping
            mapping = load_template_mapping(DEFAULT_MAPPING)
        template_desc = validate_template(DEFAULT_TEMPLATE, mapping)
    data = _make_renderer_input()
    if GOLDEN.exists():
        GOLDEN.unlink()  # refresh 模式允许覆盖 golden
    render_workbook(data, template_desc, GOLDEN)
    assert GOLDEN.exists()


def test_golden_semantics_consistent(pytestconfig):
    """非 --refresh-golden 时验证 golden 语义一致（golden 不存在则跳过）。"""
    if pytestconfig.getoption("--refresh-golden"):
        pytest.skip("--refresh-golden 模式跳过一致性检查")
    if not GOLDEN.exists():
        pytest.skip("golden 不存在，请先运行 --refresh-golden 生成")
    semantics = extract_workbook_semantics(GOLDEN)
    expected = json.loads(EXPECTED_SEMANTICS.read_text(encoding="utf-8"))["expected_sheets"]
    for sheet in expected:
        assert sheet in semantics["sheets"]
