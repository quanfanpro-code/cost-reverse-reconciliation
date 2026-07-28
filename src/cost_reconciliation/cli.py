"""agent 内部 CLI。

两个子命令：
- inspect：只读识别文件并输出 JSON；退出码 0=可继续，2=需用户补充，1=文件错误；
- run：读取 agent 生成的临时 JSON 配置并输出结果 JSON；用户不直接编辑配置。

用户不需要提供 JSON。agent 在对话中收集确认后写入临时配置。
"""
from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal

from .account_mapping import resolve_account_roles, suggest_account_roles
from .adapters import load_journal
from .errors import CostReconciliationError, InputContractError
from .flow_engine import build_flow_edges
from .intake import inspect_inputs
from .models import ReconciliationInputs, RunResult
from .reconciliation import build_reconciliation
from .renderer import RendererInput, render_workbook
from .template_contract import (
    REQUIRED_SHEETS,
    TemplateMapping,
    validate_template,
)
from .vouchers import group_vouchers, validate_vouchers


@dataclass(frozen=True)
class InputFileSpec:
    """单个输入文件规格。"""
    path: str
    entity: str = ""
    ledger: str = ""


# 允许的配置字段（未知字段禁止）
_ALLOWED_CONFIG_FIELDS = frozenset({
    "input_files", "period_start", "period_end",
    "account_role_overrides", "output_mode", "reconciliation_inputs",
    "template_path", "template_mapping_path", "output_path",
})
_ALLOWED_FILE_SPEC_FIELDS = frozenset({"path", "entity", "ledger"})
_VALID_OUTPUT_MODES = frozenset({"FLOW_ANALYSIS", "FULL_RECONCILIATION"})


@dataclass(frozen=True)
class RunConfig:
    """run 命令的临时配置（agent 生成，用户不编辑）。

    未知字段禁止。用手动校验替代 Pydantic，减少外部依赖。
    """
    input_files: list[InputFileSpec]
    period_start: str
    period_end: str
    account_role_overrides: dict[str, str]
    output_mode: str
    reconciliation_inputs: dict | None
    template_path: str | None
    template_mapping_path: str | None
    output_path: str


class ConfigError(InputContractError):
    """配置校验错误。"""


def _parse_config(raw: dict) -> RunConfig:
    """解析并严格校验配置 dict，未知字段禁止。"""
    if not isinstance(raw, dict):
        raise ConfigError("配置必须是 JSON 对象")

    unknown = set(raw.keys()) - _ALLOWED_CONFIG_FIELDS
    if unknown:
        raise ConfigError(f"配置含未知字段：{', '.join(sorted(unknown))}")

    # 必需字段
    for required in ("input_files", "period_start", "period_end", "output_path"):
        if required not in raw:
            raise ConfigError(f"配置缺少必需字段：{required}")

    # input_files
    raw_files = raw["input_files"]
    if not isinstance(raw_files, list) or len(raw_files) < 1:
        raise ConfigError("input_files 至少需要一个文件")
    file_specs: list[InputFileSpec] = []
    for i, f in enumerate(raw_files):
        if not isinstance(f, dict):
            raise ConfigError(f"input_files[{i}] 必须是对象")
        funknown = set(f.keys()) - _ALLOWED_FILE_SPEC_FIELDS
        if funknown:
            raise ConfigError(f"input_files[{i}] 含未知字段：{', '.join(sorted(funknown))}")
        if "path" not in f:
            raise ConfigError(f"input_files[{i}] 缺少 path")
        file_specs.append(InputFileSpec(
            path=f["path"],
            entity=f.get("entity", ""),
            ledger=f.get("ledger", ""),
        ))

    # output_mode
    output_mode = raw.get("output_mode", "FLOW_ANALYSIS")
    if output_mode not in _VALID_OUTPUT_MODES:
        raise ConfigError(f"output_mode 必须是 {sorted(_VALID_OUTPUT_MODES)} 之一")

    return RunConfig(
        input_files=file_specs,
        period_start=raw["period_start"],
        period_end=raw["period_end"],
        account_role_overrides=raw.get("account_role_overrides", {}),
        output_mode=output_mode,
        reconciliation_inputs=raw.get("reconciliation_inputs"),
        template_path=raw.get("template_path"),
        template_mapping_path=raw.get("template_mapping_path"),
        output_path=raw["output_path"],
    )


