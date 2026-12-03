"""可解释文本分类器：以在线模型版本为边界，用关键词权重 + 冻结训练材料归因。

这是一个确定性的本地分类器（无外部模型/网络依赖），用来保证：
* 在线模型在重训空集处置与恢复期间始终可用；
* 每次推理都能返回模型版本、真实类别、置信度与可核对的判定依据；
* 推理结果会作为预测回执落库，回执里保留旧模型版本与类别。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.store import store


def _to_float(value: Any, default: float = 1.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def current_online_model(models: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """返回当前对外服务的在线模型版本。

    优先取显式 ``是否在线=是`` / ``当前版本=True`` 的已确认版本；
    否则回退到最近一个已确认模型。重训被拒不会改动在线指针。
    """
    rows = models if models is not None else store.rows("model")
    for row in rows:
        if row.get("status") != "已确认":
            continue
        if str(row.get("是否在线", "")).strip() == "是" or row.get("当前版本") is True:
            return row
    confirmed = [row for row in rows if row.get("status") == "已确认"]
    if confirmed:
        return sorted(confirmed, key=lambda r: str(r.get("训练日期", "")), reverse=True)[0]
    return None


class AttributionClassifier:
    """绑定某个模型版本的加权关键词归因分类器。"""

    def __init__(self, model: dict[str, Any]):
        self.model = model
        self.version = str(model.get("版本号") or model.get("登记编号") or "unknown")
        self.model_code = str(model.get("登记编号") or "")
        self.keywords = [
            row for row in store.rows("keyword") if row.get("status") == "已确认"
        ]
        self.categories = {
            str(row.get("类别名称")): row
            for row in store.rows("category")
            if row.get("status") == "已确认" and row.get("类别名称")
        }
        # 在线模型工件里冻结的训练材料快照（不随标注事后撤回而改变）。
        self.frozen_materials = list(model.get("训练材料") or [])

    def classify(self, text: str) -> dict[str, Any]:
        text = (text or "").strip()
        scores: dict[str, float] = defaultdict(float)
        hits: list[dict[str, Any]] = []

        for kw in self.keywords:
            term = str(kw.get("关键词") or "").strip()
            if not term or term not in text:
                continue
            category = str(kw.get("映射类别") or "").strip()
            weight = _to_float(kw.get("权重系数"), 1.0)
            scores[category] += weight
            hits.append(
                {
                    "类型": "关键词命中",
                    "关键词": term,
                    "映射类别": category,
                    "权重": weight,
                    "匹配方式": kw.get("匹配模式") or "包含",
                    "关键词登记编号": kw.get("登记编号"),
                    "依据说明": f"描述中出现「{term}」，按关键词映射计入「{category}」类别，权重 {weight:g}",
                }
            )

        # 分类树判定说明中的类别词提供弱证据（取类别名本身）。
        for category, cat_row in self.categories.items():
            if category and category in text:
                scores[category] += 1.0
                hits.append(
                    {
                        "类型": "类别词命中",
                        "关键词": category,
                        "映射类别": category,
                        "权重": 1.0,
                        "匹配方式": "类别名称包含",
                        "关键词登记编号": cat_row.get("登记编号"),
                        "依据说明": f"描述直接出现类别名「{category}」",
                    }
                )

        if scores:
            category = max(scores.items(), key=lambda kv: (kv[1], kv[0]))[0]
            best_score = scores[category]
            # 线性映射到置信度：明确描述（多关键词命中）落在 90+。
            confidence = round(min(98.6, max(62.0, 58.0 + best_score * 3.2)), 1)
        else:
            category = "未分类"
            confidence = 35.0
            best_score = 0.0

        category_hits = [hit for hit in hits if hit.get("映射类别") == category]
        supporting = [
            material
            for material in self.frozen_materials
            if str(material.get("类别", "")) == category
        ]
        basis: list[dict[str, Any]] = []
        basis.extend(category_hits)
        for material in supporting:
            basis.append(
                {
                    "类型": "模型训练材料",
                    "材料编号": material.get("编号"),
                    "类别": material.get("类别"),
                    "摘要": material.get("摘要"),
                    "依据说明": f"在线模型 {self.version} 的冻结训练材料 {material.get('编号')}：{material.get('摘要')}",
                }
            )

        reason_parts = [hit["依据说明"] for hit in category_hits[:4]]
        if supporting:
            reason_parts.append(f"与在线模型 {self.version} 训练材料中的同类样例一致")
        attribution = (
            f"在线模型 {self.version}（{self.model_code}）依据 {len(category_hits)} 条关键词映射"
            + (f"及 {len(supporting)} 条训练材料" if supporting else "")
            + f"，判定为「{category}」；"
            + "；".join(reason_parts)
            if reason_parts
            else f"在线模型 {self.version} 未命中高权重特征，暂判为「{category}」，建议人工复核。"
        )

        return {
            "model_version": self.version,
            "model_code": self.model_code,
            "model_id": self.model.get("id"),
            "category": category,
            "predicted_category": category,
            "confidence": confidence,
            "score": round(best_score, 2),
            "scores": {k: round(v, 2) for k, v in sorted(scores.items(), key=lambda kv: -kv[1])},
            "hits": hits,
            "basis": basis,
            "attribution": attribution,
            "threshold": _to_float(self.model.get("阈值"), 0.5),
        }


def classify_with_online_model(text: str, model: dict[str, Any] | None = None) -> dict[str, Any]:
    """用当前在线模型对文本做一次真实推理。"""
    online = model or current_online_model()
    if online is None:
        raise RuntimeError("当前没有可服务的在线模型版本")
    return AttributionClassifier(online).classify(text)
