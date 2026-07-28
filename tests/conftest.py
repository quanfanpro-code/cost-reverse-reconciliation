"""pytest 配置：注册 --refresh-golden 选项。"""
from __future__ import annotations

import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--refresh-golden",
        action="store_true",
        default=False,
        help="重新生成 golden 工作簿基准文件（仅在显式生成时使用）",
    )
