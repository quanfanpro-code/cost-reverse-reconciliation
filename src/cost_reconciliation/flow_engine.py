"""流转引擎：构建可唯一确定的成本流转边。

唯一确定规则（仅允许两类自动流转）：
1. SIMPLE_VOUCHER：凭证聚合后恰好一个借方角色、一个贷方角色且金额相等；
2. SOURCE_COUNTERPART：源系统提供可验证的对方行标识或对方科目分配，分配合计与凭证借贷金额一致。

多个借方角色或多个贷方角色且无可靠对方映射时，一律进入 AMBIGUOUS_MULTI_LINE。
禁止按行序、比例或金额大小猜测分配。禁止复合凭证重复计算。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .models import AccountRole, FlowEdge, JournalLine, SourceRef, UnresolvedVoucher, VoucherKey
from .vouchers import group_vouchers


# 目标流转分类（输出层可识别的借贷角色组合）
# key = (debit_role, credit_role)，即记账方向的借方/贷方
TARGET_FLOWS: dict[tuple[AccountRole, AccountRole], str] = {
    ("COGS", "FINISHED_GOODS"): "产成品转主营业务成本",
    ("COGS", "GOODS_IN_TRANSIT"): "发出商品转主营业务成本",
    ("FINISHED_GOODS", "WIP"): "生产成本转产成品（完工入库）",
    ("GOODS_IN_TRANSIT", "WIP"): "生产成本转发出商品",
    ("WIP", "RAW_MATERIAL"): "原材料转生产成本",
    ("WIP", "DIRECT_LABOR"): "直接人工转生产成本",
    ("WIP", "MANUFACTURING_OVERHEAD"): "制造费用转生产成本",
    ("FINISHED_GOODS", "PURCHASED_GOODS"): "外购商品转库存商品",
}


@dataclass(frozen=True)
class FlowBuildResult:
    """流转构建结果。"""
    edges: tuple[FlowEdge, ...]
    unresolved: tuple[UnresolvedVoucher, ...]


def _aggregate_by_role(
    lines: tuple[JournalLine, ...],
    role_map: dict[str, AccountRole],
) -> tuple[
    dict[AccountRole, list[tuple[JournalLine, Decimal]]],  # 借方
    dict[AccountRole, list[tuple[JournalLine, Decimal]]],  # 贷方
]:
    """按角色聚合借方和贷方行。"""
    debit_by_role: dict[AccountRole, list[tuple[JournalLine, Decimal]]] = defaultdict(list)
    credit_by_role: dict[AccountRole, list[tuple[JournalLine, Decimal]]] = defaultdict(list)

    for line in lines:
        role = role_map.get(line.account_code.strip())
        if role is None:
            continue
        if line.debit != 0:
            debit_by_role[role].append((line, line.debit))
        if line.credit != 0:
            credit_by_role[role].append((line, line.credit))

    return debit_by_role, credit_by_role


def build_flow_edges(
    groups: dict[VoucherKey, tuple[JournalLine, ...]],
    role_map: dict[str, AccountRole],
) -> FlowBuildResult:
    """构建成本流转边。

    对每个凭证组：
    1. 按角色聚合借方和贷方；
    2. 若恰好一个借方角色 + 一个贷方角色 + 借贷合计相等 → SIMPLE_VOUCHER；
    3. 否则尝试 SOURCE_COUNTERPART（源系统对方标识）；
    4. 仍无法唯一确定 → AMBIGUOUS_MULTI_LINE。

    100 元复合凭证（借60+借40/贷100）不会生成 200 元，全部进入未分配。
    """
    edges: list[FlowEdge] = []
    unresolved: list[UnresolvedVoucher] = []

    for key, lines in groups.items():
        debit_by_role, credit_by_role = _aggregate_by_role(lines, role_map)

        # 过滤掉未映射角色的行后，计算借贷合计
        debit_roles = set(debit_by_role.keys())
        credit_roles = set(credit_by_role.keys())

        # 只处理成本链相关凭证（至少一方在目标流转中）
        relevant_roles = {r for pair in TARGET_FLOWS for r in pair}
        if not (debit_roles & relevant_roles) and not (credit_roles & relevant_roles):
            continue

        debit_total = sum(amt for role_lines in debit_by_role.values() for _, amt in role_lines)
        credit_total = sum(amt for role_lines in credit_by_role.values() for _, amt in role_lines)

        # 规则 1：SIMPLE_VOUCHER —— 一个借方角色 + 一个贷方角色 + 金额相等
        if len(debit_roles) == 1 and len(credit_roles) == 1:
            d_role = next(iter(debit_roles))
            c_role = next(iter(credit_roles))
            d_amounts = [amt for _, amt in debit_by_role[d_role]]
            c_amounts = [amt for _, amt in credit_by_role[c_role]]
            if sum(d_amounts) == sum(c_amounts):
                source_refs = tuple(
                    line.source for line, _ in debit_by_role[d_role]
                ) + tuple(line.source for line, _ in credit_by_role[c_role])
                edges.append(FlowEdge(
                    voucher_key=key,
                    source_line_refs=source_refs,
                    debit_role=d_role,
                    credit_role=c_role,
                    amount=sum(d_amounts),
                    determination="SIMPLE_VOUCHER",
                ))
                continue

        # 规则 2：SOURCE_COUNTERPART —— 源系统提供可验证的对方行标识
        # 注意：当前 fixture 的 source_counterpart 列是科目名称（提示），
        # 不是行号引用（可验证标识）。科目名称无法唯一对应到凭证内某行，
        # 因此不自动触发 SOURCE_COUNTERPART。复合凭证直接进未分配。
        # SOURCE_COUNTERPART 作为概念保留在 determination 字段，
        # 未来支持行级对方行号标识时再启用自动分配。
        # counterpart_edges = _try_source_counterpart(lines, role_map, key)
        # if counterpart_edges is not None:
        #     edges.extend(counterpart_edges)
        #     continue

        # 规则 3：无法唯一确定 → 未分配
        line_refs = tuple(line.source for line in lines)
        unresolved.append(UnresolvedVoucher(
            voucher_key=key,
            reason_code="AMBIGUOUS_MULTI_LINE",
            debit_total=debit_total,
            credit_total=credit_total,
            line_refs=line_refs,
        ))

    return FlowBuildResult(edges=tuple(edges), unresolved=tuple(unresolved))


def _try_source_counterpart(
    lines: tuple[JournalLine, ...],
    role_map: dict[str, AccountRole],
    key: VoucherKey,
) -> list[FlowEdge] | None:
    """尝试用源系统的对方科目标识构建流转边。

    仅当每行都有 source_counterpart、对方科目在 role_map 中、
    且分配合计与凭证借贷金额一致时才返回。
    """
    edges: list[FlowEdge] = []
    used_credit: dict[str, list[Decimal]] = defaultdict(list)  # account_code -> 已用金额

    for line in lines:
        role = role_map.get(line.account_code.strip())
        if role is None:
            return None  # 有未映射行，无法用此规则

        counterpart_name = line.source_counterpart.strip()
        if not counterpart_name:
            return None  # 缺对方标识

        # 在 role_map 中找对方科目（按名称匹配）
        counterpart_code = _find_account_by_name(counterpart_name, role_map, lines)
        if counterpart_code is None:
            return None

        counterpart_role = role_map[counterpart_code]
        if line.debit != 0:
            edges.append(FlowEdge(
                voucher_key=key,
                source_line_refs=(line.source,),
                debit_role=role,
                credit_role=counterpart_role,
                amount=line.debit,
                determination="SOURCE_COUNTERPART",
            ))
        elif line.credit != 0:
            edges.append(FlowEdge(
                voucher_key=key,
                source_line_refs=(line.source,),
                debit_role=counterpart_role,
                credit_role=role,
                amount=line.credit,
                determination="SOURCE_COUNTERPART",
            ))

    return edges if edges else None


def _find_account_by_name(
    name: str,
    role_map: dict[str, AccountRole],
    lines: tuple[JournalLine, ...],
) -> str | None:
    """在凭证行中按名称查找科目编码。"""
    name = name.strip()
    for line in lines:
        if line.account_code.strip() in role_map:
            full = f"{line.parent_account}/{line.account_name}"
            if name in full or line.account_name in name:
                return line.account_code.strip()
    return None
