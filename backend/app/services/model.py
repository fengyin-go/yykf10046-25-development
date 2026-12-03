"""模型版本领域服务。

普通版本登记走基类骨架；当登记内容关联重训轮次/拒绝凭单时，
必须经过 ``workflow.register_model_request`` 闸门：

* 轮次持有有效「重训拒绝凭单」→ 消费凭单并拒绝登记，不产生模型；
* 轮次实际合格材料为空 → 当场开具凭单并拒绝；
* 材料非空且无阻挡凭单 → 才创建「可用」新模型工件。
"""
from __future__ import annotations

from typing import Any

from app.domain import workflow
from app.domain.errors import BusinessReject
from app.services.base import BaseModuleService


class ModelService(BaseModuleService):
    MODULE = "model"
    ENTITY = "模型版本"
    OPERATION_TERM = "确认模型"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "版本号",
        "训练日期",
        "训练样本数",
        "准确率",
        "登记编号",
        "负责人",
        "附注",
        "轮次编号",
        "拒绝凭单",
        "关联申请",
        "是否在线",
    ]
    REQUIRED_FIELDS = ["版本号", "训练日期", "训练样本数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认模型": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # 这些字段或附注里的编码出现时，视为「登记重训产出」，必须过闸门。
    GATE_KEYS = (
        "轮次编号",
        "round_id",
        "round_no",
        "round",
        "拒绝凭单",
        "voucher_no",
        "voucher",
        "retrain_id",
        "rid",
        "关联申请",
        "申请编号",
    )

    def _references_workflow(self, values: dict[str, Any]) -> bool:
        for key in self.GATE_KEYS:
            if str(values.get(key) or "").strip():
                return True
        blob = " ".join(str(values.get(k, "")) for k in ("附注", "备注", "note"))
        return bool(
            workflow.re.search(r"RND-[0-9A-Za-z一-鿿\-]+?R\d{2}", blob)
            or workflow.re.search(r"RJ-[0-9A-Za-z一-鿿\-]+?R\d{2}", blob)
        )

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        if not self._references_workflow(values):
            return super().create_entry(values)

        actor = str(values.get("actor") or values.get("负责人") or "模型版本登记人")
        outcome = workflow.register_model_request(values, actor=actor)
        if outcome.get("ok") is True:
            return outcome["model"], []
        # 业务拒绝：凭单/审计等证据已在编排内提交，这里把拒绝原因交给路由。
        raise BusinessReject(outcome.get("message", "模型版本登记被拒绝"), payload=outcome)
