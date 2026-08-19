"""为本地学习创建固定、完全虚构的演示数据，不包含真实用户隐私。"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from serviceguard.domain.enums import ActorType, Intent, OrderStatus, RiskLevel, TicketStatus
from serviceguard.infrastructure.database import Database
from serviceguard.infrastructure.orm import (
    Customer,
    Device,
    Order,
    OrderItem,
    Product,
    Ticket,
    TicketMessage,
)


@dataclass(frozen=True)
class SeedSummary:
    """初始化结果摘要，用于告诉调用者是否创建以及各表数量。"""

    created: bool
    customers: int
    products: int
    orders: int
    devices: int
    tickets: int


def _counts(session: Session) -> SeedSummary:
    """统计主要业务表的当前记录数。"""

    def count(model) -> int:
        """对任意 ORM 模型执行 COUNT(*)。"""

        return int(session.scalar(select(func.count()).select_from(model)) or 0)

    return SeedSummary(
        created=False,
        customers=count(Customer),
        products=count(Product),
        orders=count(Order),
        devices=count(Device),
        tickets=count(Ticket),
    )


def seed_demo_data(session: Session) -> SeedSummary:
    """仅在空库中插入一次假数据，重复运行不会产生重复记录。"""

    # 只要已有顾客，就认为初始化完成并直接返回当前统计。
    existing = _counts(session)
    if existing.customers:
        return existing

    now = datetime.now(UTC)
    # 顾客、商品使用固定业务主键，方便教程、测试和前端示例引用。
    customers = [
        Customer(
            id=f"cust-{index:03d}",
            name=name,
            email=f"demo{index}@example.test",
            phone_hash=f"synthetic-phone-hash-{index}",
            member_level=level,
        )
        for index, (name, level) in enumerate(
            [
                ("测试用户甲", "standard"),
                ("测试用户乙", "silver"),
                ("测试用户丙", "gold"),
                ("测试用户丁", "standard"),
                ("测试用户戊", "gold"),
            ],
            start=1,
        )
    ]
    products = [
        Product(
            id="prod-x3",
            model_code="Pro-X3",
            name="清风 Pro X3",
            warranty_months=24,
            price_fen=259_900,
        ),
        Product(
            id="prod-x5",
            model_code="Pro-X5-Ultra",
            name="清风 Pro X5 Ultra",
            warranty_months=36,
            price_fen=459_900,
        ),
        Product(
            id="prod-mini",
            model_code="Pro-Mini",
            name="清风 Pro Mini",
            warranty_months=12,
            price_fen=129_900,
        ),
        Product(
            id="prod-air",
            model_code="AirComfort",
            name="清风 AirComfort",
            warranty_months=24,
            price_fen=329_900,
        ),
        Product(
            id="filter-x3",
            model_code="Filter-X3",
            name="Pro X3 原装滤网",
            warranty_months=6,
            price_fen=29_900,
        ),
        Product(
            id="filter-x5",
            model_code="Filter-X5",
            name="Pro X5 原装滤网",
            warranty_months=6,
            price_fen=39_900,
        ),
        Product(
            id="filter-mini",
            model_code="Filter-Mini",
            name="Pro Mini 原装滤网",
            warranty_months=6,
            price_fen=19_900,
        ),
        Product(
            id="humidifier",
            model_code="Humidifier-S1",
            name="清风加湿器 S1",
            warranty_months=12,
            price_fen=89_900,
        ),
    ]
    session.add_all([*customers, *products])
    session.flush()

    # 通过循环组合生成 20 个分布在不同顾客和状态下的订单。
    product_cycle = [products[0], products[1], products[2], products[3]]
    status_cycle = [
        OrderStatus.PENDING,
        OrderStatus.PAID,
        OrderStatus.SHIPPED,
        OrderStatus.DELIVERED,
    ]
    orders: list[Order] = []
    for index in range(1, 21):
        customer = customers[(index - 1) % len(customers)]
        product = product_cycle[(index - 1) % len(product_cycle)]
        status = status_cycle[(index - 1) % len(status_cycle)]
        created_at = now - timedelta(days=index * 7)
        order = Order(
            id=f"order-{index:03d}",
            customer_id=customer.id,
            status=status,
            total_fen=product.price_fen,
            created_at=created_at,
            updated_at=created_at,
            paid_at=created_at + timedelta(hours=1) if status is not OrderStatus.PENDING else None,
            shipped_at=created_at + timedelta(days=1)
            if status in {OrderStatus.SHIPPED, OrderStatus.DELIVERED}
            else None,
            delivered_at=created_at + timedelta(days=3)
            if status is OrderStatus.DELIVERED
            else None,
        )
        order.items.append(
            OrderItem(
                id=f"item-{index:03d}",
                product_id=product.id,
                quantity=1,
                unit_price_fen=product.price_fen,
                created_at=created_at,
            )
        )
        orders.append(order)
    session.add_all(orders)

    # 只有已送达订单才生成已激活设备，数据关系更符合真实业务。
    delivered_orders = [order for order in orders if order.status is OrderStatus.DELIVERED]
    devices = [
        Device(
            id=f"device-{index:03d}",
            customer_id=order.customer_id,
            product_id=order.items[0].product_id,
            serial_no=f"DEMO-SN-{index:05d}",
            activated_at=(order.delivered_at or now) + timedelta(days=1),
        )
        for index, order in enumerate((delivered_orders * 3)[:10], start=1)
    ]
    session.add_all(devices)

    # 三张工单覆盖取消、故障排查和退款三种不同风险场景。
    tickets = [
        Ticket(
            id="ticket-001",
            customer_id="cust-001",
            order_id="order-001",
            intent=Intent.CANCEL_ORDER,
            risk=RiskLevel.MEDIUM,
            status=TicketStatus.TRIAGED,
            subject="取消待处理订单",
            description="演示用户希望取消尚未支付的订单。",
        ),
        Ticket(
            id="ticket-002",
            customer_id="cust-003",
            order_id="order-003",
            intent=Intent.TROUBLESHOOT,
            risk=RiskLevel.LOW,
            status=TicketStatus.IN_PROGRESS,
            subject="设备无法连接 Wi-Fi",
            description="设备在路由器更换后持续显示离线。",
        ),
        Ticket(
            id="ticket-003",
            customer_id="cust-004",
            order_id="order-004",
            intent=Intent.REFUND,
            risk=RiskLevel.HIGH,
            status=TicketStatus.TRIAGED,
            subject="申请退款",
            description="已送达订单存在运输损坏，需要核对退款政策。",
        ),
    ]
    session.add_all(tickets)
    session.flush()
    session.add_all(
        [
            TicketMessage(
                ticket_id=ticket.id,
                sender_type=ActorType.CUSTOMER,
                sender_id=ticket.customer_id,
                content=ticket.description,
            )
            for ticket in tickets
        ]
    )
    session.flush()

    summary = _counts(session)
    return SeedSummary(
        created=True, **{key: value for key, value in summary.__dict__.items() if key != "created"}
    )


def main() -> None:
    """命令行入口：解析数据库地址、建表并写入演示数据。"""

    parser = argparse.ArgumentParser(description="Create the ServiceGuard demo database")
    parser.add_argument("--database-url", default="sqlite:///./data/serviceguard.db")
    args = parser.parse_args()

    database = Database(args.database_url)
    database.create_schema()
    with database.session() as session:
        summary = seed_demo_data(session)
    print(summary)


if __name__ == "__main__":
    main()
