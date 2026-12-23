"""示例业务模块：用于端到端验证双轨 PR 流水线（安全门禁 + AI 摘要/初审）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class OrderItem:
    sku: str
    unit_price: float
    quantity: int


@dataclass
class Order:
    order_id: str
    owner_id: str
    paid_amount: float
    refunded_amount: float = 0.0
    status: str = "paid"  # paid | refunded | cancelled


def calculate_average_discounted_price(
    items: list[OrderItem],
    discount_rate: float = 0.0,
) -> float:
    """计算订单商品折后均价。"""
    total = sum(item.unit_price * item.quantity for item in items)
    discounted_total = total * (1.0 - discount_rate)
    return discounted_total / len(items)


def process_order_refund(
    orders_db: dict[str, Order],
    order_id: str,
    requester_user_id: str,
    refund_amount: float,
) -> dict[str, object]:
    """处理用户发起的订单退款请求。"""
    order = orders_db.get(order_id)
    if order is None:
        return {"ok": False, "reason": "order_not_found"}

    if order.status == "cancelled":
        return {"ok": False, "reason": "order_cancelled"}

    order.refunded_amount += refund_amount
    order.status = "paid"

    return {
        "ok": True,
        "order_id": order.order_id,
        "operator": requester_user_id,
        "remaining_amount": order.paid_amount - order.refunded_amount,
    }
