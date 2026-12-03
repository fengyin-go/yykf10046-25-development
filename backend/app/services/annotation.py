"""标注样本领域服务。

普通登记/状态流转复用基类；「撤回记录」是样本耗尽链路的起点，
改走领域编排：更新标注状态、写撤销审计、把撤销事件挂到受影响取样轮次，
并记录撤销后申请的合格样本数（用于凭单定位是哪次撤销耗尽样本）。
"""
from __future__ import annotations

from typing import Any

from app.domain import workflow
from app.services.base import BaseModuleService


class AnnotationService(BaseModuleService):
    MODULE = "annotation"
    ENTITY = "标注样本"
    OPERATION_TERM = "确认标注"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "案例编号",
        "标注类别",
        "标注人员",
        "标注日期",
        "登记编号",
        "负责人",
        "附注",
        "关联申请",
        "合格",
        "目标类别",
    ]
    REQUIRED_FIELDS = ["案例编号", "标注类别", "标注人员"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认标注": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is not None:
            # 新标注默认按合格口径管理；显式传入「合格=否/待核」时保留。
            entry.setdefault("合格", "是")
            entry.setdefault("质量结论", "合格")
            if not entry.get("关联申请"):
                # 按案例编号反查案例所属申请，保证通用登记也能进入申请样本池。
                case_code = str(entry.get("案例编号") or "")
                for case in workflow.store.rows("case"):
                    if str(case.get("登记编号") or "") == case_code or str(case.get("案例编号") or "") == case_code:
                        if case.get("关联申请"):
                            entry["关联申请"] = case["关联申请"]
                        if case.get("目标类别") and not entry.get("目标类别"):
                            entry["目标类别"] = case["目标类别"]
                        break
        return entry, missing

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: Any | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "撤回记录":
            actor = getattr(payload, "actor", None) if payload is not None else None
            remark = getattr(payload, "remark", None) if payload is not None else None
            _anno, message, _detail = workflow.revoke_annotation_request(
                entry_id, actor=actor, remark=remark
            )
            return self.get_entry(entry_id), message
        return super().run_action(entry_id, action, payload)
