"""业务路由汇总：专用接续流程路由先注册，通用资源路由兜底。"""
from __future__ import annotations

from app.routers import resource, workflow

# 顺序敏感：workflow 中含 /api/model/current、/api/voucher/{vno} 等
# 可能与通用动态路径同形的固定路由，必须先于 resource 注册。
ROUTERS = [workflow, resource]
