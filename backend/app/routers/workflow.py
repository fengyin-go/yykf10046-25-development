"""重训空集接续场景的专用接口。

通用资源路由（``/api/{module}`` 与 ``/api/{module}/{id}/actions``）已经承载
大部分动作；本路由提供语义化、带完整证据结构的端点，供场景脚本与前端接续台调用。
所有业务失败沿用本项目约定：HTTP 200 + ``ok=false``（或显式 ``rejected=true``）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.domain import workflow
from app.domain.classifier import current_online_model
from app.domain.errors import BusinessReject

router = APIRouter(prefix="/api", tags=["重训接续流程"])


async def _body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _ok(message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": True, "message": message, **extra}


def _reject(message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "message": message, **extra}


# ---------------------------------------------------------------------------
# 在线推理（预测入口）
# ---------------------------------------------------------------------------

@router.post("/prediction/infer")
@router.post("/predict/infer")
@router.post("/infer")
@router.post("/inference")
async def infer(request: Request) -> dict[str, Any]:
    body = await _body(request)
    try:
        return workflow.infer_request(body)
    except BusinessReject as exc:
        return _reject(exc.message, data=exc.payload)


@router.get("/model/current")
@router.get("/models/current")
def current_model() -> dict[str, Any]:
    model = current_online_model()
    if model is None:
        return _reject("当前没有可服务的在线模型版本")
    return _ok(
        f"当前在线模型 {model.get('版本号')}（{model.get('登记编号')}）可服务",
        model=model,
        online_model=workflow.online_model_snapshot(),
    )


# ---------------------------------------------------------------------------
# 重训申请详情 / 聚合状态
# ---------------------------------------------------------------------------

@router.get("/workflow/state")
def workflow_state() -> dict[str, Any]:
    return _ok("重训接续场景状态", state=workflow.workflow_state())


@router.get("/retrain/{ref}/detail")
def retrain_detail(ref: str) -> dict[str, Any]:
    detail = workflow.app_detail(ref)
    if detail is None:
        return _reject(f"重训申请 {ref} 不存在")
    return _ok("重训详情", detail=detail)


@router.get("/retrain/{ref}/vouchers")
def retrain_vouchers(ref: str) -> dict[str, Any]:
    detail = workflow.app_detail(ref)
    if detail is None:
        return _reject(f"重训申请 {ref} 不存在")
    return _ok("申请的拒绝凭单列表", vouchers=detail["vouchers"], latest=detail["latest_voucher"])


# ---------------------------------------------------------------------------
# 重训动作（语义别名，等价于通用 action 端点）
# ---------------------------------------------------------------------------

@router.post("/retrain/{ref}/confirm")
async def confirm_retrain(ref: str, request: Request) -> dict[str, Any]:
    body = await _body(request)
    try:
        _app, round_row, message = workflow.confirm_retrain_request(
            ref, actor=body.get("actor") or body.get("operator"), remark=body.get("remark")
        )
    except BusinessReject as exc:
        return _reject(exc.message, data=exc.payload)
    if round_row is None:
        return _reject(message)
    return _ok(message, round=round_row)


@router.post("/retrain/{ref}/todo")
async def create_todo(ref: str, request: Request) -> dict[str, Any]:
    body = await _body(request)
    todo, message, _created = workflow.create_todo_request(
        ref, actor=body.get("actor"), title=body.get("title") or body.get("事项")
    )
    if todo is None:
        return _reject(message)
    return _ok(message, todo=todo)


@router.post("/retrain/{ref}/recover")
async def recover_retrain(ref: str, request: Request) -> dict[str, Any]:
    body = await _body(request)
    try:
        _app, round_row, message = workflow.recover_request(ref, actor=body.get("actor"))
    except BusinessReject as exc:
        return _reject(exc.message, data=exc.payload)
    return _ok(message, round=round_row)


# ---------------------------------------------------------------------------
# 取样轮次
# ---------------------------------------------------------------------------

@router.get("/sampling/{ref}")
def round_detail(ref: str) -> dict[str, Any]:
    round_row = workflow.resolve_round(ref)
    if round_row is None:
        return _reject(f"取样轮次 {ref} 不存在")
    app = workflow.resolve_app(round_row.get("关联申请"))
    return _ok(
        "取样轮次详情",
        round=round_row,
        materials=round_row.get("materials", []),
        candidates=round_row.get("candidates", []),
        receipt=round_row.get("receipt"),
        revocations=round_row.get("revocations", []),
        events=round_row.get("events", []),
        app=app,
        voucher=workflow.resolve_voucher(round_row.get("voucher_no")) if round_row.get("voucher_no") else None,
    )


@router.get("/sampling/{ref}/materials")
def round_materials(ref: str) -> dict[str, Any]:
    round_row = workflow.resolve_round(ref)
    if round_row is None:
        return _reject(f"取样轮次 {ref} 不存在")
    materials = round_row.get("materials") or []
    if not materials and round_row.get("candidates"):
        # 未签收时给出候选阶段证据（含读取时刻合格性证明）。
        materials = round_row.get("candidates")
    return _ok(
        f"轮次 {round_row.get('轮次编号')} 实际读取材料 {len(materials)} 条",
        round_code=round_row.get("轮次编号"),
        status=round_row.get("status"),
        material_count=len(materials),
        materials=materials,
        candidates=round_row.get("candidates", []),
    )


@router.post("/sampling/{ref}/claim")
async def claim_round(ref: str, request: Request) -> dict[str, Any]:
    body = await _body(request)
    round_row, message = workflow.claim_round_request(ref, actor=body.get("actor") or "独立执行器")
    if round_row is None:
        return _reject(message)
    return _ok(message, round=round_row, candidates=round_row.get("candidates", []))


@router.post("/sampling/{ref}/receipt/send")
async def send_receipt(ref: str, request: Request) -> dict[str, Any]:
    body = await _body(request)
    round_row, message, delivery = workflow.send_receipt_request(
        ref, actor=body.get("actor") or "取样执行器"
    )
    if round_row is None:
        return _reject(message)
    return _ok(message, round=round_row, delivery=delivery, receipt=round_row.get("receipt"))


@router.post("/sampling/{ref}/receipt/resend")
@router.post("/sampling/{ref}/receipt/supplement")
@router.post("/sampling/{ref}/receipt/补交")
async def resend_receipt(ref: str, request: Request) -> dict[str, Any]:
    body = await _body(request)
    round_row, message, delivery = workflow.resend_receipt_request(
        ref, actor=body.get("actor") or "取样执行器"
    )
    if round_row is None:
        return _reject(message)
    return _ok(message, round=round_row, delivery=delivery, receipt=round_row.get("receipt"))


@router.post("/sampling/{ref}/sign")
@router.post("/sampling/{ref}/sign-off")
async def sign_round(ref: str, request: Request) -> dict[str, Any]:
    body = await _body(request)
    round_row, message, voucher = workflow.sign_round_request(
        ref, actor=body.get("actor") or "取样签收人"
    )
    if round_row is None:
        return _reject(message)
    return _ok(message, round=round_row, voucher=voucher, materials=round_row.get("materials", []))


# ---------------------------------------------------------------------------
# 标注撤销（语义别名，等价于 annotation 动作「撤回记录」）
# ---------------------------------------------------------------------------

@router.post("/annotation/{ref}/revoke")
async def revoke_annotation(ref: str, request: Request) -> dict[str, Any]:
    body = await _body(request)
    anno, message, detail = workflow.revoke_annotation_request(
        ref, actor=body.get("actor"), remark=body.get("remark")
    )
    if anno is None:
        return _reject(message)
    return _ok(message, annotation=anno, **(detail or {}))


# ---------------------------------------------------------------------------
# 拒绝凭单查询
# ---------------------------------------------------------------------------

@router.get("/workflow/vouchers")
@router.get("/voucher")
def list_vouchers(retrain_id: str | None = None, application: str | None = None) -> dict[str, Any]:
    rows = workflow.store.rows("voucher")
    if retrain_id:
        app = workflow.resolve_app(retrain_id)
        code = workflow.app_code(app) if app else str(retrain_id)
        rows = [v for v in rows if str(v.get("关联申请")) == code]
    if application:
        rows = [v for v in rows if str(v.get("关联申请")) == application]
    # 同时兼容通用分页契约（items/total）与场景脚本的 vouchers 字段。
    return {
        "ok": True,
        "message": "重训拒绝凭单列表",
        "items": rows,
        "vouchers": rows,
        "total": len(rows),
        "page": 1,
        "size": 200,
    }


@router.get("/workflow/voucher/{vno}")
@router.get("/voucher/{vno}")
def get_voucher(vno: str) -> dict[str, Any]:
    voucher = workflow.resolve_voucher(vno)
    if voucher is None:
        return _reject(f"重训拒绝凭单 {vno} 不存在")
    return _ok("重训拒绝凭单", voucher=voucher, item=voucher)


# ---------------------------------------------------------------------------
# 模型工件登记（消费拒绝凭单的闸门）
# ---------------------------------------------------------------------------

@router.post("/model/register")
@router.post("/models/register")
async def register_model(request: Request) -> dict[str, Any]:
    body = await _body(request)
    outcome = workflow.register_model_request(body, actor=body.get("actor"))
    if outcome.get("ok") is True:
        return outcome
    return outcome  # ok=false + rejected/voucher/materials 证据，HTTP 200


# ---------------------------------------------------------------------------
# 标签登记（显式语义端点；通用 POST /api/tag 同样可用）
# ---------------------------------------------------------------------------

@router.post("/tag/add")
async def add_tag(request: Request) -> dict[str, Any]:
    body = await _body(request)
    tag, missing = workflow.add_tag_request(body)
    if missing:
        return _reject(f"缺少必填字段：{'、'.join(missing)}")
    return _ok(f"标签建议已登记（{tag.get('登记编号')}），未改动任何补样待办", tag=tag)
