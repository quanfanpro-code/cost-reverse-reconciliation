"""包导入与版本导出测试。"""
from __future__ import annotations

import cost_reconciliation


def test_package_exports_version():
    assert cost_reconciliation.__version__ == "2.0.0"


def test_error_hierarchy():
    from cost_reconciliation.errors import (
        CostReconciliationError,
        DataQualityError,
        InputContractError,
        TemplateContractError,
    )

    assert issubclass(InputContractError, CostReconciliationError)
    assert issubclass(DataQualityError, CostReconciliationError)
    assert issubclass(TemplateContractError, CostReconciliationError)
