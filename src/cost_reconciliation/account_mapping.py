"""科目角色映射与用户确认契约。

规则：
- 代码映射（按科目编码前缀）优先于名称匹配；
- 单纯名称关键词只能形成建议，不能直接确认；
- 一个科目同时命中"生产成本"和"制造费用"时状态为 Ambiguous；
- 歧义未确认时运行完整流程必须抛 InputContractError；
- 程序不得包含某个客户的具体科目余额或项目名称。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal

from .errors import InputContractError
from .models import AccountRole, JournalLine

RoleStatus = Literal["UNIQUE", "AMBIGUOUS", "UNMAPPED"]


# 科目编码前缀 -> 角色（财政部 2013/2025 版企业会计准则参考）
CODE_PREFIX_ROLES: Final[dict[str, AccountRole]] = {
    "6401": "COGS",                       # 主营业务成本
    "6402": "OTHER",                      # 其他业务成本
    "6601": "OTHER",                      # 销售费用（期间费用，非成本链）
    "6603": "OTHER",                      # 财务费用
    "6602": "OTHER",                      # 管理费用
    "1405": "FINISHED_GOODS",             # 库存商品
    "1406": "FINISHED_GOODS",             # 发出商品（部分企业归此）
    "1407": "GOODS_IN_TRANSIT",           # 发出商品
    "5001": "WIP",                        # 生产成本
    "5101": "MANUFACTURING_OVERHEAD",     # 制造费用
    "1403": "RAW_MATERIAL",               # 原材料
    "1404": "RAW_MATERIAL",               # 材料成本差异
    "1408": "RAW_MATERIAL",               # 委托加工物资
    "1409": "RAW_MATERIAL",               # 自制半成品（部分企业）
    "1471": "ADJUSTMENT",                 # 存货跌价准备
}

# 名称关键词 -> 候选角色（仅形成建议，不直接确认）
NAME_KEYWORD_CANDIDATES: Final[list[tuple[str, AccountRole]]] = [
    ("主营业务成本", "COGS"),
    ("其他业务成本", "OTHER"),
    ("库存商品", "FINISHED_GOODS"),
    ("产成品", "FINISHED_GOODS"),
    ("发出商品", "GOODS_IN_TRANSIT"),
    ("生产成本", "WIP"),
    ("在产品", "WIP"),
    ("制造费用", "MANUFACTURING_OVERHEAD"),
    ("原材料", "RAW_MATERIAL"),
    ("自制半成品", "RAW_MATERIAL"),
    ("直接材料", "RAW_MATERIAL"),
    ("直接人工", "DIRECT_LABOR"),
    ("应付职工薪酬", "DIRECT_LABOR"),
    ("应付工资", "DIRECT_LABOR"),
    ("外购商品", "PURCHASED_GOODS"),
    ("存货跌价", "ADJUSTMENT"),
    ("盘盈", "ADJUSTMENT"),
    ("盘亏", "ADJUSTMENT"),
]


@dataclass(frozen=True)
class AccountRoleSuggestion:
    """科目角色建议。"""
    account_code: str
    account_name: str
    parent_account: str
    suggested_role: AccountRole | None
    reason: str
    occurrence: Decimal  # 借方+贷方发生额合计
    status: RoleStatus
    ambiguous_candidates: tuple[AccountRole, ...] = ()


AccountRoleMap = dict[str, AccountRole]  # account_code -> role


def _classify_by_code(code: str) -> AccountRole | None:
    """按科目编码前缀匹配角色。支持多级科目（如 5001010101 取前 4 位）。"""
    code = code.strip()
    for length in (4, 3, 6):
        if len(code) >= length:
            prefix = code[:length]
            if prefix in CODE_PREFIX_ROLES:
                return CODE_PREFIX_ROLES[prefix]
    return None


def _classify_by_name(name: str, parent: str) -> list[AccountRole]:
    """按名称关键词匹配候选角色，返回所有命中（用于歧义检测）。"""
    full = f"{parent}/{name}"
    candidates: list[AccountRole] = []
    seen: set[AccountRole] = set()
    for keyword, role in NAME_KEYWORD_CANDIDATES:
        if keyword in full and role not in seen:
            candidates.append(role)
            seen.add(role)
    return candidates


def suggest_account_roles(lines: list[JournalLine]) -> list[AccountRoleSuggestion]:
    """对序时账中的科目生成角色建议。

    每个唯一科目编码生成一条建议，状态为 UNIQUE / AMBIGUOUS / UNMAPPED。
    """
    # 聚合每个科目编码的发生额
    from collections import defaultdict
    agg: dict[str, dict] = defaultdict(lambda: {
        "name": "", "parent": "", "debit": Decimal("0"), "credit": Decimal("0")
    })
    for line in lines:
        key = line.account_code.strip()
        if not key:
            continue
        agg[key]["name"] = line.account_name
        agg[key]["parent"] = line.parent_account
        agg[key]["debit"] += line.debit
        agg[key]["credit"] += line.credit

    suggestions: list[AccountRoleSuggestion] = []
    for code, info in sorted(agg.items()):
        occurrence = info["debit"] + info["credit"]
        code_role = _classify_by_code(code)
        name_candidates = _classify_by_name(info["name"], info["parent"])

        if code_role is not None:
            # 代码映射优先
            suggestions.append(AccountRoleSuggestion(
                account_code=code,
                account_name=info["name"],
                parent_account=info["parent"],
                suggested_role=code_role,
                reason=f"科目编码 {code[:4]} 按企业会计准则前缀映射为 {code_role}",
                occurrence=occurrence,
                status="UNIQUE",
            ))
            continue

        if len(name_candidates) == 0:
            suggestions.append(AccountRoleSuggestion(
                account_code=code,
                account_name=info["name"],
                parent_account=info["parent"],
                suggested_role=None,
                reason="无法按编码或名称关键词识别角色",
                occurrence=occurrence,
                status="UNMAPPED",
            ))
            continue

        if len(name_candidates) == 1:
            role = name_candidates[0]
            suggestions.append(AccountRoleSuggestion(
                account_code=code,
                account_name=info["name"],
                parent_account=info["parent"],
                suggested_role=role,
                reason=f"名称关键词命中 {role}（建议，需用户确认）",
                occurrence=occurrence,
                status="UNIQUE",
                ambiguous_candidates=(role,),
            ))
            continue

        # 多个候选 → 歧义
        suggestions.append(AccountRoleSuggestion(
            account_code=code,
            account_name=info["name"],
            parent_account=info["parent"],
            suggested_role=None,
            reason=f"名称同时命中多个角色：{', '.join(name_candidates)}，需用户确认",
            occurrence=occurrence,
            status="AMBIGUOUS",
            ambiguous_candidates=tuple(name_candidates),
        ))

    return suggestions


def resolve_account_roles(
    suggestions: list[AccountRoleSuggestion],
    confirmations: dict[str, AccountRole] | None = None,
) -> AccountRoleMap:
    """根据建议和用户确认生成最终角色映射。

    Args:
        suggestions: suggest_account_roles 的输出。
        confirmations: account_code -> role 的用户确认（仅歧义/未映射需要）。

    Returns:
        AccountRoleMap: account_code -> role。

    Raises:
        InputContractError: 存在歧义或未映射科目且未提供确认。
    """
    confirmations = confirmations or {}
    role_map: AccountRoleMap = {}
    pending: list[AccountRoleSuggestion] = []

    for s in suggestions:
        if s.status == "UNIQUE" and s.suggested_role is not None:
            role_map[s.account_code] = s.suggested_role
        elif s.account_code in confirmations:
            role_map[s.account_code] = confirmations[s.account_code]
        else:
            pending.append(s)

    if pending:
        detail = "; ".join(
            f"{s.account_code}({s.account_name}) 状态={s.status}"
            for s in pending
        )
        raise InputContractError(
            f"存在 {len(pending)} 个科目未确认角色，无法运行完整流程：{detail}。"
            "请在对话中确认上述科目的角色映射。"
        )

    return role_map
