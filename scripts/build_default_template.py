"""构建默认模板脚本。

用法: python scripts/build_default_template.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# 让 src 可导入
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cost_reconciliation.template_contract import build_default_template

DEFAULT_TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "templates" / "cost-reconciliation-standard-v1.xlsx"


def main() -> int:
    build_default_template(DEFAULT_TEMPLATE)
    print(f"默认模板已生成: {DEFAULT_TEMPLATE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
