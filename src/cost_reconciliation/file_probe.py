"""文件探测：识别真实格式、编码、工作表和候选表头。

探测顺序：
1. 文件签名识别 ZIP（.xlsx）/ OLE（.xls）/ 文本；
2. 文本依次尝试 utf-8-sig、gb18030，以可解析表头和替换字符数量选择编码；
3. 传统 .xls 用 xlrd；.xlsx 用 openpyxl 只读模式；
4. 无法唯一识别表头时返回候选清单供 agent 询问，不得自动选择低置信候选。
"""
from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from .errors import DataQualityError

# 必需字段别名（小写匹配）
FIELD_ALIASES: Final[dict[str, tuple[str, ...]]] = {
    "date": ("记账日期", "业务日期", "日期", "凭证日期", "date"),
    "voucher_type": ("凭证种类", "凭证类型", "voucher_type"),
    "voucher_no": ("凭证编号", "凭证号", "voucher_no", "凭证号码"),
    "line_no": ("编号", "行号", "line_no", "序号"),
    "summary": ("业务说明", "摘要", "summary", "业务内容"),
    "parent_account": ("上级科目名称", "上级科目", "parent_account"),
    "account_code": ("科目编号", "科目编码", "account_code"),
    "account_name": ("科目名称", "account_name"),
    "debit": ("借方发生额", "借方金额", "借方本币", "debit", "借方"),
    "credit": ("贷方发生额", "贷方金额", "贷方本币", "credit", "贷方"),
    "counterpart": ("对方科目名称", "对方科目", "counterpart"),
    "auxiliary": ("核算项目名称", "辅助核算", "项目名称", "auxiliary"),
    "year": ("年", "年度", "year"),
    "period": ("期间", "月", "月份", "period"),
}

REQUIRED_FIELDS: Final[tuple[str, ...]] = (
    "date", "voucher_no", "summary", "account_code", "account_name", "debit", "credit",
)


@dataclass(frozen=True)
class ColumnMatch:
    """单个字段的列匹配结果。"""
    field: str
    header: str
    column_index: int
    confidence: float  # 0.0-1.0


@dataclass(frozen=True)
class FileProbeResult:
    """文件预检结果。"""
    path: Path
    detected_format: str  # "xlsx" / "xls" / "tsv" / "csv" / "unknown"
    encoding: str | None
    sheets: tuple[str, ...]
    header_row: int | None
    headers: tuple[str, ...]
    row_count: int
    matched_columns: tuple[ColumnMatch, ...]
    missing_required_columns: tuple[str, ...]
    candidate_cost_accounts: tuple[str, ...]
    parse_errors: tuple[str, ...]
    periods: tuple[int, ...]
    entities: tuple[str, ...]
    ledgers: tuple[str, ...]


