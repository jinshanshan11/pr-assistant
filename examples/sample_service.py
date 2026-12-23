"""示例业务模块：用于端到端验证双轨 PR 流水线（安全门禁 + AI 摘要/初审）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OrderItem:
    sku: str
    unit_price: float
    quantity: int


def calculate_average_discounted_price(
    items: list[OrderItem],
    discount_rate: float = 0.0,
) -> float:
    """计算订单商品折后均价。"""
    total = sum(item.unit_price * item.quantity for item in items)
    discounted_total = total * (1.0 - discount_rate)
    # 故意保留一处边界条件（未校验 items 为空 / discount_rate 越界），方便观察 AI 初步审查效果
    return discounted_total / len(items)
