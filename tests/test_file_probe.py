"""文件探测测试。"""
from __future__ import annotations

from pathlib import Path

from cost_reconciliation.file_probe import probe_file

FIXTURES = Path(__file__).parent / "fixtures"


def test_probe_gbk_tsv_detected_as_tsv():
    result = probe_file(FIXTURES / "simple_flow_gbk.tsv")
    assert result.detected_format in ("tsv", "text")
    assert result.encoding in ("gb18030", "gbk")
    assert result.row_count > 0
    # 必需列应全部识别
    matched_fields = {m.field for m in result.matched_columns}
    for required in ("date", "voucher_no", "account_code", "account_name", "debit", "credit"):
        assert required in matched_fields, f"未识别必需列 {required}"
    assert len(result.missing_required_columns) == 0


def test_probe_utf8_tsv():
    result = probe_file(FIXTURES / "compound_ambiguous_utf8.tsv")
    assert result.encoding == "utf-8-sig"
    assert result.row_count == 3


def test_probe_xlsx_detected():
    result = probe_file(FIXTURES / "repeated_voucher_numbers.xlsx")
    assert result.detected_format == "xlsx"
    assert len(result.sheets) >= 1


def test_candidate_cost_accounts_extracted():
    result = probe_file(FIXTURES / "simple_flow_gbk.tsv")
    accounts = set(result.candidate_cost_accounts)
    assert any("主营业务成本" in a for a in accounts)
    assert any("库存商品" in a for a in accounts)


def test_periods_extracted():
    result = probe_file(FIXTURES / "simple_flow_gbk.tsv")
    assert 1 in result.periods