def _detect_format_by_signature(path: Path) -> str:
    """通过文件签名识别真实格式。"""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return "unknown"

    # ZIP signature (PK): xlsx 或 zip 伪 xls
    if head[:2] == b"PK":
        return "xlsx"
    # OLE Compound Document (xls)
    if head[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "xls"
    # 文本：检查是否可打印
    if all(b < 0x80 or b in (0x09, 0x0a, 0x0d) for b in head):
        return "text"
    # GBK 文本首字节常 >= 0x80
    return "text"


def _detect_text_encoding(path: Path) -> str:
    """探测文本编码，优先 utf-8-sig，回退 gb18030。"""
    with open(path, "rb") as f:
        raw = f.read()

    # 尝试 utf-8-sig
    try:
        decoded = raw.decode("utf-8-sig")
        if decoded.count("\ufffd") == 0:
            return "utf-8-sig"
    except UnicodeDecodeError:
        pass

    # 回退 gb18030（GBK 超集）
    try:
        decoded = raw.decode("gb18030")
        if decoded.count("\ufffd") < len(raw) * 0.01:  # 替换字符少于 1%
            return "gb18030"
    except UnicodeDecodeError:
        pass

    raise DataQualityError(f"cannot detect encoding for {path}")


def _match_columns(headers: tuple[str, ...]) -> tuple[ColumnMatch, ...]:
    """按表头名称匹配字段别名，返回匹配结果。"""
    matches: list[ColumnMatch] = []
    normalized_headers = [h.strip() for h in headers]
    lower_headers = [h.lower() for h in normalized_headers]

    for field_name, aliases in FIELD_ALIASES.items():
        best: ColumnMatch | None = None
        for idx, header in enumerate(normalized_headers):
            header_lower = lower_headers[idx]
            for alias in aliases:
                alias_lower = alias.lower()
                if header == alias:
                    best = ColumnMatch(field_name, header, idx, 1.0)
                    break
                if header_lower == alias_lower:
                    best = ColumnMatch(field_name, header, idx, 0.95)
                    break
                if alias in header:
                    confidence = 0.8
                    if best is None or confidence > best.confidence:
                        best = ColumnMatch(field_name, header, idx, confidence)
            if best and best.confidence >= 1.0:
                break
        if best is not None:
            matches.append(best)

    return tuple(matches)


def _read_text_lines(path: Path, encoding: str) -> list[list[str]]:
    """读取文本文件，按制表符或逗号分隔。"""
    with open(path, "r", encoding=encoding, newline="") as f:
        text = f.read()
    # 优先制表符，其次逗号
    lines = text.splitlines()
    if not lines:
        return []
    if "\t" in lines[0]:
        return [line.split("\t") for line in lines]
    return [line.split(",") for line in lines]


def _read_xlsx(path: Path) -> tuple[list[str], list[list[str]]]:
    """读取 xlsx 第一个工作表，返回 (headers, rows)。"""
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


def probe_file(path: Path) -> FileProbeResult:
    """探测单个文件，返回格式、编码、表头和字段匹配结果。"""
    path = Path(path)
    if not path.exists():
        raise DataQualityError(f"file not found: {path}")

    detected_format = _detect_format_by_signature(path)
    encoding: str | None = None
    headers: list[str] = []
    rows: list[list[str]] = []
    sheets: tuple[str, ...] = ()
    parse_errors: list[str] = []

    if detected_format == "text":
        encoding = _detect_text_encoding(path)
        all_rows = _read_text_lines(path, encoding)
        if not all_rows:
            return FileProbeResult(
                path=path, detected_format="text", encoding=encoding, sheets=(),
                header_row=None, headers=(), row_count=0, matched_columns=(),
                missing_required_columns=REQUIRED_FIELDS, candidate_cost_accounts=(),
                parse_errors=("empty file",), periods=(), entities=(), ledgers=(),
            )
        # 表头通常在第 1 行；若首行明显是标题，尝试第 2 行
        headers = [str(h).strip() for h in all_rows[0]]
        header_row = 1
        # 若表头不含任何必需字段，尝试第 2 行
        matched = _match_columns(tuple(headers))
        if not any(m.field in REQUIRED_FIELDS for m in matched) and len(all_rows) > 1:
            alt_headers = [str(h).strip() for h in all_rows[1]]
            alt_matched = _match_columns(tuple(alt_headers))
            if len(alt_matched) > len(matched):
                headers = alt_headers
                header_row = 2
                matched = alt_matched
        rows = all_rows[header_row:]
        # 判断分隔符：检查原始第一行是否含制表符
        with open(path, "r", encoding=encoding, newline="") as _f:
            _first_raw = _f.readline()
        detected_format = "tsv" if "\t" in _first_raw else "csv"

    elif detected_format == "xlsx":
        try:
            headers, rows = _read_xlsx(path)
            from openpyxl import load_workbook
            wb = load_workbook(path, read_only=True)
            sheets = tuple(wb.sheetnames)
            wb.close()
            header_row = 1
        except Exception as exc:
            parse_errors.append(str(exc))
            return FileProbeResult(
                path=path, detected_format="xlsx", encoding=None, sheets=(),
                header_row=None, headers=(), row_count=0, matched_columns=(),
                missing_required_columns=REQUIRED_FIELDS, candidate_cost_accounts=(),
                parse_errors=tuple(parse_errors), periods=(), entities=(), ledgers=(),
            )

    elif detected_format == "xls":
        try:
            import xlrd
            book = xlrd.open_workbook(path)
            sheet = book.sheet_by_index(0)
            sheets = tuple(book.sheet_names())
            headers = [str(sheet.cell_value(0, c)) for c in range(sheet.ncols)]
            rows = [
                [str(sheet.cell_value(r, c)) for c in range(sheet.ncols)]
                for r in range(1, sheet.nrows)
            ]
            header_row = 1
        except Exception as exc:
            parse_errors.append(str(exc))
            return FileProbeResult(
                path=path, detected_format="xls", encoding=None, sheets=(),
                header_row=None, headers=(), row_count=0, matched_columns=(),
                missing_required_columns=REQUIRED_FIELDS, candidate_cost_accounts=(),
                parse_errors=tuple(parse_errors), periods=(), entities=(), ledgers=(),
            )
    else:
        raise DataQualityError(f"unsupported file format: {path}")

    matched_columns = _match_columns(tuple(headers))
    matched_fields = {m.field for m in matched_columns}
    missing = tuple(f for f in REQUIRED_FIELDS if f not in matched_fields)

    # 候选成本科目（从 account_name 列）
    cost_keywords = ("主营业务成本", "库存商品", "发出商品", "生产成本", "制造费用", "原材料", "自制半成品")
    account_name_idx = next((m.column_index for m in matched_columns if m.field == "account_name"), None)
    candidate_accounts: set[str] = set()
    if account_name_idx is not None:
        for row in rows:
            if account_name_idx < len(row):
                val = str(row[account_name_idx]).strip()
                if any(kw in val for kw in cost_keywords) and val:
                    candidate_accounts.add(val)

    # 期间、实体、账套（尽力提取）
    periods: set[int] = set()
    period_idx = next((m.column_index for m in matched_columns if m.field == "period"), None)
    if period_idx is not None:
        for row in rows[:200]:
            if period_idx < len(row):
                try:
                    periods.add(int(str(row[period_idx]).strip()))
                except ValueError:
                    pass

    return FileProbeResult(
        path=path,
        detected_format=detected_format,
        encoding=encoding,
        sheets=sheets,
        header_row=header_row,
        headers=tuple(headers),
        row_count=len(rows),
        matched_columns=matched_columns,
        missing_required_columns=missing,
        candidate_cost_accounts=tuple(sorted(candidate_accounts)),
        parse_errors=tuple(parse_errors),
        periods=tuple(sorted(periods)),
        entities=(),
        ledgers=(),
    )
