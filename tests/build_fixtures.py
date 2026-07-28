"""生成合成 fixtures（禁止手工放入客户文件）。

可重复覆盖测试目录。运行: python tests/build_fixtures.py
"""
from __future__ import annotations

import sys
from pathlib import Path

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def build_simple_flow_gbk_tsv() -> None:
    """GBK 编码制表符文本伪 .xls，一借一贷简单流转。"""
    content = (
        "年\t月\t记账日期\t凭证种类\t凭证编号\t编号\t业务说明\t上级科目名称\t科目编号\t科目名称\t"
        "借方发生额\t贷方发生额\t对方科目名称\t核算项目名称\n"
        "2025\t1\t2025-01-15\t记\t记-1\t1\t结转销售成本\t主营业务成本\t6401\t主营业务成本\t1000.00\t\t库存商品\t产品A\n"
        "2025\t1\t2025-01-15\t记\t记-1\t2\t结转销售成本\t库存商品\t1405\t库存商品\t\t1000.00\t主营业务成本\t产品A\n"
        "2025\t1\t2025-01-20\t记\t记-2\t1\t完工入库\t库存商品\t1405\t库存商品\t500.00\t\t生产成本\t产品A\n"
        "2025\t1\t2025-01-20\t记\t记-2\t2\t完工入库\t生产成本\t5001\t生产成本\t\t500.00\t库存商品\t产品A\n"
        "2025\t1\t2025-01-25\t记\t记-3\t1\t领用材料\t生产成本\t5001\t生产成本\t300.00\t\t原材料\t产品A\n"
        "2025\t1\t2025-01-25\t记\t记-3\t2\t领用材料\t原材料\t1403\t原材料\t\t300.00\t生产成本\t产品A\n"
    )
    (FIXTURES_DIR / "simple_flow_gbk.tsv").write_bytes(content.encode("gb18030"))


def build_compound_ambiguous_utf8_tsv() -> None:
    """UTF-8 编码，复合凭证（两借一贷），应进入未分配。"""
    content = (
        "年\t月\t记账日期\t凭证种类\t凭证编号\t编号\t业务说明\t上级科目名称\t科目编号\t科目名称\t"
        "借方发生额\t贷方发生额\t对方科目名称\t核算项目名称\n"
        # 记-100: 借主营业务成本60 + 借销售费用40 / 贷库存商品100 —— 复合，无法唯一分配
        "2025\t2\t2025-02-10\t记\t记-100\t1\t结转成本及费用\t主营业务成本\t6401\t主营业务成本\t60.00\t\t库存商品\t产品A\n"
        "2025\t2\t2025-02-10\t记\t记-100\t2\t结转成本及费用\t销售费用\t6601\t销售费用\t40.00\t\t库存商品\t产品A\n"
        "2025\t2\t2025-02-10\t记\t记-100\t3\t结转成本及费用\t库存商品\t1405\t库存商品\t\t100.00\t主营业务成本\t产品A\n"
    )
    (FIXTURES_DIR / "compound_ambiguous_utf8.tsv").write_text(content, encoding="utf-8-sig")


def build_repeated_voucher_numbers_xlsx() -> None:
    """跨月同号凭证，验证 VoucherKey 不串单。"""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "序时账"
    headers = ["年", "月", "记账日期", "凭证种类", "凭证编号", "编号", "业务说明",
               "上级科目名称", "科目编号", "科目名称", "借方发生额", "贷方发生额", "对方科目名称"]
    ws.append(headers)
    # 1月记-1
    ws.append(["2025", "1", "2025-01-05", "记", "记-1", "1", "结转成本", "主营业务成本", "6401", "主营业务成本", "200.00", "", "库存商品"])
    ws.append(["2025", "1", "2025-01-05", "记", "记-1", "2", "结转成本", "库存商品", "1405", "库存商品", "", "200.00", "主营业务成本"])
    # 2月同号记-1（不同期间，不应合并）
    ws.append(["2025", "2", "2025-02-05", "记", "记-1", "1", "结转成本", "主营业务成本", "6401", "主营业务成本", "150.00", "", "库存商品"])
    ws.append(["2025", "2", "2025-02-05", "记", "记-1", "2", "结转成本", "库存商品", "1405", "库存商品", "", "150.00", "主营业务成本"])
    wb.save(FIXTURES_DIR / "repeated_voucher_numbers.xlsx")


def build_malformed_rows_tsv() -> None:
    """包含非法金额和括号负数的边界用例。"""
    content = (
        "年\t月\t记账日期\t凭证种类\t凭证编号\t编号\t业务说明\t上级科目名称\t科目编号\t科目名称\t"
        "借方发生额\t贷方发生额\t对方科目名称\n"
        "2025\t3\t2025-03-01\t记\t记-200\t1\t红字冲销\t库存商品\t1405\t库存商品\t(100.00)\t\t主营业务成本\n"
        "2025\t3\t2025-03-01\t记\t记-200\t2\t红字冲销\t主营业务成本\t6401\t主营业务成本\t\t(100.00)\t库存商品\n"
        "2025\t3\t2025-03-05\t记\t记-201\t1\t错误行\t主营业务成本\t6401\t主营业务成本\tabc\t\t库存商品\n"
    )
    (FIXTURES_DIR / "malformed_rows.tsv").write_text(content, encoding="utf-8-sig")


def build_reconciliation_inputs_xlsx() -> None:
    """完整倒扎附加输入：期初期末存货、在产品、完工入库等。"""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "倒扎输入"
    ws.append(["项目", "金额"])
    ws.append(["期初产成品", "5000.00"])
    ws.append(["期末产成品", "4500.00"])  # 测试用，修改为 4501 验证差异
    ws.append(["期初在产品", "800.00"])
    ws.append(["期末在产品", "700.00"])
    ws.append(["完工入库", "6000.00"])
    ws.append(["外购产成品", "0.00"])
    ws.append(["其他增加", "0.00"])
    ws.append(["非销售转出", "0.00"])
    ws.append(["其他减少", "0.00"])
    ws.append(["直接材料", "3000.00"])
    ws.append(["直接人工", "1500.00"])
    ws.append(["制造费用投入", "1500.00"])
    ws.append(["其他投入", "0.00"])
    ws.append(["非完工转出", "0.00"])
    wb.save(FIXTURES_DIR / "reconciliation_inputs.xlsx")


def build_run_config_json() -> None:
    """CLI run 命令使用的临时配置示例。"""
    import json
    config = {
        "input_files": [
            {"path": str((FIXTURES_DIR / "simple_flow_gbk.tsv").resolve()), "entity": "测试制造有限公司", "ledger": "默认账套"}
        ],
        "period_start": "2025-01",
        "period_end": "2025-12",
        "account_role_overrides": {},
        "output_mode": "FLOW_ANALYSIS",
        "reconciliation_inputs": None,
        "template_path": None,
        "template_mapping_path": None,
        "output_path": str((FIXTURES_DIR / "run_output.xlsx").resolve()),
    }
    (FIXTURES_DIR / "run-config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def main() -> int:
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    build_simple_flow_gbk_tsv()
    build_compound_ambiguous_utf8_tsv()
    build_repeated_voucher_numbers_xlsx()
    build_malformed_rows_tsv()
    build_reconciliation_inputs_xlsx()
    build_run_config_json()
    print(f"fixtures 已生成于 {FIXTURES_DIR}")
    for p in sorted(FIXTURES_DIR.iterdir()):
        print(f"  {p.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
