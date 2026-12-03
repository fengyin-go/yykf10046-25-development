"""标签建议领域服务。

标签登记只写 ``tag`` 与审计；即使标签关联到另一个申请（APP-B），
也不会关闭或改动原申请（APP-A）的补样待办——待办只由补样恢复流程关闭。
"""
from __future__ import annotations

from typing import Any

from app.domain import workflow
from app.services.base import BaseModuleService


class TagService(BaseModuleService):
    MODULE = "tag"
    ENTITY = "标签建议"
    OPERATION_TERM = "确认建议"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "案例编号",
        "建议标签",
        "关联案例",
        "生成时间",
        "登记编号",
        "负责人",
        "附注",
        "关联申请",
    ]
    REQUIRED_FIELDS = ["案例编号", "建议标签"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认建议": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        return workflow.add_tag_request(values)
