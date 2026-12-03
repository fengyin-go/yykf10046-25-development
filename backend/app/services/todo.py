"""补样待办领域服务：为空集重训申请补发合格标注的跟进事项。

待办只能通过认领/完成等显式动作或恢复轮次成功来关闭；
给其他申请添加标签不会影响本模块记录。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class TodoService(BaseModuleService):
    MODULE = "todo"
    ENTITY = "补样待办"
    OPERATION_TERM = "完成补样"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "待办编号",
        "关联申请",
        "事项",
        "目标类别",
        "优先级",
        "处理状态",
        "负责人",
        "截止时间",
        "来源凭单",
        "附注",
    ]
    REQUIRED_FIELDS = ["待办编号", "关联申请", "事项"]
    STATUS_ORDER = ["待处理", "处理中", "已完成", "已关闭"]
    ACTION_RULES = {
        "认领待办": "处理中",
        "完成补样": "已完成",
        "关闭待办": "已关闭",
    }
    NEGATIVE_ACTIONS = ["关闭待办"]

    def _run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry, message = super()._run_action(entry_id, action, payload)
        if entry is not None and action in ("完成补样", "关闭待办"):
            entry["pending"] = False
            entry["处理状态"] = entry["status"]
        if entry is not None and action == "认领待办":
            entry["处理状态"] = "处理中"
        return entry, message
