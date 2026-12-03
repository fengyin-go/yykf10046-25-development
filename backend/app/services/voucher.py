"""重训拒绝凭单领域服务：凭单由空集裁决自动开具，支持复核/归档流转。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class VoucherService(BaseModuleService):
    MODULE = "voucher"
    ENTITY = "重训拒绝凭单"
    OPERATION_TERM = "复核凭单"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "凭单编号",
        "关联申请",
        "轮次编号",
        "拒绝类型",
        "拒绝原因",
        "耗尽撤销",
        "在线模型",
        "可再办时间",
        "状态",
        "负责人",
        "附注",
    ]
    REQUIRED_FIELDS = ["凭单编号", "关联申请", "拒绝原因"]
    STATUS_ORDER = ["已开具", "已复核", "已归档"]
    ACTION_RULES = {
        "复核凭单": "已复核",
        "归档凭单": "已归档",
    }
    NEGATIVE_ACTIONS = []
