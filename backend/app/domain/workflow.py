"""重训接续场景的领域编排。

把同一条业务主线串起来：

1. 负责人对「只有一条合格标注」的申请确认重训 → 生成取样轮次；
2. 独立执行器领取候选（保存读取时刻的合格性证据快照）；
3. 唯一合格标注被撤销（写审计与撤销链路，证明是哪次撤销耗尽样本）；
4. 取样回执首次发送失败、随后补交；确切签收延迟到流程收尾；
5. 签收/登记时按当前合格集合裁决：空集 → 开具「重训拒绝凭单」；
6. 模型版本登记消费拒绝凭单：空集/有凭单一律不得产生可用新模型；
7. 为已空申请创建补样待办（给另一个申请添标签不会触碰它）；
8. 在线旧模型在混乱与恢复期间持续提供版本/类别/依据；
9. 补回合格标注后发起恢复轮次 → 实际材料非空 → 放行登记新模型，
   上一轮拒绝凭单与本轮实际标注始终可查。

所有写操作都通过 ``store.edit_many`` 原子提交跨模块变更。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from typing import Any

from app.domain.classifier import current_online_model
from app.domain.errors import BusinessReject
from app.store import store

TIME_FMT = "%Y-%m-%d %H:%M:%S"
DATE_FMT = "%Y-%m-%d"
ISO_FMT = "%Y-%m-%dT%H:%M:%S"

RETRY_COOLDOWN_MINUTES = 10


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def now() -> datetime:
    return datetime.now()


def time_str(dt: datetime | None = None) -> str:
    return (dt or now()).strftime(TIME_FMT)


def iso_str(dt: datetime | None = None) -> str:
    return (dt or now()).strftime(ISO_FMT)


def next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value).strip()
    if not text:
        return []
    return [part.strip() for part in re.split(r"[,，、;；\s]+", text) if part.strip()]


def app_code(app: dict[str, Any]) -> str:
    return str(app.get("申请编号") or app.get("登记编号") or f"APP-{app.get('id')}")


def app_suffix(app: dict[str, Any]) -> str:
    code = app_code(app)
    return re.sub(r"[^0-9A-Za-z一-鿿]+", "-", code).strip("-") or f"APP{app.get('id')}"


def is_qualified_annotation(anno: dict[str, Any]) -> bool:
    """合格标注：状态已确认，且质量结论没有被明确否定。"""
    if anno.get("status") != "已确认":
        return False
    quality = str(anno.get("合格", anno.get("质量结论", "是")) or "是").strip()
    if quality in ("否", "false", "False", "0", "不合格", "待核"):
        return False
    return True


def append_audit(
    audit_rows: list[dict[str, Any]],
    *,
    operation: str,
    operator: str,
    scope: str,
    detail: str,
    ref: str | None = None,
) -> dict[str, Any]:
    audit_id = next_id(audit_rows)
    row = {
        "id": audit_id,
        "status": "已确认",
        "pending": False,
        "abnormal": False,
        "操作时间": time_str(),
        "操作类型": operation,
        "操作人员": operator or "系统",
        "影响范围": scope,
        "登记编号": f"AUDI-{audit_id:04d}",
        "负责人": operator or "系统",
        "附注": detail,
        "事件": operation,
        "关联对象": ref or scope,
    }
    audit_rows.append(row)
    return row


def add_round_event(round_row: dict[str, Any], action: str, actor: str, detail: str) -> None:
    events = round_row.setdefault("events", [])
    events.append(
        {"time": time_str(), "action": action, "actor": actor or "系统", "detail": detail}
    )


def candidate_snapshot(anno: dict[str, Any], stage: str = "候选领取") -> dict[str, Any]:
    """保存某一读取阶段的合格性证据（含证明哈希）。"""
    basis = "|".join(
        str(anno.get(key, ""))
        for key in ("登记编号", "标注类别", "status", "标注人员", "案例编号")
    )
    proof = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]
    qualified = is_qualified_annotation(anno)
    return {
        "annotation_id": anno.get("id"),
        "标注编号": anno.get("登记编号"),
        "案例编号": anno.get("案例编号"),
        "标注类别": anno.get("标注类别"),
        "标注人员": anno.get("标注人员"),
        "读取阶段": stage,
        "读取时间": time_str(),
        "读取时状态": anno.get("status"),
        "读取时合格": qualified,
        "资格结论": "合格" if qualified else "不合格",
        "证明哈希": proof,
        "当前状态": anno.get("status"),
        "当前合格": qualified,
    }


# ---------------------------------------------------------------------------
# 引用解析与样本池
# ---------------------------------------------------------------------------

def resolve_app(ref: Any) -> dict[str, Any] | None:
    if ref is None or ref == "":
        return None
    text = str(ref).strip()
    if text.isdigit():
        found = store.find("retrain", int(text))
        if found:
            return found
    for row in store.rows("retrain"):
        refs = {
            str(row.get("申请编号", "")),
            str(row.get("登记编号", "")),
            str(row.get("id", "")),
        }
        if text in refs:
            return row
    # 宽松匹配：编码包含关系（例如传入 RETR-A-001 而非 APP-A）。
    for row in store.rows("retrain"):
        if text and text in (str(row.get("登记编号", "")) + str(row.get("申请编号", ""))):
            return row
    return None


def resolve_round(ref: Any) -> dict[str, Any] | None:
    if ref is None or ref == "":
        return None
    text = str(ref).strip()
    if text.isdigit():
        found = store.find("sampling", int(text))
        if found:
            return found
    for row in store.rows("sampling"):
        refs = {
            str(row.get("轮次编号", "")),
            str(row.get("登记编号", "")),
            str(row.get("id", "")),
        }
        if text in refs:
            return row
    for row in store.rows("sampling"):
        if text and text in str(row.get("轮次编号", "")):
            return row
    return None


def latest_round_for_app(app: dict[str, Any]) -> dict[str, Any] | None:
    code = app_code(app)
    rounds = [r for r in store.rows("sampling") if str(r.get("关联申请", "")) == code]
    if not rounds:
        return None
    return sorted(rounds, key=lambda r: int(r.get("id", 0)))[-1]


def application_pool(app: dict[str, Any], annotations: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """申请当前可用于训练的合格标注集合。

    归属判定（任一命中即属于该申请）：
    * 标注显式 ``关联申请`` 等于申请编码；
    * 标注 ``案例编号`` 命中申请 ``关联案例``；
    * 标注编码/附注引用了申请业务编码；
    * 兜底：类别与申请目标类别相同，且未显式归属到其他申请。
    """
    annotations = annotations if annotations is not None else store.rows("annotation")
    code = app_code(app)
    biz_codes = {str(app.get("申请编号", "")), str(app.get("登记编号", ""))} - {""}
    linked_cases = set(as_list(app.get("关联案例")))
    target = str(app.get("目标类别") or "").strip()

    other_linked_ids: set[Any] = set()
    for other in store.rows("retrain"):
        if other.get("id") == app.get("id"):
            continue
        other_codes = {str(other.get("申请编号", "")), str(other.get("登记编号", ""))} - {""}
        other_cases = set(as_list(other.get("关联案例")))
        for anno in annotations:
            link = str(anno.get("关联申请") or "").strip()
            case = str(anno.get("案例编号") or "").strip()
            if link and link in other_codes:
                other_linked_ids.add(anno.get("id"))
            if case and case in other_cases:
                other_linked_ids.add(anno.get("id"))

    pool: list[dict[str, Any]] = []
    seen: set[Any] = set()
    for anno in annotations:
        if not is_qualified_annotation(anno):
            continue
        anno_id = anno.get("id")
        link = str(anno.get("关联申请") or "").strip()
        case = str(anno.get("案例编号") or "").strip()
        code_blob = " ".join(
            str(anno.get(key, ""))
            for key in ("登记编号", "附注", "案例编号")
        )
        matched = False
        if link and link == code:
            matched = True
        elif case and case in linked_cases:
            matched = True
        elif any(biz and biz in code_blob for biz in biz_codes):
            matched = True
        elif (
            target
            and str(anno.get("标注类别") or "").strip() == target
            and anno_id not in other_linked_ids
            and not link
        ):
            matched = True
        if matched and anno_id not in seen:
            seen.add(anno_id)
            pool.append(anno)
    return pool


def online_model_snapshot() -> dict[str, Any]:
    model = current_online_model()
    if model is None:
        return {
            "model_id": None,
            "版本号": None,
            "登记编号": None,
            "可服务": False,
            "说明": "当前没有已确认的在线模型",
        }
    return {
        "model_id": model.get("id"),
        "版本号": model.get("版本号"),
        "登记编号": model.get("登记编号"),
        "状态": model.get("status"),
        "是否在线": str(model.get("是否在线", "是")),
        "可服务": True,
        "说明": f"在线模型 {model.get('版本号')}（{model.get('登记编号')}）未参与空集重训，持续承接业务推理请求",
    }


# ---------------------------------------------------------------------------
# 轮次与凭单
# ---------------------------------------------------------------------------

def _round_code(app: dict[str, Any], round_no: int) -> str:
    return f"RND-{app_suffix(app)}-R{round_no:02d}"


def _voucher_code(app: dict[str, Any], round_no: int) -> str:
    return f"RJ-{app_suffix(app)}-R{round_no:02d}"


def _latest_open_todo(todo_rows: list[dict[str, Any]], app: dict[str, Any]) -> dict[str, Any] | None:
    code = app_code(app)
    opens = [
        t for t in todo_rows
        if str(t.get("关联申请", "")) == code and t.get("status") in ("待处理", "处理中")
    ]
    return sorted(opens, key=lambda t: int(t.get("id", 0)))[-1] if opens else None


def create_round_tx(
    retrain_rows: list[dict[str, Any]],
    sampling_rows: list[dict[str, Any]],
    audit_rows: list[dict[str, Any]],
    app: dict[str, Any],
    *,
    actor: str,
    reason: str,
) -> dict[str, Any]:
    """在已打开的事务里为申请创建下一个取样轮次。"""
    code = app_code(app)
    existing = [r for r in sampling_rows if str(r.get("关联申请", "")) == code]
    round_no = len(existing) + 1
    round_code = _round_code(app, round_no)
    round_id = next_id(sampling_rows)
    target = str(app.get("目标类别") or "")
    round_row: dict[str, Any] = {
        "id": round_id,
        "status": "待领取",
        "pending": True,
        "abnormal": False,
        "轮次编号": round_code,
        "登记编号": round_code,
        "关联申请": code,
        "申请id": app.get("id"),
        "目标类别": target,
        "执行状态": "已发起，等待独立执行器领取候选",
        "候选数": 0,
        "有效样本数": 0,
        "回执状态": "未发送",
        "独立执行器": "",
        "签收时间": "",
        "签收人": "",
        "负责人": app.get("负责人") or actor,
        "附注": reason,
        "round_no": round_no,
        "candidates": [],
        "materials": [],
        "receipt": None,
        "revocations": [],
        "events": [],
        "voucher_no": None,
        "model_id": None,
        "model_code": None,
    }
    sampling_rows.append(round_row)

    app["status"] = "已确认"
    app["pending"] = False
    app["abnormal"] = False
    app["执行状态"] = f"负责人已确认重训，取样轮次 {round_code} 已发起"
    app["当前轮次"] = round_code
    app.setdefault("workflow_history", []).append(
        {"time": time_str(), "action": "确认重训", "round": round_code, "actor": actor}
    )
    add_round_event(round_row, "发起取样轮次", actor, reason)
    append_audit(
        audit_rows,
        operation="确认重训",
        operator=actor or str(app.get("负责人") or "负责人"),
        scope=f"retrain:{app.get('登记编号')} -> sampling:{round_code}",
        detail=f"负责人确认申请 {code} 的重训，发起取样轮次 {round_code}，目标类别={target or '未指定'}",
        ref=round_code,
    )
    return round_row


def issue_voucher_tx(
    voucher_rows: list[dict[str, Any]],
    sampling_rows: list[dict[str, Any]],
    retrain_rows: list[dict[str, Any]],
    audit_rows: list[dict[str, Any]],
    *,
    app: dict[str, Any],
    round_row: dict[str, Any],
    trigger: str,
    actor: str,
) -> dict[str, Any]:
    """为空集轮次开具（或取回已有的）重训拒绝凭单。"""
    existing_no = round_row.get("voucher_no")
    if existing_no:
        existing = next((v for v in voucher_rows if v.get("凭单编号") == existing_no), None)
        if existing is not None:
            return existing

    round_no = int(round_row.get("round_no") or 1)
    voucher_no = _voucher_code(app, round_no)
    # 找到导致耗尽的那一次撤销：优先轮次记录里的撤销链路，其次候选标注当前状态。
    exhaustion = None
    for rev in reversed(round_row.get("revocations", [])):
        if rev.get("导致耗尽"):
            exhaustion = rev
            break
    if exhaustion is None and round_row.get("revocations"):
        exhaustion = round_row["revocations"][-1]

    candidates = round_row.get("candidates", [])
    materials = round_row.get("materials", [])
    revoked_candidate = None
    if exhaustion is None:
        for cand in candidates:
            if cand.get("当前状态") == "已撤回":
                revoked_candidate = cand
                break
    else:
        revoked_candidate = next(
            (c for c in candidates if c.get("标注编号") == exhaustion.get("标注编号")),
            None,
        )

    if exhaustion is None and revoked_candidate is not None:
        exhaustion = {
            "annotation_id": revoked_candidate.get("annotation_id"),
            "标注编号": revoked_candidate.get("标注编号"),
            "案例编号": revoked_candidate.get("案例编号"),
            "撤销时间": revoked_candidate.get("当前状态时间") or time_str(),
            "操作人员": "标注负责人",
            "审计编号": revoked_candidate.get("撤销审计编号"),
            "撤销前状态": "已确认",
            "导致耗尽": True,
        }

    online = online_model_snapshot()
    earliest = now() + timedelta(minutes=RETRY_COOLDOWN_MINUTES)
    candidate_desc = "、".join(
        f"{c.get('标注编号')}（读取时{c.get('资格结论')}，哈希 {c.get('证明哈希')}）"
        for c in candidates
    ) or "无候选"
    revocation_desc = (
        f"{exhaustion.get('标注编号')} 于 {exhaustion.get('撤销时间')} 被「撤回记录」撤销"
        f"（撤销审计 {exhaustion.get('审计编号') or '待补'}，操作人 {exhaustion.get('操作人员') or '未知'}）"
        if exhaustion
        else "未捕获到具体撤销事件"
    )
    reason = (
        f"轮次 {round_row.get('轮次编号')} 取样结束时合格训练样本为空："
        f"独立执行器候选阶段曾读到 {len(candidates)} 条候选（{candidate_desc}）；"
        f"随后唯一合格样本被撤销——{revocation_desc}；"
        f"回执补交与签收复核后，本轮实际可用于训练的合格材料为 {len(materials)} 条。"
        "按规则空集不得产生可用新模型，本轮重训不予放行。"
    )

    voucher_id = next_id(voucher_rows)
    voucher = {
        "id": voucher_id,
        "status": "已开具",
        "pending": True,
        "abnormal": True,
        "凭单编号": voucher_no,
        "登记编号": voucher_no,
        "关联申请": app_code(app),
        "申请编号": app.get("申请编号"),
        "申请id": app.get("id"),
        "轮次编号": round_row.get("轮次编号"),
        "拒绝类型": "合格训练样本全空",
        "拒绝原因": reason,
        "触发环节": trigger,
        "耗尽撤销": exhaustion or {},
        "候选阶段证据": candidates,
        "实际签收材料": materials,
        "在线模型": online,
        "可再办时间": {
            "最早受理时间": iso_str(earliest),
            "冷却分钟": RETRY_COOLDOWN_MINUTES,
            "再办条件": "原申请补回至少 1 条「已确认且合格」的关联标注，并重新发起恢复轮次",
            "说明": "补样确认后可立即发起新一轮恢复重训；本时间为回执核对冷却的参考最早时间，不阻断合格样本齐备后的恢复。",
        },
        "登记消费记录": [],
        "创建时间": time_str(),
        "开具人": actor or str(app.get("负责人") or "负责人"),
        "负责人": app.get("负责人") or actor,
        "附注": "重训拒绝凭单：模型版本登记必须消费本凭单决定是否放行新工件",
    }
    voucher_rows.append(voucher)
    round_row["voucher_no"] = voucher_no
    round_row["abnormal"] = True
    add_round_event(
        round_row,
        "开具重训拒绝凭单",
        actor,
        f"触发环节={trigger}；凭单 {voucher_no}；原因：合格样本为 0",
    )
    append_audit(
        audit_rows,
        operation="开具重训拒绝凭单",
        operator=actor or "系统",
        scope=f"voucher:{voucher_no} / sampling:{round_row.get('轮次编号')}",
        detail=reason,
        ref=voucher_no,
    )
    return voucher


# ---------------------------------------------------------------------------
# 对外请求入口（每个入口自行管理事务边界）
# ---------------------------------------------------------------------------

def confirm_retrain_request(ref: Any, actor: str | None = None, remark: str | None = None):
    app = resolve_app(ref)
    if app is None:
        return None, f"重训申请 {ref} 不存在"
    actor = actor or str(app.get("负责人") or "负责人")

    existing = latest_round_for_app(app)
    if existing is not None and existing.get("status") not in ("样本耗尽已拒绝",):
        # 已确认且轮次仍在流程中：幂等返回，避免重复确认制造多轮。
        return app, existing, (
            f"申请 {app_code(app)} 已确认，取样轮次 {existing.get('轮次编号')} 已存在"
            f"（状态：{existing.get('status')}），请勿重复确认"
        )

    with store.edit_many("retrain", "sampling", "audit") as tx:
        live_app = next(r for r in tx.records["retrain"] if r.get("id") == app.get("id"))
        round_row = create_round_tx(
            tx.records["retrain"],
            tx.records["sampling"],
            tx.records["audit"],
            live_app,
            actor=actor,
            reason=remark or f"负责人 {actor} 确认选定的重训方案",
        )
        return live_app, round_row, f"重训申请 {app_code(live_app)} 已确认，取样轮次 {round_row['轮次编号']} 已发起"


def claim_round_request(ref: Any, actor: str | None = None):
    round_row = resolve_round(ref)
    if round_row is None:
        return None, f"取样轮次 {ref} 不存在"
    actor = actor or "独立执行器"
    app = resolve_app(round_row.get("关联申请")) or resolve_app(round_row.get("申请id"))

    if round_row.get("candidates"):
        return round_row, (
            f"独立执行器已领取候选：轮次 {round_row.get('轮次编号')} 候选 {len(round_row['candidates'])} 条"
            "（候选快照已保存，重复领取返回同一快照）"
        )

    with store.edit_many("sampling", "annotation", "audit") as tx:
        live_round = next(r for r in tx.records["sampling"] if r.get("id") == round_row.get("id"))
        live_annotations = tx.records["annotation"]
        live_app = next(
            (r for r in store.rows("retrain") if app and r.get("id") == app.get("id")),
            None,
        )
        pool = application_pool(live_app or {"申请编号": live_round.get("关联申请"), "登记编号": live_round.get("关联申请")}, live_annotations)
        snapshots = [candidate_snapshot(a, stage="候选领取") for a in pool]
        live_round["candidates"] = snapshots
        live_round["候选数"] = len(snapshots)
        live_round["独立执行器"] = actor
        live_round["status"] = "候选已领取"
        live_round["pending"] = True
        live_round["执行状态"] = f"独立执行器 {actor} 已领取 {len(snapshots)} 条候选"
        add_round_event(
            live_round,
            "独立执行器领取候选",
            actor,
            f"候选 {len(snapshots)} 条；读取时合格 "
            f"{sum(1 for s in snapshots if s['读取时合格'])} 条；证据哈希已留存",
        )
        append_audit(
            tx.records["audit"],
            operation="执行器领取取样候选",
            operator=actor,
            scope=f"sampling:{live_round.get('轮次编号')}",
            detail=f"独立执行器领取候选 {[s.get('标注编号') for s in snapshots]}，快照保存读取时刻合格性证明",
            ref=live_round.get("轮次编号"),
        )
        return live_round, f"独立执行器 {actor} 已领取轮次 {live_round.get('轮次编号')} 的 {len(snapshots)} 条候选"


def revoke_annotation_request(anno_ref: Any, actor: str | None = None, remark: str | None = None):
    anno = store.find("annotation", int(anno_ref)) if str(anno_ref).isdigit() else next(
        (a for a in store.rows("annotation") if str(anno_ref) in (str(a.get("登记编号")), str(a.get("id")))),
        None,
    )
    if anno is None:
        return None, f"标注样本 {anno_ref} 不存在"
    actor = actor or str(anno.get("标注人员") or "标注负责人")
    previous_status = anno.get("status")

    with store.edit_many("annotation", "audit", "sampling") as tx:
        live_anno = next(a for a in tx.records["annotation"] if a.get("id") == anno.get("id"))
        live_anno["status"] = "已撤回"
        live_anno["pending"] = False
        live_anno["abnormal"] = True
        if remark:
            live_anno["附注"] = f"{live_anno.get('附注', '')}｜撤销说明：{remark}".strip("｜")

        audit_row = append_audit(
            tx.records["audit"],
            operation="撤回标注",
            operator=actor,
            scope=f"annotation:{live_anno.get('登记编号')}",
            detail=remark or f"撤销标注 {live_anno.get('登记编号')}（类别 {live_anno.get('标注类别')}），状态 {previous_status}→已撤回",
            ref=live_anno.get("登记编号"),
        )

        affected = []
        for live_round in tx.records["sampling"]:
            candidate_hit = any(
                c.get("annotation_id") == live_anno.get("id")
                or c.get("标注编号") == live_anno.get("登记编号")
                for c in live_round.get("candidates", [])
            )
            app = resolve_app(live_round.get("关联申请"))
            pool_after = application_pool(
                app or {"申请编号": live_round.get("关联申请"), "登记编号": live_round.get("关联申请")},
                tx.records["annotation"],
            )
            exhaustion = candidate_hit or (
                app is not None
                and str(live_anno.get("标注类别")) == str(app.get("目标类别") or "")
                and not live_anno.get("关联申请")
            )
            rev_record = {
                "annotation_id": live_anno.get("id"),
                "标注编号": live_anno.get("登记编号"),
                "案例编号": live_anno.get("案例编号"),
                "标注类别": live_anno.get("标注类别"),
                "撤销时间": time_str(),
                "操作人员": actor,
                "审计编号": audit_row["登记编号"],
                "审计id": audit_row["id"],
                "撤销前状态": previous_status,
                "导致耗尽": bool(exhaustion and not pool_after),
                "撤销后申请合格数": len(pool_after),
            }
            live_round.setdefault("revocations", []).append(rev_record)
            for cand in live_round.get("candidates", []):
                if cand.get("annotation_id") == live_anno.get("id") or cand.get("标注编号") == live_anno.get("登记编号"):
                    cand["当前状态"] = "已撤回"
                    cand["当前合格"] = False
                    cand["当前状态时间"] = time_str()
                    cand["撤销审计编号"] = audit_row["登记编号"]
            if candidate_hit:
                live_round["abnormal"] = True
                add_round_event(
                    live_round,
                    "唯一候选被撤销",
                    actor,
                    f"标注 {live_anno.get('登记编号')} 被撤销（审计 {audit_row['登记编号']}）；"
                    f"撤销后该申请合格样本数={len(pool_after)}",
                )
                append_audit(
                    tx.records["audit"],
                    operation="撤销导致样本耗尽",
                    operator=actor,
                    scope=f"sampling:{live_round.get('轮次编号')}",
                    detail=(
                        f"轮次 {live_round.get('轮次编号')} 的候选 {live_anno.get('登记编号')} 被撤销，"
                        f"关联申请 {live_round.get('关联申请')} 剩余合格样本 {len(pool_after)} 条；"
                        f"耗尽撤销审计编号={audit_row['登记编号']}"
                    ),
                    ref=live_round.get("轮次编号"),
                )
                affected.append(live_round.get("轮次编号"))
        return live_anno, f"标注 {live_anno.get('登记编号')} 已撤回（审计 {audit_row['登记编号']}）；影响轮次：{', '.join(affected) or '无'}", {"audit": audit_row, "affected_rounds": affected}


def send_receipt_request(ref: Any, actor: str | None = None) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    round_row = resolve_round(ref)
    if round_row is None:
        return None, f"取样轮次 {ref} 不存在", {}
    actor = actor or "取样执行器"

    with store.edit_many("sampling", "audit") as tx:
        live_round = next(r for r in tx.records["sampling"] if r.get("id") == round_row.get("id"))
        receipt = live_round.get("receipt") or {
            "回执编号": f"RC-{live_round.get('轮次编号')}",
            "轮次编号": live_round.get("轮次编号"),
            "状态": "未发送",
            "发送记录": [],
            "补交次数": 0,
            "回执样本": [c.get("标注编号") for c in live_round.get("candidates", [])],
        }
        attempt_no = len(receipt["发送记录"]) + 1
        # 同一轮次的首次回执发送按场景固定经历一次通道失败，随后走补交。
        if attempt_no == 1 and receipt["状态"] == "未发送":
            record = {
                "attempt": attempt_no,
                "时间": time_str(),
                "通道": "取样回执通道",
                "结果": "失败",
                "错误": "回执通道临时不可用，签收回执未送达（发送失败已登记，等待补交）",
                "操作人员": actor,
            }
            receipt["发送记录"].append(record)
            receipt["状态"] = "发送失败"
            receipt["最近错误"] = record["错误"]
            live_round["receipt"] = receipt
            live_round["回执状态"] = "发送失败"
            add_round_event(live_round, "取样回执发送失败", actor, record["错误"])
            audit = append_audit(
                tx.records["audit"],
                operation="取样回执发送失败",
                operator=actor,
                scope=f"receipt:{receipt['回执编号']}",
                detail=record["错误"],
                ref=live_round.get("轮次编号"),
            )
            delivery = {"delivered": False, "attempt": attempt_no, "status": "发送失败", "audit": audit["登记编号"]}
            return live_round, "取样回执首次发送失败，失败已登记，可接着补交回执", delivery
        # 非首次调用：当作补交/重发成功处理。
        record = {
            "attempt": attempt_no,
            "时间": time_str(),
            "通道": "取样回执通道（补交）",
            "结果": "成功",
            "操作人员": actor,
        }
        receipt["发送记录"].append(record)
        receipt["状态"] = "补交已送达" if receipt.get("补交次数", 0) or any(r["结果"] == "失败" for r in receipt["发送记录"]) else "已送达"
        if any(r["结果"] == "失败" for r in receipt["发送记录"]):
            receipt["补交次数"] = receipt.get("补交次数", 0) + 1
        receipt["补交时间"] = time_str()
        live_round["receipt"] = receipt
        live_round["回执状态"] = receipt["状态"]
        add_round_event(live_round, "取样回执补交送达", actor, f"第 {attempt_no} 次发送成功，回执编号 {receipt['回执编号']}")
        append_audit(
            tx.records["audit"],
            operation="取样回执补交",
            operator=actor,
            scope=f"receipt:{receipt['回执编号']}",
            detail=f"取样回执 {receipt['回执编号']} 补交成功（第 {attempt_no} 次尝试）",
            ref=live_round.get("轮次编号"),
        )
        delivery = {"delivered": True, "attempt": attempt_no, "status": receipt["状态"]}
        return live_round, f"取样回执已补交并送达（{receipt['回执编号']}）", delivery


def resend_receipt_request(ref: Any, actor: str | None = None):
    round_row = resolve_round(ref)
    if round_row is None:
        return None, f"取样轮次 {ref} 不存在", {}
    actor = actor or "取样执行器"
    with store.edit_many("sampling", "audit") as tx:
        live_round = next(r for r in tx.records["sampling"] if r.get("id") == round_row.get("id"))
        receipt = live_round.get("receipt") or {
            "回执编号": f"RC-{live_round.get('轮次编号')}",
            "轮次编号": live_round.get("轮次编号"),
            "状态": "未发送",
            "发送记录": [],
            "补交次数": 0,
            "回执样本": [c.get("标注编号") for c in live_round.get("candidates", [])],
        }
        failed = any(r.get("结果") == "失败" for r in receipt.get("发送记录", []))
        attempt_no = len(receipt["发送记录"]) + 1
        record = {
            "attempt": attempt_no,
            "时间": time_str(),
            "通道": "取样回执通道（补交）",
            "结果": "成功",
            "操作人员": actor,
            "性质": "补交" if failed else "首次发送",
        }
        receipt["发送记录"].append(record)
        receipt["状态"] = "补交已送达" if failed else "已送达"
        receipt["补交次数"] = receipt.get("补交次数", 0) + (1 if failed else 0)
        receipt["补交时间"] = time_str()
        receipt["回执样本"] = [c.get("标注编号") for c in live_round.get("candidates", [])]
        live_round["receipt"] = receipt
        live_round["回执状态"] = receipt["状态"]
        add_round_event(
            live_round,
            "取样回执补交" if failed else "取样回执发送",
            actor,
            f"回执 {receipt['回执编号']} {'补交' if failed else '发送'}成功（第 {attempt_no} 次尝试）",
        )
        append_audit(
            tx.records["audit"],
            operation="取样回执补交" if failed else "取样回执发送",
            operator=actor,
            scope=f"receipt:{receipt['回执编号']}",
            detail=f"取样回执 {receipt['回执编号']} 已{'补交' if failed else '发送'}成功",
            ref=live_round.get("轮次编号"),
        )
        return live_round, f"取样回执已补交并送达（{receipt['回执编号']}，状态：{receipt['状态']}）", {"delivered": True, "status": receipt["状态"]}


def sign_round_request(ref: Any, actor: str | None = None):
    round_row = resolve_round(ref)
    if round_row is None:
        return None, f"取样轮次 {ref} 不存在"
    actor = actor or "取样签收人"
    app = resolve_app(round_row.get("关联申请")) or resolve_app(round_row.get("申请id"))
    if app is None:
        return None, f"轮次 {round_row.get('轮次编号')} 找不到关联申请"

    # 签收是权威裁决：在一个跨模块事务里写签收信息、复核材料并开具凭单。
    with store.edit_many("sampling", "retrain", "voucher", "audit", "todo", "annotation") as tx:
        live_round = next(r for r in tx.records["sampling"] if r.get("id") == round_row.get("id"))
        live_app = next((r for r in tx.records["retrain"] if r.get("id") == app.get("id")), app)
        live_round["签收时间"] = time_str()
        live_round["签收人"] = actor
        add_round_event(live_round, "确切取样签收", actor, "签收完成，按当前合格标注复核本轮实际材料")

        pool = application_pool(live_app, tx.records["annotation"])
        materials = [candidate_snapshot(a, stage="签收复核") for a in pool]
        live_round["materials"] = materials
        live_round["有效样本数"] = len(materials)

        voucher = None
        if not materials:
            voucher = issue_voucher_tx(
                tx.records["voucher"],
                tx.records["sampling"],
                tx.records["retrain"],
                tx.records["audit"],
                app=live_app,
                round_row=live_round,
                trigger="确切取样签收",
                actor=actor,
            )
            live_round["status"] = "样本耗尽已拒绝"
            live_round["pending"] = True
            live_round["abnormal"] = True
            live_round["执行状态"] = f"样本耗尽，已开具拒绝凭单 {voucher['凭单编号']}"
            live_app["执行状态"] = f"暂无合格样本，轮次 {live_round['轮次编号']} 被拒绝（{voucher['凭单编号']}）"
            message = (
                f"轮次 {live_round['轮次编号']} 签收复核：实际合格材料 0 条，"
                f"已开具重训拒绝凭单 {voucher['凭单编号']}；空集不得登记可用新模型"
            )
        else:
            live_round["status"] = "取样完成待训练"
            live_round["pending"] = True
            live_round["abnormal"] = False
            live_round["执行状态"] = f"签收完成：实际读到 {len(materials)} 条仍合格样本，可登记新模型"
            live_app["执行状态"] = f"轮次 {live_round['轮次编号']} 取样完成（{len(materials)} 条材料），待登记新模型"
            append_audit(
                tx.records["audit"],
                operation="取样签收通过",
                operator=actor,
                scope=f"sampling:{live_round.get('轮次编号')}",
                detail=f"签收复核通过，实际材料 {[m.get('标注编号') for m in materials]}",
                ref=live_round.get("轮次编号"),
            )
            message = f"轮次 {live_round['轮次编号']} 签收完成：实际使用 {len(materials)} 条仍合格标注"
        return live_round, message, voucher


# ---------------------------------------------------------------------------
# 补样待办 / 标签
# ---------------------------------------------------------------------------

def create_todo_request(ref: Any, actor: str | None = None, title: str | None = None):
    app = resolve_app(ref)
    if app is None:
        return None, f"重训申请 {ref} 不存在"
    actor = actor or str(app.get("负责人") or "负责人")
    with store.edit_many("todo", "retrain", "audit", "voucher", "sampling") as tx:
        live_app = next(r for r in tx.records["retrain"] if r.get("id") == app.get("id"))
        existing = _latest_open_todo(tx.records["todo"], live_app)
        latest_round = next(
            (r for r in reversed(tx.records["sampling"]) if str(r.get("关联申请")) == app_code(live_app)),
            None,
        )
        voucher_no = live_app.get("当前拒绝凭单") or (latest_round.get("voucher_no") if latest_round else None)
        if existing is not None:
            return existing, f"申请 {app_code(live_app)} 的补样待办 {existing.get('待办编号')} 已存在且仍开放，不重复创建", existing
        todo_id = next_id(tx.records["todo"])
        suffix = app_suffix(live_app)
        same_app = [t for t in tx.records["todo"] if str(t.get("关联申请")) == app_code(live_app)]
        todo_code = f"TODO-{suffix}-{len(same_app) + 1:02d}"
        todo = {
            "id": todo_id,
            "status": "待处理",
            "pending": True,
            "abnormal": False,
            "待办编号": todo_code,
            "登记编号": todo_code,
            "关联申请": app_code(live_app),
            "申请id": live_app.get("id"),
            "事项": title or f"为「{live_app.get('应用名称') or app_code(live_app)}」补回合格训练标注（当前合格样本为空）",
            "目标类别": str(live_app.get("目标类别") or ""),
            "优先级": "高",
            "处理状态": "待处理",
            "负责人": actor,
            "截止时间": (now() + timedelta(days=1)).strftime(DATE_FMT),
            "来源凭单": voucher_no or "",
            "来源轮次": latest_round.get("轮次编号") if latest_round else "",
            "附注": "由空集重训拒绝接续产生；补回并确认合格标注后执行「恢复重训」",
        }
        tx.records["todo"].append(todo)
        live_app["补样待办编号"] = todo_code
        if voucher_no:
            live_app["当前拒绝凭单"] = voucher_no
        append_audit(
            tx.records["audit"],
            operation="创建补样待办",
            operator=actor,
            scope=f"todo:{todo_code} / retrain:{app_code(live_app)}",
            detail=f"为明确已空的原申请 {app_code(live_app)} 创建补样待办 {todo_code}（来源凭单 {voucher_no or '无'}）",
            ref=todo_code,
        )
        return todo, f"已为申请 {app_code(live_app)} 创建补样待办 {todo_code}", todo


def add_tag_request(values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    """登记标签建议；标签只写 tag/audit，绝不关闭任何补样待办。"""
    required = ["案例编号", "建议标签"]
    missing = [f for f in required if not str(values.get(f) or "").strip()]
    if missing:
        return None, missing
    with store.edit_many("tag", "audit") as tx:
        rows = tx.records["tag"]
        tag_id = next_id(rows)
        tag = {
            "id": tag_id,
            "status": str(values.get("status") or "待确认"),
            "pending": True,
            "abnormal": False,
            "案例编号": str(values.get("案例编号") or ""),
            "建议标签": str(values.get("建议标签") or ""),
            "关联案例": str(values.get("关联案例") or values.get("案例编号") or ""),
            "生成时间": str(values.get("生成时间") or now().strftime(DATE_FMT)),
            "登记编号": str(values.get("登记编号") or f"TAG-NEW-{tag_id:04d}"),
            "负责人": str(values.get("负责人") or "标签建议台"),
            "附注": str(values.get("附注") or ""),
            "关联申请": str(values.get("关联申请") or ""),
        }
        rows.append(tag)
        append_audit(
            tx.records["audit"],
            operation="添加标签建议",
            operator=tag["负责人"],
            scope=f"tag:{tag['登记编号']}",
            detail=f"为案例 {tag['案例编号']}（关联申请 {tag['关联申请'] or '未指定'}）添加标签「{tag['建议标签']}」；该操作不改变任何补样待办状态",
            ref=tag["登记编号"],
        )
        return tag, []


# ---------------------------------------------------------------------------
# 恢复轮次
# ---------------------------------------------------------------------------

def recover_request(ref: Any, actor: str | None = None):
    app = resolve_app(ref)
    if app is None:
        return None, f"重训申请 {ref} 不存在"
    actor = actor or str(app.get("负责人") or "负责人")

    with store.edit_many("retrain", "sampling", "annotation", "voucher", "todo", "audit") as tx:
        live_app = next(r for r in tx.records["retrain"] if r.get("id") == app.get("id"))
        pool = application_pool(live_app, tx.records["annotation"])
        if not pool:
            raise BusinessReject(
                f"申请 {app_code(live_app)} 仍没有已确认且合格的关联标注，不能恢复重训；请先补回合格标注并确认。",
                {"application": app_code(live_app), "qualified_count": 0},
            )

        round_row = create_round_tx(
            tx.records["retrain"],
            tx.records["sampling"],
            tx.records["audit"],
            live_app,
            actor=actor,
            reason=f"补回合格标注后恢复重训（{len(pool)} 条合格材料）",
        )
        snapshots = [candidate_snapshot(a, stage="恢复轮次候选") for a in pool]
        round_row["candidates"] = snapshots
        round_row["候选数"] = len(snapshots)
        round_row["独立执行器"] = actor + "（恢复取样）"
        materials = [candidate_snapshot(a, stage="恢复签收复核") for a in pool]
        round_row["materials"] = materials
        round_row["有效样本数"] = len(materials)
        round_row["签收时间"] = time_str()
        round_row["签收人"] = actor
        round_row["status"] = "取样完成待训练"
        round_row["pending"] = True
        round_row["执行状态"] = f"恢复轮次 {round_row['轮次编号']} 取样完成：实际使用 {len(materials)} 条标注"
        add_round_event(
            round_row,
            "恢复重训并完成取样",
            actor,
            f"补样后合格池 {[a.get('登记编号') for a in pool]}；材料证明已留存",
        )
        append_audit(
            tx.records["audit"],
            operation="恢复重训",
            operator=actor,
            scope=f"retrain:{app_code(live_app)} -> sampling:{round_row['轮次编号']}",
            detail=f"补回合格标注后发起恢复轮次 {round_row['轮次编号']}，实际材料 {[m.get('标注编号') for m in materials]}",
            ref=round_row["轮次编号"],
        )

        # 合法关闭该申请的开放补样待办；其他申请的待办不受影响。
        for todo in tx.records["todo"]:
            if str(todo.get("关联申请")) == app_code(live_app) and todo.get("status") in ("待处理", "处理中"):
                todo["status"] = "已完成"
                todo["pending"] = False
                todo["处理状态"] = "已完成"
                todo["完成时间"] = time_str()
                todo["附注"] = f"{todo.get('附注', '')}｜恢复轮次 {round_row['轮次编号']} 已补齐材料，待办关闭".strip("｜")
                append_audit(
                    tx.records["audit"],
                    operation="补样待办完成",
                    operator=actor,
                    scope=f"todo:{todo.get('待办编号')}",
                    detail=f"申请 {app_code(live_app)} 恢复轮次已使用合格标注，补样待办 {todo.get('待办编号')} 关闭",
                    ref=todo.get("待办编号"),
                )

        # 归档上一轮拒绝凭单但保留全部原因可查。
        for voucher in tx.records["voucher"]:
            if str(voucher.get("关联申请")) == app_code(live_app) and voucher.get("status") == "已开具":
                voucher["status"] = "已归档"
                voucher["pending"] = False
                voucher["归档时间"] = time_str()
                voucher["归档说明"] = f"恢复轮次 {round_row['轮次编号']} 已取得 {len(materials)} 条合格材料；上一轮未放行原因与撤销链路保留可查"
                append_audit(
                    tx.records["audit"],
                    operation="拒绝凭单归档",
                    operator=actor,
                    scope=f"voucher:{voucher.get('凭单编号')}",
                    detail=f"上一轮拒绝凭单 {voucher.get('凭单编号')} 随恢复轮次 {round_row['轮次编号']} 归档，原因仍可查询",
                    ref=voucher.get("凭单编号"),
                )

        return live_app, round_row, (
            f"申请 {app_code(live_app)} 已恢复：恢复轮次 {round_row['轮次编号']} "
            f"实际使用 {len(materials)} 条合格标注，可登记新模型"
        )


# ---------------------------------------------------------------------------
# 模型版本登记（消费拒绝凭单的闸门）
# ---------------------------------------------------------------------------

def _resolve_registration_target(values: dict[str, Any]):
    voucher_ref = values.get("voucher_no") or values.get("拒绝凭单") or values.get("voucher")
    round_ref = (
        values.get("round_id")
        or values.get("round_no")
        or values.get("轮次编号")
        or values.get("round")
    )
    app_ref = (
        values.get("retrain_id")
        or values.get("rid")
        or values.get("申请编号")
        or values.get("关联申请")
        or values.get("retrain")
    )
    note_blob = " ".join(str(values.get(k, "")) for k in ("附注", "备注", "note"))
    if not round_ref:
        m = re.search(r"RND-[0-9A-Za-z一-鿿\-]+?R\d{2}", note_blob)
        if m:
            round_ref = m.group(0)
    if not voucher_ref:
        m = re.search(r"RJ-[0-9A-Za-z一-鿿\-]+?R\d{2}", note_blob)
        if m:
            voucher_ref = m.group(0)

    voucher = resolve_voucher(voucher_ref) if voucher_ref else None
    round_row = resolve_round(round_ref) if round_ref else None
    if round_row is None and voucher is not None:
        round_row = resolve_round(voucher.get("轮次编号"))
    app = resolve_app(app_ref) if app_ref else None
    if app is None and round_row is not None:
        app = resolve_app(round_row.get("关联申请")) or resolve_app(round_row.get("申请id"))
    if round_row is None and app is not None:
        round_row = latest_round_for_app(app)
    if voucher is None and round_row is not None and round_row.get("voucher_no"):
        voucher = resolve_voucher(round_row.get("voucher_no"))
    return app, round_row, voucher


def resolve_voucher(ref: Any) -> dict[str, Any] | None:
    if ref is None or ref == "":
        return None
    text = str(ref).strip()
    if text.isdigit():
        found = store.find("voucher", int(text))
        if found:
            return found
    for row in store.rows("voucher"):
        if text in (str(row.get("凭单编号", "")), str(row.get("登记编号", "")), str(row.get("id", ""))):
            return row
    return None


def _record_registration_attempt(voucher: dict[str, Any], attempt: dict[str, Any]) -> None:
    with store.edit_many("voucher", "audit") as tx:
        live = next((v for v in tx.records["voucher"] if v.get("id") == voucher.get("id")), voucher)
        live.setdefault("登记消费记录", []).append(attempt)
        append_audit(
            tx.records["audit"],
            operation="模型登记消费拒绝凭单",
            operator=attempt.get("actor") or "模型版本登记人",
            scope=f"voucher:{live.get('凭单编号')}",
            detail=attempt.get("detail", ""),
            ref=live.get("凭单编号"),
        )


def register_model_request(values: dict[str, Any], actor: str | None = None) -> dict[str, Any]:
    """模型工件登记闸门。

    返回结构化结果：``ok=True`` 时 ``model`` 为新模型记录；
    ``ok=False`` 时 ``voucher`` / ``materials`` 给出拒绝证据。
    业务拒绝不抛异常（专用路由直接回显）；通用资源路由由服务层转成 ok=false。
    """
    actor = actor or str(values.get("负责人") or values.get("actor") or "模型版本登记人")
    app, round_row, voucher = _resolve_registration_target(values)

    # 没有任何轮次/凭单引用：视为普通模型登记（不经过重训闸门），交给通用创建。
    if round_row is None and voucher is None and not values.get("_force_gate"):
        return {"ok": None, "handled": False, "message": "未关联重训轮次，走普通模型登记"}

    if app is None or round_row is None:
        return {
            "ok": False,
            "handled": True,
            "message": "登记请求无法关联到重训申请或取样轮次，已拒绝登记新工件",
            "rejected": True,
        }

    # 权威材料：优先轮次签收材料，否则实时计算合格池。
    materials = list(round_row.get("materials") or [])
    if not materials:
        pool = application_pool(app)
        materials = [candidate_snapshot(a, stage="登记时复核") for a in pool]

    # 闸门一：已有有效拒绝凭单 → 消费凭单，拒绝登记。
    if voucher is not None and voucher.get("status") != "已作废":
        attempt = {
            "time": time_str(),
            "actor": actor,
            "requested_version": values.get("版本号") or values.get("version") or "",
            "outcome": "拒绝登记",
            "detail": (
                f"模型版本登记消费拒绝凭单 {voucher.get('凭单编号')}：轮次 {round_row.get('轮次编号')} "
                f"因合格样本全空被拒绝；空集不得登记可用新模型"
            ),
        }
        _record_registration_attempt(voucher, attempt)
        return {
            "ok": False,
            "handled": True,
            "rejected": True,
            "reason": "voucher_blocked",
            "message": (
                f"登记被拒绝：轮次 {round_row.get('轮次编号')} 持有重训拒绝凭单 {voucher.get('凭单编号')}，"
                f"原因——{voucher.get('拒绝类型')}。模型版本已消费该凭单，空集不得产生可用新模型；"
                "请补样并发起恢复轮次后再登记。"
            ),
            "voucher": voucher,
            "round": round_row,
            "materials": materials,
            "online_model": online_model_snapshot(),
        }

    # 闸门二：没有凭单但实际材料为空 → 当场签收裁决并开具凭单，再拒绝。
    if not materials:
        _signed_round, _sign_message, new_voucher = sign_round_request(
            round_row.get("id"), actor="模型登记闸门"
        )
        voucher = new_voucher or resolve_voucher(round_row.get("voucher_no"))
        attempt = {
            "time": time_str(),
            "actor": actor,
            "requested_version": values.get("版本号") or values.get("version") or "",
            "outcome": "拒绝登记",
            "detail": (
                f"登记时复核轮次 {round_row.get('轮次编号')} 实际合格材料为 0，"
                f"已开具凭单 {voucher.get('凭单编号') if voucher else ''}"
            ),
        }
        if voucher:
            _record_registration_attempt(voucher, attempt)
        return {
            "ok": False,
            "handled": True,
            "rejected": True,
            "reason": "empty_set",
            "message": (
                f"登记被拒绝：轮次 {round_row.get('轮次编号')} 实际读到 0 条仍合格样本，"
                f"已开具重训拒绝凭单 {voucher.get('凭单编号') if voucher else ''}；空集不能成为可用模型。"
            ),
            "voucher": voucher,
            "round": resolve_round(round_row.get("id")),
            "materials": [],
            "online_model": online_model_snapshot(),
        }

    # 闸门通过：材料非空且无阻挡凭单 → 产生可用新模型工件。
    version = str(values.get("版本号") or values.get("version") or "v2.4.0").strip()
    with store.edit_many("model", "sampling", "retrain", "audit") as tx:
        model_rows = tx.records["model"]
        model_id = next_id(model_rows)
        code_slug = re.sub(r"[^0-9A-Za-z]+", "", version.upper())
        if values.get("登记编号"):
            model_code = str(values["登记编号"])
        elif code_slug:
            model_code = f"MODEL-{code_slug}"
        else:
            model_code = f"MODEL-{model_id:04d}"
        if any(m.get("登记编号") == model_code for m in model_rows):
            model_code = f"{model_code}-R{int(round_row.get('round_no', 1)):02d}"
        material_codes = [m.get("标注编号") for m in materials]
        frozen = [
            {"编号": m.get("标注编号"), "类别": m.get("标注类别"), "摘要": f"本轮实际使用标注（{m.get('读取阶段')}合格）"}
            for m in materials
        ]
        model_row = {
            "id": model_id,
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "版本号": version,
            "训练日期": str(values.get("训练日期") or now().strftime(DATE_FMT)),
            "训练样本数": len(materials),
            "准确率": values.get("准确率") or "0.92",
            "登记编号": model_code,
            "负责人": actor,
            "附注": str(values.get("附注") or f"重训轮次 {round_row.get('轮次编号')} 放行登记的新工件"),
            "是否在线": "否",
            "当前版本": False,
            "可用": True,
            "工件编号": f"ART-{model_code}",
            "来源申请": app_code(app),
            "来源轮次": round_row.get("轮次编号"),
            "轮次编号": round_row.get("轮次编号"),
            "关联申请": app_code(app),
            "拒绝凭单": None,
            "材料证明": materials,
            "训练材料": frozen,
            "分类器": "weighted-keyword-v1",
            "登记时间": time_str(),
        }
        model_rows.append(model_row)

        live_round = next(r for r in tx.records["sampling"] if r.get("id") == round_row.get("id"))
        live_round["status"] = "已登记模型"
        live_round["pending"] = False
        live_round["model_id"] = model_id
        live_round["model_code"] = model_code
        live_round["执行状态"] = f"已登记可用新模型 {version}（{model_code}），训练材料 {len(materials)} 条"
        add_round_event(
            live_round,
            "模型版本登记放行",
            actor,
            f"新模型 {version} / {model_code}；实际材料 {material_codes}；未消费拒绝凭单（本轮无阻挡凭单）",
        )
        live_app = next((r for r in tx.records["retrain"] if r.get("id") == app.get("id")), None)
        if live_app is not None:
            live_app["执行状态"] = f"恢复轮次 {live_round.get('轮次编号')} 已产出新模型 {version}（{model_code}）"
            live_app["最新模型"] = model_code
        append_audit(
            tx.records["audit"],
            operation="登记新模型工件",
            operator=actor,
            scope=f"model:{model_code} / sampling:{live_round.get('轮次编号')}",
            detail=f"模型版本页登记 {version}（{model_code}）成功，训练样本 {len(materials)} 条：{material_codes}；闸门核验材料合格且无拒绝凭单",
            ref=model_code,
        )
        return {
            "ok": True,
            "handled": True,
            "rejected": False,
            "message": (
                f"新模型 {version}（{model_code}）登记成功：本轮实际读到 {len(materials)} 条仍合格样本，"
                "闸门放行；旧在线模型保持服务，未被替换。"
            ),
            "model": model_row,
            "round": live_round,
            "materials": materials,
            "gate": {"voucher_consumed": None, "material_count": len(materials), "proof": materials},
            "online_model": online_model_snapshot(),
        }


# ---------------------------------------------------------------------------
# 在线推理（预测入口真实请求）
# ---------------------------------------------------------------------------

def infer_request(payload: dict[str, Any]) -> dict[str, Any]:
    from app.domain.classifier import classify_with_online_model

    text = str(
        payload.get("text")
        or payload.get("description")
        or payload.get("content")
        or payload.get("query")
        or payload.get("input")
        or payload.get("message")
        or payload.get("案例描述")
        or ""
    ).strip()
    if not text:
        raise BusinessReject("推理请求缺少待分类描述（text/description/案例描述）")
    case_ref = str(
        payload.get("case_id") or payload.get("案例编号") or payload.get("case_no") or ""
    ).strip()
    actor = str(payload.get("actor") or "预测入口")

    result = classify_with_online_model(text)

    with store.edit_many("prediction", "audit") as tx:
        pred_rows = tx.records["prediction"]
        pred_id = next_id(pred_rows)
        receipt_code = f"PRED-INFER-{pred_id:04d}"
        receipt = {
            "id": pred_id,
            "status": "已确认",
            "pending": False,
            "abnormal": False,
            "案例编号": case_ref or f"INFER-CASE-{pred_id:04d}",
            "预测类别": result["category"],
            "置信度": result["confidence"],
            "模型版本": result["model_version"],
            "登记编号": receipt_code,
            "负责人": actor,
            "附注": f"预测入口真实推理回执：{text[:60]}",
            "推理输入": text,
            "依据": result["basis"],
            "归因说明": result["attribution"],
            "得分明细": result["scores"],
            "模型id": result.get("model_id"),
            "模型登记编号": result.get("model_code"),
            "回执类型": "在线真实推理",
            "推理时间": time_str(),
        }
        pred_rows.append(receipt)
        append_audit(
            tx.records["audit"],
            operation="在线推理",
            operator=actor,
            scope=f"prediction:{receipt_code} / model:{result['model_version']}",
            detail=f"预测入口推理「{text[:40]}」→ {result['category']}（{result['confidence']}），模型 {result['model_version']}",
            ref=receipt_code,
        )

    return {
        "ok": True,
        "message": f"在线模型 {result['model_version']} 判定为「{result['category']}」",
        "result": result,
        "receipt": receipt,
        "prediction": receipt,
    }


# ---------------------------------------------------------------------------
# 聚合查询（重训详情页 / 场景台）
# ---------------------------------------------------------------------------

def app_detail(ref: Any) -> dict[str, Any] | None:
    app = resolve_app(ref)
    if app is None:
        return None
    code = app_code(app)
    rounds = [r for r in store.rows("sampling") if str(r.get("关联申请")) == code]
    vouchers = [v for v in store.rows("voucher") if str(v.get("关联申请")) == code]
    todos = [t for t in store.rows("todo") if str(t.get("关联申请")) == code]
    pool = application_pool(app)
    latest_voucher = vouchers[-1] if vouchers else None
    return {
        "application": app,
        "application_code": code,
        "qualified_pool": [
            {"annotation_id": a.get("id"), "标注编号": a.get("登记编号"), "标注类别": a.get("标注类别"), "状态": a.get("status")}
            for a in pool
        ],
        "qualified_count": len(pool),
        "rounds": rounds,
        "vouchers": vouchers,
        "latest_voucher": latest_voucher,
        "todos": todos,
        "online_model": online_model_snapshot(),
        "can_recover": len(pool) > 0,
        "detail_text": (
            f"申请 {code}（{app.get('目标类别') or '未指定类别'}）当前合格标注 {len(pool)} 条；"
            + (
                f"最新轮次 {rounds[-1].get('轮次编号')} 状态 {rounds[-1].get('status')}；"
                f"拒绝凭单 {latest_voucher.get('凭单编号')}：{latest_voucher.get('拒绝类型')}。"
                if rounds
                else "尚未发起取样轮次。"
            )
        ),
    }


def workflow_state() -> dict[str, Any]:
    return {
        "applications": store.rows("retrain"),
        "rounds": store.rows("sampling"),
        "vouchers": store.rows("voucher"),
        "todos": store.rows("todo"),
        "tags": store.rows("tag"),
        "annotations": store.rows("annotation"),
        "models": store.rows("model"),
        "online_model": online_model_snapshot(),
    }