def cmd_inspect(argv: list[str]) -> int:
    """inspect 子命令：只读预检。"""
    as_json = "--json" in argv
    paths = [Path(a) for a in argv if not a.startswith("--")]

    if not paths:
        print("用法: inspect <文件路径>... [--json]", file=sys.stderr)
        return 1

    try:
        report = inspect_inputs(paths)
    except CostReconciliationError as exc:
        _emit_error(str(exc), as_json)
        return 1
    except Exception as exc:
        print(f"意外错误：{exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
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
            print(f"文件: {f.path.name} | 格式: {f.detected_format} | 行数: {f.row_count}")
        if report.questions:
            print("\n待确认:")
            for q in report.questions:
                print(f"  - {q}")

    return exit_code


def _probe_to_dict(p) -> dict:
    return {
        "path": str(p.path),
        "detected_format": p.detected_format,
        "encoding": p.encoding,
        "row_count": p.row_count,
        "matched_columns": [{"field": m.field, "header": m.header} for m in p.matched_columns],
        "missing_required_columns": list(p.missing_required_columns),
        "candidate_cost_accounts": list(p.candidate_cost_accounts),
        "periods": list(p.periods),
    }


def _emit_error(msg: str, as_json: bool) -> None:
    if as_json:
        print(json.dumps({"error": msg}, ensure_ascii=False))
    else:
        print(f"错误: {msg}", file=sys.stderr)


def _decimal_or_none(v) -> Decimal | None:
    if v is None:
        return None
    return Decimal(str(v))


def cmd_run(config_path: str, as_json: bool) -> int:
    """run 子命令：读配置并生成工作簿。"""
    config_path = Path(config_path)
    if not config_path.exists():
        _emit_error(f"配置文件不存在：{config_path}", as_json)
        return 1

    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
        config = _parse_config(raw)
    except ConfigError as exc:
        _emit_error(f"配置校验失败：{exc}", as_json)
        return 1
    except json.JSONDecodeError as exc:
        _emit_error(f"配置 JSON 解析失败：{exc}", as_json)
        return 1

    try:
        # 加载所有输入文件
        all_lines = []
        for spec in config.input_files:
            lines = load_journal(
                Path(spec.path), entity=spec.entity, ledger=spec.ledger
            )
            all_lines.extend(lines)

        # 科目映射
        suggestions = suggest_account_roles(all_lines)
        overrides = {k: v for k, v in config.account_role_overrides.items()}
        role_map = resolve_account_roles(suggestions, overrides)

        # 凭证分组和校验
        groups = group_vouchers(all_lines)
        validation = validate_vouchers(groups)

        # 流转引擎
        flow_result = build_flow_edges(groups, role_map)

        # 倒扎勾稽
        balances = None
        if config.reconciliation_inputs:
            ri = config.reconciliation_inputs
            balances = ReconciliationInputs(
                finished_goods_open=_decimal_or_none(ri.get("finished_goods_open")),
                finished_goods_close=_decimal_or_none(ri.get("finished_goods_close")),
                wip_open=_decimal_or_none(ri.get("wip_open")),
                wip_close=_decimal_or_none(ri.get("wip_close")),
                completion_input=_decimal_or_none(ri.get("completion_input")),
                purchased_goods=_decimal_or_none(ri.get("purchased_goods")),
                other_increase=_decimal_or_none(ri.get("other_increase")),
                non_sales_issue=_decimal_or_none(ri.get("non_sales_issue")),
                other_decrease=_decimal_or_none(ri.get("other_decrease")),
                direct_material=_decimal_or_none(ri.get("direct_material")),
                direct_labor=_decimal_or_none(ri.get("direct_labor")),
                overhead_applied=_decimal_or_none(ri.get("overhead_applied")),
                other_input=_decimal_or_none(ri.get("other_input")),
                non_completion_transfer=_decimal_or_none(ri.get("non_completion_transfer")),
            )
        recon = build_reconciliation(flow_result, balances)

        # 模板
        template = None
        if config.template_path:
            mapping = TemplateMapping()
            if config.template_mapping_path:
                from .template_contract import load_template_mapping
                mapping = load_template_mapping(Path(config.template_mapping_path))
            template = validate_template(Path(config.template_path), mapping)

        # 渲染
        warnings: list[str] = []
        if validation.unbalanced:
            warnings.append(f"存在 {len(validation.unbalanced)} 张借贷不平凭证")
        if validation.duplicate_candidates:
            warnings.append(f"存在 {len(validation.duplicate_candidates)} 组重复行候选")
        if validation.zero_amount_lines:
            warnings.append(f"存在 {validation.zero_amount_lines} 行零金额记录")

        account_mapping_rows = tuple(
            (s.account_code, s.account_name, s.parent_account,
             s.suggested_role or overrides.get(s.account_code, ""),
             "代码映射" if s.status == "UNIQUE" and s.suggested_role else "用户确认",
             s.occurrence, s.status)
            for s in suggestions
        )

        # 控制总额
        from collections import defaultdict
        by_file: dict[str, dict] = defaultdict(lambda: {"debit": Decimal("0"), "credit": Decimal("0"), "rows": 0})
        for line in all_lines:
            key = str(line.source.file.name)
            by_file[key]["debit"] += line.debit
            by_file[key]["credit"] += line.credit
            by_file[key]["rows"] += 1
        control_totals = tuple(
            (fname, config.period_start, info["debit"], info["credit"],
             info["debit"] - info["credit"], info["rows"],
             hashlib.md5(f"{fname}{info['debit']}{info['credit']}".encode()).hexdigest()[:8])
            for fname, info in sorted(by_file.items())
        )

        data_quality_rows = tuple([
            ("输入文件数", str(len(config.input_files)), ""),
            ("序时账行数", str(len(all_lines)), ""),
            ("凭证数", str(len(groups)), ""),
            ("确定流转边数", str(len(flow_result.edges)), ""),
            ("未分配凭证数", str(len(flow_result.unresolved)), ""),
            ("借贷不平凭证数", str(len(validation.unbalanced)), ""),
            ("重复行候选组数", str(len(validation.duplicate_candidates)), ""),
            ("输出模式", recon.mode, "完整倒扎" if recon.mode == "FULL_RECONCILIATION" else "成本流转分析"),
        ])

        run_result = RunResult(
            mode=recon.mode,
            output_path=Path(config.output_path),
            flow_edges=flow_result.edges,
            unresolved=flow_result.unresolved,
            warnings=tuple(warnings),
        )

        # 提取制造费用明细科目（用于主表增行展开）
        from collections import defaultdict as _dd
        _oh_agg = _dd(lambda: {"name": "", "amount": Decimal("0")})
        for line in all_lines:
            code = line.account_code.strip()
            # 制造费用明细：5101 开头且有下级明细科目（长度>4）
            if code.startswith("5101") and len(code) > 4 and line.debit > 0:
                _oh_agg[code]["name"] = line.account_name
                _oh_agg[code]["amount"] += line.debit
        row_details: dict[str, tuple] = {}
        if _oh_agg:
            row_details["overhead"] = tuple(
                (info["name"], info["amount"]) for _, info in sorted(_oh_agg.items())
            )

        renderer_input = RendererInput(
            run_result=run_result,
            reconciliation=recon,
            account_mapping_rows=account_mapping_rows,
            control_totals=control_totals,
            data_quality_rows=data_quality_rows,
            balances=balances,
            row_details=row_details,
            company=config.input_files[0].entity if config.input_files else "",
            period_desc=f"{config.period_start} 至 {config.period_end}",
        )

        output_path = render_workbook(renderer_input, template, Path(config.output_path))

        result_payload = {
            "mode": recon.mode,
            "output_path": str(output_path),
            "warnings": list(warnings),
            "control_totals": [
                {"file": f, "debit": str(d), "credit": str(c), "diff": str(diff)}
                for f, _, d, c, diff, _, _ in control_totals
            ],
            "flow_edges_count": len(flow_result.edges),
            "unresolved_count": len(flow_result.unresolved),
        }
        if recon.mode == "FULL_RECONCILIATION":
            result_payload["sales_cost_difference"] = str(recon.sales_cost_difference)
            result_payload["completion_difference"] = str(recon.completion_difference)
            result_payload["status"] = recon.status

        if as_json:
            print(json.dumps(result_payload, ensure_ascii=False, indent=2))
        else:
            print(f"完成：{output_path}")
            print(f"模式：{recon.mode}")
            print(f"流转边：{len(flow_result.edges)} | 未分配：{len(flow_result.unresolved)}")
        return 0

    except CostReconciliationError as exc:
        _emit_error(str(exc), as_json)
        return 1
    except Exception as exc:
        print(f"意外错误：{exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("用法: python run_cost_reconciliation.py [inspect|run] ...", file=sys.stderr)
        return 1

    subcommand = argv[0]
    rest = argv[1:]

    if subcommand == "inspect":
        return cmd_inspect(rest)
    elif subcommand == "run":
        as_json = "--json" in rest
        config_path = next((a for a in rest if not a.startswith("--")), None)
        if not config_path:
            print("用法: run <配置路径> [--json]", file=sys.stderr)
            return 1
        return cmd_run(config_path, as_json)
    else:
        print(f"未知子命令：{subcommand}（支持 inspect / run）", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
