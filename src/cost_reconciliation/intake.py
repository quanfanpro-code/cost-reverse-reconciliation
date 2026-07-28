"""输入预检聚合：把多个文件的探测结果汇总成 IntakeReport。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .file_probe import FileProbeResult, probe_file


@dataclass(frozen=True)
class IntakeReport:
    """多文件预检汇总。"""
    files: tuple[FileProbeResult, ...]
    total_rows: int
    all_periods: tuple[int, ...]
    all_entities: tuple[str, ...]
    all_ledgers: tuple[str, ...]
    candidate_cost_accounts: tuple[str, ...]
    files_missing_required: tuple[Path, ...]
    questions: tuple[str, ...]  # 需要向用户提问的问题


def inspect_inputs(paths: list[Path]) -> IntakeReport:
    """对多个输入文件执行只读预检，返回汇总报告。"""
    results: list[FileProbeResult] = []
    for p in paths:
        results.append(probe_file(Path(p)))

    periods: set[int] = set()
    entities: set[str] = set()
    ledgers: set[str] = set()
    accounts: set[str] = set()
    missing: list[Path] = []
    total_rows = 0
    questions: list[str] = []

    for r in results:
        periods.update(r.periods)
        entities.update(r.entities)
        ledgers.update(r.ledgers)
        accounts.update(r.candidate_cost_accounts)
        total_rows += r.row_count
        if r.missing_required_columns:
            missing.append(r.path)
            questions.append(
                f"文件 {r.path.name} 缺少必需列：{', '.join(r.missing_required_columns)}，请重新提供包含完整字段的序时账。"
            )

    if len(entities) > 1:
        questions.append(
            f"检测到多个公司主体：{', '.join(entities)}，请确认本次审计范围只处理其中一个。"
        )
    if len(ledgers) > 1:
        questions.append(
            f"检测到多个账套：{', '.join(ledgers)}，请确认本次审计范围只处理其中一个。"
        )

    return IntakeReport(
        files=tuple(results),
        total_rows=total_rows,
        all_periods=tuple(sorted(periods)),
        all_entities=tuple(sorted(entities)),
        all_ledgers=tuple(sorted(ledgers)),
        candidate_cost_accounts=tuple(sorted(accounts)),
        files_missing_required=tuple(missing),
        questions=tuple(questions),
    )
