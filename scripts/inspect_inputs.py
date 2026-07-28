"""只读预检脚本：识别输入文件并输出 JSON。

退出码：
- 0: 可继续
- 2: 需用户补充
- 1: 文件错误
"""
from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

from cost_reconciliation.intake import inspect_inputs


def _probe_to_dict(p) -> dict:
    return {
        "path": str(p.path),
        "detected_format": p.detected_format,
        "encoding": p.encoding,
        "sheets": list(p.sheets),
        "header_row": p.header_row,
        "headers": list(p.headers),
        "row_count": p.row_count,
        "matched_columns": [
            {"field": m.field, "header": m.header, "column_index": m.column_index, "confidence": m.confidence}
            for m in p.matched_columns
        ],
        "missing_required_columns": list(p.missing_required_columns),
        "candidate_cost_accounts": list(p.candidate_cost_accounts),
        "parse_errors": list(p.parse_errors),
        "periods": list(p.periods),
        "entities": list(p.entities),
        "ledgers": list(p.ledgers),
    }


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    paths = [Path(a) for a in argv if not a.startswith("--")]

    if not paths:
        print("用法: python inspect_inputs.py <文件路径>... [--json]", file=sys.stderr)
        return 1

    try:
        report = inspect_inputs(paths)
    except Exception as exc:
        if as_json:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        else:
            print(f"错误: {exc}", file=sys.stderr)
        return 1

    exit_code = 0
    if report.files_missing_required or report.questions:
        exit_code = 2

    if as_json:
        payload = {
            "files": [_probe_to_dict(f) for f in report.files],
            "total_rows": report.total_rows,
            "all_periods": list(report.all_periods),
            "all_entities": list(report.all_entities),
            "all_ledgers": list(report.all_ledgers),
            "candidate_cost_accounts": list(report.candidate_cost_accounts),
            "files_missing_required": [str(p) for p in report.files_missing_required],
            "questions": list(report.questions),
            "exit_code": exit_code,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for f in report.files:
            print(f"文件: {f.path.name}")
            print(f"  格式: {f.detected_format} | 编码: {f.encoding} | 行数: {f.row_count}")
            print(f"  期间: {f.periods} | 候选成本科目数: {len(f.candidate_cost_accounts)}")
            if f.missing_required_columns:
                print(f"  ⚠️ 缺失列: {', '.join(f.missing_required_columns)}")
        if report.questions:
            print("\n待确认问题:")
            for q in report.questions:
                print(f"  - {q}")

    return exit_code


if __name__ == "__main__":
    sys.exit(main())
