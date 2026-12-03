"""重训触发领域服务。

通用字段/状态骨架来自基类；本模块额外承载空集接续主线的动作分派：
确认重训（发起取样轮次）、创建补样待办、补样后恢复重训。
所有跨模块编排都在 ``app.domain.workflow`` 中以原子事务完成。
"""
from __future__ import annotations

from typing import Any

from app.domain import workflow
from app.services.base import BaseModuleService


class RetrainService(BaseModuleService):
    MODULE = "retrain"
    ENTITY = "重训申请"
    OPERATION_TERM = "确认重训"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "触发原因",
        "触发时间",
        "新增样本数",
        "执行状态",
        "申请编号",
        "目标类别",
        "关联案例",
        "登记编号",
        "负责人",
        "附注",
    ]
    REQUIRED_FIELDS = ["触发原因", "触发时间", "新增样本数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认重训": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "创建补样待办": "待处理",
        "恢复重训": "已确认",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    # 走重训接续编排的动作。
    WORKFLOW_ACTIONS = {"确认重训", "创建补样待办", "恢复重训"}

    @staticmethod
    def _actor(payload: Any | None, fallback: str) -> str:
        if payload is not None:
            actor = getattr(payload, "actor", None)
            if not actor and hasattr(payload, "model_dump"):
                actor = payload.model_dump().get("actor")
            if actor:
                return str(actor)
        return fallback

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "确认重训":
            actor = self._actor(payload, "负责人")
            _app, round_row, message = workflow.confirm_retrain_request(
                entry_id, actor=actor, remark=getattr(payload, "remark", None)
            )
            return self.get_entry(entry_id), message
        if action == "创建补样待办":
            actor = self._actor(payload, "负责人")
            todo, message, _created = workflow.create_todo_request(entry_id, actor=actor)
            return self.get_entry(entry_id), message
        if action == "恢复重训":
            actor = self._actor(payload, "负责人")
            app, round_row, message = workflow.recover_request(entry_id, actor=actor)
            return self.get_entry(entry_id), message
        return super().run_action(entry_id, action, payload)
