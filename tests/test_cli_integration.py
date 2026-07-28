"""CLI 端到端集成测试。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
RUN_SCRIPT = SKILL_ROOT / "scripts" / "run_cost_reconciliation.py"
INSPECT_SCRIPT = SKILL_ROOT / "scripts" / "inspect_inputs.py"


def _run_script(script: Path, args: list[str]) -> tuple[int, str, str]:
    """运行脚本，返回 (退出码, stdout, stderr)。"""
    env = {"PYTHONPATH": str(SKILL_ROOT / "src"), "PATH": ""}
    env.update(__import__("os").environ)
    result = subprocess.run(
        [sys.executable, str(script)] + args,
        capture_output=True, text=True, env=env, encoding="utf-8"
    )
    return result.returncode, result.stdout, result.stderr


def test_inspect_exit_code_zero_for_valid_file():
    code, out, err = _run_script(INSPECT_SCRIPT, [str(FIXTURES / "simple_flow_gbk.tsv"), "--json"])
    assert code == 0, f"exit={code}, stderr={err}"
    data = json.loads(out)
    assert data["exit_code"] == 0


def test_inspect_exit_code_two_for_missing_required():
    """缺少必需列时退出码应为 2。"""
    import tempfile
    content = "只有\t两列\t没有\t必需列\n1\t2\t3\t4\n"
    with tempfile.NamedTemporaryFile(mode="w", suffix=".tsv", delete=False, encoding="utf-8") as f:
        f.write(content)
        path = f.name
    try:
        code, out, err = _run_script(INSPECT_SCRIPT, [path, "--json"])
        assert code == 2
    finally:
        Path(path).unlink()


def test_run_generates_workbook(tmp_path):
    """run 命令应生成工作簿并返回 JSON 结果。"""
    # 先确保 fixtures 存在
    if not (FIXTURES / "simple_flow_gbk.tsv").exists():
        _run_script(SKILL_ROOT / "tests" / "build_fixtures.py", [])

    config = {
        "input_files": [
            {"path": str((FIXTURES / "simple_flow_gbk.tsv").resolve()), "entity": "测试制造", "ledger": "默认"}
        ],
        "period_start": "2025-01",
        "period_end": "2025-12",
        "account_role_overrides": {},
        "output_mode": "FLOW_ANALYSIS",
        "reconciliation_inputs": None,
        "template_path": None,
        "template_mapping_path": None,
        "output_path": str(tmp_path / "output.xlsx"),
    }
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    code, out, err = _run_script(RUN_SCRIPT, ["run", str(config_path), "--json"])
    assert code == 0, f"exit={code}, stdout={out}, stderr={err}"
    data = json.loads(out)
    assert data["mode"] == "FLOW_ANALYSIS"
    assert data["flow_edges_count"] == 3
    assert Path(data["output_path"]).exists()


def test_run_rejects_existing_output(tmp_path):
    """输出已存在时应报错。"""
    output = tmp_path / "existing.xlsx"
    output.write_bytes(b"x")
    config = {
        "input_files": [
            {"path": str((FIXTURES / "simple_flow_gbk.tsv").resolve()), "entity": "测试", "ledger": "默认"}
        ],
        "period_start": "2025-01",
        "period_end": "2025-12",
        "account_role_overrides": {},
        "output_mode": "FLOW_ANALYSIS",
        "reconciliation_inputs": None,
        "template_path": None,
        "template_mapping_path": None,
        "output_path": str(output),
    }
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    code, out, err = _run_script(RUN_SCRIPT, ["run", str(config_path), "--json"])
    assert code != 0
    assert "已存在" in out or "已存在" in err


def test_run_config_rejects_unknown_fields(tmp_path):
    """配置含未知字段时应被拒绝。"""
    config = {
        "input_files": [
            {"path": str((FIXTURES / "simple_flow_gbk.tsv").resolve()), "entity": "测试", "ledger": "默认"}
        ],
        "period_start": "2025-01",
        "period_end": "2025-12",
        "output_path": str(tmp_path / "out.xlsx"),
        "unknown_field": "should be rejected",
    }
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")

    code, out, err = _run_script(RUN_SCRIPT, ["run", str(config_path), "--json"])
    assert code != 0
