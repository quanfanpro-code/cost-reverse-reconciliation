"""适配器测试：按表头名称取值，不按固定列号。"""
from __future__ import annotations

from pathlib import Path

from cost_reconciliation.adapters import load_journal

FIXTURES = Path(__file__).parent / "fixtures"


def test_load_gbk_tsv_by_header_name():
    lines = load_journal(FIXTURES / "simple_flow_gbk.tsv", entity="测试公司", ledger="默认账套")
    assert len(lines) == 6
    # 第一行：主营业务成本借方 1000
    first = lines[0]
    assert first.debit > 0
    assert "主营业务成本" in first.account_name or "主营业务成本" in first.parent_account
    assert first.voucher_key.entity == "测试公司"
    assert first.voucher_key.voucher_no == "记-1"
    assert first.voucher_key.period == 1


def test_load_xlsx_by_header_name():
    lines = load_journal(FIXTURES / "repeated_voucher_numbers.xlsx", entity="测试公司", ledger="默认账套")
    assert len(lines) == 4
    # 跨月同号应保留为不同 VoucherKey
    periods = {line.voucher_key.period for line in lines}
    assert periods == {1, 2}


def test_column_order_change_does_not_break():
    """列顺序变化不应错读。"""
    import tempfile, os
    # 原始表头顺序：年 月 记账日期 凭证种类 凭证编号 ...
    # 打乱顺序后仍应正确匹配
    content = (
        "科目名称\t科目编号\t贷方发生额\t借方发生额\t对方科目名称\t业务说明\t凭证编号\t记账日期\t凭证种类\t年\t月\t上级科目名称\t编号\n"
        "主营业务成本\t6401\t\t1000.00\t库存商品\t结转成本\t记-1\t2025-01-15\t记\t2025\t1\t主营业务成本\t1\n"
        "库存商品\t1405\t1000.00\t\t主营业务成本\t结转成本\t记-1\t2025-01-15\t记\t2025\t1\t库存商品\t2\n"
    )
    with tempfile.NamedTemporaryFile(mode="w", suffix=".tsv", delete=False, encoding="utf-8-sig") as f:
        f.write(content)
        path = f.name
    try:
        lines = load_journal(Path(path), entity="测试", ledger="默认")
        assert len(lines) == 2
        assert lines[0].debit > 0
        assert lines[1].credit > 0
        assert "主营业务成本" in lines[0].account_name
        assert "库存商品" in lines[1].account_name
    finally:
        os.unlink(path)
