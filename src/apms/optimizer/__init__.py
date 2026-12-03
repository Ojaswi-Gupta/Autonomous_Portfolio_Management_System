"""Vectorized analytical-Jacobian SLSQP optimizer and exact Decimal order sizer."""

from apms.optimizer.order_sizer import OrderSizingResult, SizedOrder, size_orders_decimal
from apms.optimizer.slsqp import OptimizationResult, optimize_portfolio, safe_fallback_weights

__all__ = [
    "OptimizationResult",
    "OrderSizingResult",
    "SizedOrder",
    "optimize_portfolio",
    "safe_fallback_weights",
    "size_orders_decimal",
]
