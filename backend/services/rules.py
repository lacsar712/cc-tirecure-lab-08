# -*- coding: utf-8 -*-
"""轮胎硫化台 · 行业规则册（TC08：hint 正确插值，门闩结论走 cert_seal）。"""
from __future__ import annotations
from typing import Any

CHAIN = '生胎入模 → 硫化批 → 温压曲线 → 硫变仪读点 → 出模冷却 → 均匀性测 → 动平衡复检 → 出厂硫化签'
FORBID = 'F0累计/装罐/铅封/窑火硬度/试块破型/游丝等时/层压抽真空/鞣制灰碱'
PRODUCT = 'cc-tirecure-lab'


def _entry(step: int, slug: str, title: str, table: str, row: dict[str, Any] | None, default_status: str) -> dict[str, Any]:
    row = row or {}
    status = str(row.get("status") or default_status)
    return {
        "step": step,
        "slug": slug,
        "title": title,
        "table": table,
        "status": status,
        "default_status": default_status,
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }


def rule_greens_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """生胎入模入口规则：状态与邻工序对照。"""
    return _entry(1, 'greens', '生胎入模', 'green_tire', row, '草稿')


def rule_greens_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """生胎入模阻断文案。"""
    info = rule_greens_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("生胎入模仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("生胎入模失败档禁止签发类写口")
    return out


def rule_batches_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """硫化批入口规则：状态与邻工序对照。"""
    return _entry(2, 'batches', '硫化批', 'cure_batch', row, '试硫')


def rule_batches_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """硫化批阻断文案。"""
    info = rule_batches_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("硫化批仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("硫化批失败档禁止签发类写口")
    return out


def rule_curves_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """温压曲线入口规则：状态与邻工序对照。"""
    return _entry(3, 'curves', '温压曲线', 'press_curve', row, '待开')


def rule_curves_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """温压曲线阻断文案。"""
    info = rule_curves_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("温压曲线仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("温压曲线失败档禁止签发类写口")
    return out


def rule_rheos_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """硫变仪读点入口规则：状态与邻工序对照。"""
    return _entry(4, 'rheos', '硫变仪读点', 'rheometer_point', row, '未记')


def rule_rheos_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """硫变仪读点阻断文案。"""
    info = rule_rheos_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("硫变仪读点仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("硫变仪读点失败档禁止签发类写口")
    return out


def rule_cools_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """出模冷却入口规则：状态与邻工序对照。"""
    return _entry(5, 'cools', '出模冷却', 'demold_cool', row, '降温中')


def rule_cools_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """出模冷却阻断文案。"""
    info = rule_cools_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("出模冷却仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("出模冷却失败档禁止签发类写口")
    return out


def rule_unifys_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """均匀性测入口规则：状态与邻工序对照。"""
    return _entry(6, 'unifys', '均匀性测', 'uniformity_check', row, '待测')


def rule_unifys_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """均匀性测阻断文案。"""
    info = rule_unifys_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("均匀性测仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("均匀性测失败档禁止签发类写口")
    return out


def rule_balances_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """动平衡复检入口规则：状态与邻工序对照。"""
    return _entry(7, 'balances', '动平衡复检', 'balance_recheck', row, '未测')


def rule_balances_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """动平衡复检阻断文案。"""
    info = rule_balances_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("动平衡复检仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("动平衡复检失败档禁止签发类写口")
    return out


def rule_certs_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """出厂硫化签入口规则：状态与邻工序对照。"""
    return _entry(8, 'certs', '出厂硫化签', 'cure_cert', row, '草稿')


def rule_certs_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """出厂硫化签阻断文案（TC08 钉死真门闩：缺戳/边空正式集合不立）。"""
    info = rule_certs_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("出厂硫化签仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("出厂硫化签失败档禁止签发类写口")
    return out


def all_rule_entries() -> list[dict[str, Any]]:
    return [
        rule_greens_entry(),
        rule_batches_entry(),
        rule_curves_entry(),
        rule_rheos_entry(),
        rule_cools_entry(),
        rule_unifys_entry(),
        rule_balances_entry(),
        rule_certs_entry(),
    ]


def rules_bundle() -> dict[str, Any]:
    return {
        "product": PRODUCT,
        "chain": CHAIN,
        "forbid": FORBID,
        "entries": all_rule_entries(),
    }
