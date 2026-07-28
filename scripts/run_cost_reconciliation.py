"""运行成本倒扎的入口脚本。

用法:
  python scripts/run_cost_reconciliation.py inspect <文件>... [--json]
  python scripts/run_cost_reconciliation.py run <配置.json> [--json]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from cost_reconciliation.cli import main

if __name__ == "__main__":
    sys.exit(main())
