"""序时账适配器：把不同来源的账务数据加载为统一 JournalLine 列表。

核心原则：按表头名称取值，不按固定列号。列顺序变化不会错读。
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from .amounts import parse_amount
from .errors import DataQualityError, InputContractError
from .file_probe import FIELD_ALIASES, REQUIRED_FIELDS, _detect_format_by_signature, _detect_text_encoding, _match_columns
from .models import JournalLine, SourceRef, VoucherKey


def _build_column_map(headers: list[str]) -> dict[str, int]:
    """从表头构建 field -> column_index 映射。"""
    matches = _match_columns(tuple(headers))
    col_map: dict[str, int] = {}
    for m in matches:
        if m.confidence >= 0.8:  # 只接受高置信匹配
            col_map[m.field] = m.column_index
    return col_map


def _read_rows(path: Path, detected_format: str, encoding: str | None) -> tuple[list[str], list[list[str]]]:
    """根据格式读取表头和数据行。"""
    if detected_format in ("tsv", "csv", "text"):
        assert encoding is not None
        with open(path, "r", encoding=encoding, newline="") as f:
            text = f.read()
        lines = text.splitlines()
        if not lines:
            return [], []
        sep = "\t" if "\t" in lines[0] else ","
        all_rows = [line.split(sep) for line in lines]
        return [str(h).strip() for h in all_rows[0]], all_rows[1:]

    if detected_format == "xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows_iter = ws.iter_rows(values_only=True)
        try:
            headers = [str(c) if c is not None else "" for c in next(rows_iter)]
        except StopIteration:
            wb.close()
            return [], []
        rows = [[str(c) if c is not None else "" for c in row] for row in rows_iter]
        wb.close()
        return headers, rows

    if detected_format == "xls":
        import xlrd
        book = xlrd.open_workbook(path)
        sheet = book.sheet_by_index(0)
        headers = [str(sheet.cell_value(0, c)) for c in range(sheet.ncols)]
        rows = [
            [str(sheet.cell_value(r, c)) for c in range(sheet.ncols)]
            for r in range(1, sheet.nrows)
        ]
        return headers, rows

    raise DataQualityError(f"unsupported format for load_journal: {detected_format}")


def load_journal(
    path: Path,
    column_map: dict[str, str] | None = None,
    *,
    entity: str = "",
    ledger: str = "",
) -> list[JournalLine]:
    """加载序时账，返回统一 JournalLine 列表。

    Args:
        path: 序时账文件路径。
        column_map: 用户确认的字段映射（field -> 实际表头名），用于覆盖自动匹配。
        entity: 实体名称（若文件本身不含）。
        ledger: 账套名称（若文件本身不含）。

    Returns:
        JournalLine 列表。

    Raises:
        InputContractError: 必需列缺失。
        DataQualityError: 金额解析失败或编码无法识别。
    """
    path = Path(path)
    detected_format = _detect_format_by_signature(path)
    if detected_format == "text":
        # 进一步区分 tsv/csv
        encoding = _detect_text_encoding(path)
        with open(path, "rb") as f:
            head = f.readline()
        detected_format = "tsv" if b"\t" in head else "csv"
    else:
        encoding = None

    headers, rows = _read_rows(path, detected_format, encoding)
    if not headers:
        raise InputContractError(f"empty header in {path}")

    # 自动匹配 + 用户覆盖
    auto_map = _build_column_map(headers)
    if column_map:
        # 用户提供的 field -> header_name 映射，转成 field -> index
        header_to_idx = {h.strip(): i for i, h in enumerate(headers)}
        for field, header_name in column_map.items():
            if header_name.strip() in header_to_idx:
                auto_map[field] = header_to_idx[header_name.strip()]

    missing = [f for f in REQUIRED_FIELDS if f not in auto_map]
    if missing:
        raise InputContractError(
            f"{path} 缺少必需列：{', '.join(missing)}。"
            f"识别到的表头：{', '.join(headers)}"
        )

    lines: list[JournalLine] = []
    parse_error_count = 0

    for row_idx, row in enumerate(rows, start=2):  # 第 1 行是表头
        if not any(str(c).strip() for c in row):
            continue

        def _get(field: str) -> str:
            idx = auto_map.get(field)
            if idx is None or idx >= len(row):
                return ""
            return str(row[idx]).strip()

        source = SourceRef(file=path, sheet=None, row=row_idx)

        try:
            debit = parse_amount(_get("debit"), source=source, field="debit")
            credit = parse_amount(_get("credit"), source=source, field="credit")
        except DataQualityError:
            parse_error_count += 1
            if parse_error_count <= 3:
                continue  # 前 3 个错误跳过该行，后续累计
            raise

        date_str = _get("date")
        voucher_no = _get("voucher_no")
        if not voucher_no:
            continue

        # 解析年度和期间
        year_str = _get("year") if "year" in auto_map else ""
        period_str = _get("period") if "period" in auto_map else ""
        fiscal_year = 0
        period = 0
        try:
            fiscal_year = int(year_str) if year_str else 0
        except ValueError:
            pass
        try:
            period = int(period_str) if period_str else 0
        except ValueError:
            # 尝试从日期提取月份
            if date_str and "-" in date_str:
                try:
                    period = int(date_str.split("-")[1])
                    if not fiscal_year:
                        fiscal_year = int(date_str.split("-")[0])
                except (IndexError, ValueError):
                    pass

        voucher_type = _get("voucher_type") if "voucher_type" in auto_map else ""

        voucher_key = VoucherKey(
            entity=entity,
            ledger=ledger,
            fiscal_year=fiscal_year,
            period=period,
            voucher_type=voucher_type,
            voucher_no=voucher_no,
        )

        line = JournalLine(
            source=source,
            voucher_key=voucher_key,
            line_no=_get("line_no") if "line_no" in auto_map else "",
            date=date_str,
            summary=_get("summary"),
            account_code=_get("account_code"),
            account_name=_get("account_name"),
            parent_account=_get("parent_account") if "parent_account" in auto_map else "",
            debit=debit,
            credit=credit,
            auxiliary=_get("auxiliary") if "auxiliary" in auto_map else "",
            source_counterpart=_get("counterpart") if "counterpart" in auto_map else "",
        )
        lines.append(line)

    return lines
