# 输入契约

本文件定义成本倒扎技能的输入要求。agent 在对话中按此契约收集用户输入，写入临时 JSON 配置后调用 CLI。用户不需要直接编辑 JSON。

## 必需输入

| 输入 | 要求 | 缺失行为 |
|------|------|---------|
| 序时账 | 至少包含日期/期间、凭证类型、凭证号、科目编码或名称、借方、贷方 | 停止并要求重新提供 |
| 审计期间 | 可从数据唯一识别，或由用户说明 | 询问用户；不得默认当前年度 |
| 公司/账套范围 | 单一范围可自动确定 | 多范围时必须询问 |
| 成本科目映射 | 可由代码规则唯一识别或由用户确认 | 有歧义时必须确认；不得猜测 |

## 支持的文件格式

- **GBK/GB18030 编码的 TSV**（常以 .xls 为扩展名，实为制表符分隔文本）：自动识别编码，按表头名称取值；
- **真正的 .xlsx**：用 openpyxl 只读模式读取；
- **传统 .xls（OLE 格式）**：用 xlrd 读取。

## 完整倒扎的附加输入

仅在用户要求完整倒扎且资料齐全时提供，否则降级为成本流转分析：

- 产成品/库存商品期初和期末余额；
- 在产品期初和期末余额；
- 完工入库、外购产成品、非销售出库、盘盈盘亏及其他调整；
- 直接材料、直接人工、制造费用投入金额；
- 如需按产品或批次倒扎，还需生产订单、产品编码或可靠的辅助核算字段。

## 临时配置 JSON 格式（agent 生成，用户不编辑）

```json
{
  "input_files": [
    {"path": "C:/path/to/序时账.xlsx", "entity": "公司简称", "ledger": "账套名"}
  ],
  "period_start": "2025-01",
  "period_end": "2025-12",
  "account_role_overrides": {"9999": "WIP"},
  "output_mode": "FLOW_ANALYSIS",
  "reconciliation_inputs": null,
  "template_path": null,
  "template_mapping_path": null,
  "output_path": "C:/path/to/输出.xlsx"
}
```

字段说明：
- `input_files`：至少一个，每个含 path/entity/ledger；
- `period_start`/`period_end`：审计期间；
- `account_role_overrides`：用户确认的歧义科目映射（account_code -> role）；
- `output_mode`：FLOW_ANALYSIS 或 FULL_RECONCILIATION；
- `reconciliation_inputs`：完整倒扎的附加输入（null 则降级）；
- `template_path`/`template_mapping_path`：null 时使用默认模板；
- `output_path`：输出路径，已存在时报错（默认不覆盖）。

## 输出

默认输出 `公司简称_期间_主营业务成本倒扎.xlsx` 或 `公司简称_期间_成本流转分析.xlsx`，包含 8 个 Sheet：

1. 使用说明
2. 数据质量
3. 倒扎汇总
4. 成本流转
5. 未分配事项
6. 凭证追溯
7. 科目映射
8. 原始控制总额

## 禁止行为

- 不得自动填写"已检查""未发现异常""可以确认"等结论；
- 不得替用户决定审计方法、重要性、抽样方法或审计结论；
- 不得用 0 代表"未提供"（用 null）；
- 不得覆盖已有输出文件；
- 不得猜测复合凭证的分配比例。
