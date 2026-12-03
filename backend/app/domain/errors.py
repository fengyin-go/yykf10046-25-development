"""领域层共享异常：业务校验未通过时由路由统一转成 ``ok=false`` 回执。"""
from __future__ import annotations


class BusinessReject(Exception):
    """业务规则拒绝（例如空集轮次不得登记新模型）。

    ``payload`` 可携带结构化证据（拒绝凭单、轮次材料等），供调用方展示。
    """

    def __init__(self, message: str, payload: dict | None = None):
        super().__init__(message)
        self.message = message
        self.payload = payload or {}
