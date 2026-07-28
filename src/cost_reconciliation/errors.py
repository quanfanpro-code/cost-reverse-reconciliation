"""技能异常层级。

调用层禁止只捕获裸 Exception，应针对具体业务异常处理。
所有异常均为可预期业务异常，意外技术错误不应包装成本类异常。
"""
from __future__ import annotations


class CostReconciliationError(Exception):
    """该技能的可预期业务异常基类。"""


class InputContractError(CostReconciliationError):
    """输入契约违反。

    触发场景：
    - 必需列缺失；
    - 审计期间无法识别且用户未补充；
    - 多账套/多公司范围未确认；
    - 科目映射存在歧义未确认即运行完整流程；
    - 输出文件已存在（默认不覆盖）；
    - 用户模板缺少必需槽位且未改用默认模板。
    """


class DataQualityError(CostReconciliationError):
    """数据质量错误。

    触发场景：
    - 金额无法解析且非空值（不得静默归零）；
    - 借贷差额超过容差；
    - 文件编码无法识别；
    - 表头无法唯一识别。
    """


class TemplateContractError(CostReconciliationError):
    """模板契约违反。

    触发场景：
    - 默认模板缺失必需 Sheet 或命名区域；
    - 用户模板 mapping 缺少 flow_table 或 source_trace_table 槽位；
    - 模板内出现真实客户、人员、日期、金额或本机路径。
    """
