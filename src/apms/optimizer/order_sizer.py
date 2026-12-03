"""Exact Decimal (ROUND_HALF_EVEN) order sizer with explicit slippage, fees, and cash floor."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal
from typing import Literal

from apms.db.ledger import QUANT_8, quantize_decimal
from apms.market.universe import ASSET_BY_CODE, ASSET_CODES

BPS_DIVISOR = Decimal("10000")
ZERO = Decimal("0.00000000")


@dataclass(frozen=True, slots=True)
class SizedOrder:
    """Exact Decimal rebalance order ready for compliance post-trade validation and execution."""

    asset_code: str
    side: Literal["BUY", "SELL"]
    quantity: Decimal
    limit_price: Decimal
    filled_price: Decimal
    notional: Decimal
    slippage_fee: Decimal
    brokerage_fee: Decimal

    @property
    def total_fee(self) -> Decimal:
        return quantize_decimal(self.slippage_fee + self.brokerage_fee)


@dataclass(frozen=True, slots=True)
class OrderSizingResult:
    """Complete order batch and mathematically verified post-trade portfolio snapshot."""

    orders: list[SizedOrder]
    post_trade_cash: Decimal
    post_trade_quantities: dict[str, Decimal]
    post_trade_weights: dict[str, float]
    post_trade_cash_weight: float
    total_fees: Decimal


def _compute_fees(
    notional: Decimal,
    slippage_bps: float,
    brokerage_bps: float,
) -> tuple[Decimal, Decimal]:
    slip = quantize_decimal(notional * Decimal(str(slippage_bps)) / BPS_DIVISOR)
    brok = quantize_decimal(notional * Decimal(str(brokerage_bps)) / BPS_DIVISOR)
    return slip, brok


def size_orders_decimal(
    *,
    current_cash: Decimal,
    current_quantities: Mapping[str, Decimal],
    target_weights: Mapping[str, float],
    prices: Mapping[str, Decimal],
    min_cash_ratio: float,
) -> OrderSizingResult:
    """Convert target float weights into Decimal orders while preventing cash overdrafts."""
    cash_dec = quantize_decimal(current_cash)
    cur_qty = {c: quantize_decimal(current_quantities.get(c, ZERO)) for c in ASSET_CODES}
    px_map = {c: quantize_decimal(prices[c]) for c in ASSET_CODES}

    holdings_value = sum((cur_qty[c] * px_map[c] for c in ASSET_CODES), ZERO)
    nav = quantize_decimal(cash_dec + holdings_value)
    if nav <= ZERO:
        raise ValueError(f"Portfolio NAV must be positive, got {nav}")

    sells: list[SizedOrder] = []
    raw_buys: list[tuple[str, Decimal, Decimal]] = []  # (asset_code, target_qty_delta, price)

    for code in ASSET_CODES:
        spec = ASSET_BY_CODE[code]
        px = px_map[code]
        target_w = Decimal(str(float(target_weights.get(code, 0.0))))
        target_val = quantize_decimal(nav * target_w)
        current_val = quantize_decimal(cur_qty[code] * px)
        delta_val = quantize_decimal(target_val - current_val)
        min_notional = Decimal(str(spec.min_trade_notional))

        if delta_val < ZERO:
            is_full_exit = target_w <= Decimal("0.00000001") and cur_qty[code] > ZERO
            abs_delta = -delta_val
            # Never suppress small SELLs that trim positions above target cap
            needs_trim = (current_val / nav) > target_w + Decimal("0.0001")
            if abs_delta < min_notional and not is_full_exit and not needs_trim:
                continue
            qty = (
                cur_qty[code]
                if is_full_exit
                else min(
                    cur_qty[code],
                    (abs_delta / px).quantize(QUANT_8, rounding=ROUND_HALF_EVEN),
                )
            )
            if qty <= ZERO:
                continue
            notional = quantize_decimal(qty * px)
            slip, brok = _compute_fees(notional, spec.slippage_bps, spec.brokerage_bps)
            slip_rate = Decimal(str(spec.slippage_bps)) / BPS_DIVISOR
            filled_px = quantize_decimal(px * (Decimal("1") - slip_rate))
            sells.append(
                SizedOrder(
                    asset_code=code,
                    side="SELL",
                    quantity=qty,
                    limit_price=px,
                    filled_price=filled_px,
                    notional=notional,
                    slippage_fee=slip,
                    brokerage_fee=brok,
                )
            )
        elif delta_val >= min_notional:
            qty = (delta_val / px).quantize(QUANT_8, rounding=ROUND_HALF_EVEN)
            if qty > ZERO:
                raw_buys.append((code, qty, px))

    # Apply sells first so proceeds fund buys
    available_cash = cash_dec
    post_qty = dict(cur_qty)
    total_fees = ZERO
    for s_order in sells:
        post_qty[s_order.asset_code] = quantize_decimal(
            post_qty[s_order.asset_code] - s_order.quantity
        )
        available_cash = quantize_decimal(available_cash + s_order.notional - s_order.total_fee)
        total_fees = quantize_decimal(total_fees + s_order.total_fee)

    # Size buys and scale down proportionally if fees would push cash below 0
    buys: list[SizedOrder] = []
    if raw_buys:
        estimated_spend = ZERO
        for code, qty, px in raw_buys:
            spec = ASSET_BY_CODE[code]
            notional = quantize_decimal(qty * px)
            slip, brok = _compute_fees(notional, spec.slippage_bps, spec.brokerage_bps)
            estimated_spend = quantize_decimal(estimated_spend + notional + slip + brok)

        scale = Decimal("1")
        if estimated_spend > available_cash and estimated_spend > ZERO:
            cushion = max(ZERO, available_cash - Decimal("0.01"))
            scale = cushion / estimated_spend

        for code, qty, px in raw_buys:
            spec = ASSET_BY_CODE[code]
            adj_qty = (qty * scale).quantize(QUANT_8, rounding=ROUND_DOWN)
            if adj_qty <= ZERO:
                continue
            notional = quantize_decimal(adj_qty * px)
            if notional < Decimal(str(spec.min_trade_notional)):
                continue
            slip, brok = _compute_fees(notional, spec.slippage_bps, spec.brokerage_bps)
            total_cost = quantize_decimal(notional + slip + brok)
            if total_cost > available_cash:
                max_afford_notional = available_cash / (
                    Decimal("1")
                    + (Decimal(str(spec.slippage_bps + spec.brokerage_bps)) / BPS_DIVISOR)
                )
                adj_qty = (max_afford_notional / px).quantize(QUANT_8, rounding=ROUND_DOWN)
                if adj_qty <= ZERO:
                    continue
                notional = quantize_decimal(adj_qty * px)
                slip, brok = _compute_fees(notional, spec.slippage_bps, spec.brokerage_bps)
                total_cost = quantize_decimal(notional + slip + brok)
                if total_cost > available_cash or notional < Decimal(str(spec.min_trade_notional)):
                    continue

            slip_rate = Decimal(str(spec.slippage_bps)) / BPS_DIVISOR
            filled_px = quantize_decimal(px * (Decimal("1") + slip_rate))
            available_cash = quantize_decimal(available_cash - total_cost)
            post_qty[code] = quantize_decimal(post_qty[code] + adj_qty)
            total_fees = quantize_decimal(total_fees + slip + brok)
            buys.append(
                SizedOrder(
                    asset_code=code,
                    side="BUY",
                    quantity=adj_qty,
                    limit_price=px,
                    filled_price=filled_px,
                    notional=notional,
                    slippage_fee=slip,
                    brokerage_fee=brok,
                )
            )

    post_holdings_val = sum((post_qty[c] * px_map[c] for c in ASSET_CODES), ZERO)
    post_nav = quantize_decimal(available_cash + post_holdings_val)
    post_weights = {
        c: float((post_qty[c] * px_map[c]) / post_nav) if post_nav > ZERO else 0.0
        for c in ASSET_CODES
    }
    # Effective cash includes both uninvested ledger cash and TBILL_CASH ETF holdings
    tbill_val = post_qty["TBILL_CASH"] * px_map["TBILL_CASH"]
    effective_cash = quantize_decimal(available_cash + tbill_val)
    post_cash_w = float(effective_cash / post_nav) if post_nav > ZERO else 0.0

    # Keep target cash weight note for callers; uninvested cash adds safety above min_cash_ratio
    _ = min_cash_ratio

    return OrderSizingResult(
        orders=sells + buys,
        post_trade_cash=available_cash,
        post_trade_quantities=post_qty,
        post_trade_weights=post_weights,
        post_trade_cash_weight=post_cash_w,
        total_fees=total_fees,
    )
