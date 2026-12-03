"""取样轮次领域服务：候选领取、回执发送/补交、确切签收的动作分派。"""
from __future__ import annotations

from typing import Any

from app.domain import workflow
from app.services.base import BaseModuleService


class SamplingService(BaseModuleService):
    MODULE = "sampling"
    ENTITY = "取样轮次"
    OPERATION_TERM = "签收取样"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "轮次编号",
        "关联申请",
        "目标类别",
        "执行状态",
        "候选数",
        "有效样本数",
        "回执状态",
        "独立执行器",
        "签收时间",
        "登记编号",
        "负责人",
        "附注",
    ]
    REQUIRED_FIELDS = ["轮次编号", "关联申请"]
    STATUS_ORDER = [
        "待领取",
        "候选已领取",
        "取样中",
        "样本耗尽已拒绝",
        "取样完成待训练",
        "已登记模型",
    ]
    ACTION_RULES = {
        "领取候选": "候选已领取",
        "发送回执": "取样中",
        "补交回执": "取样中",
        "签收取样": "取样完成待训练",
        "确认签收": "取样完成待训练",
    }
    NEGATIVE_ACTIONS = []

    WORKFLOW_ACTIONS = {
        "领取候选": "claim",
        "发送回执": "send",
        "补交回执": "resend",
        "签收取样": "sign",
        "确认签收": "sign",
    }

    @staticmethod
    def _actor(payload: Any | None, fallback: str) -> str:
        actor = getattr(payload, "actor", None) if payload is not None else None
        return str(actor or fallback)

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        kind = self.WORKFLOW_ACTIONS.get(action)
        if kind == "claim":
            _round, message = workflow.claim_round_request(
                entry_id, actor=self._actor(payload, "独立执行器")
            )
            return self.get_entry(entry_id), message
        if kind == "send":
            _round, message, _delivery = workflow.send_receipt_request(
                entry_id, actor=self._actor(payload, "取样执行器")
            )
            return self.get_entry(entry_id), message
        if kind == "resend":
            _round, message, _delivery = workflow.resend_receipt_request(
                entry_id, actor=self._actor(payload, "取样执行器")
            )
            return self.get_entry(entry_id), message
        if kind == "sign":
            _round, message, _voucher = workflow.sign_round_request(
                entry_id, actor=self._actor(payload, "取样签收人")
            )
            return self.get_entry(entry_id), message
        return super().run_action(entry_id, action, payload)
