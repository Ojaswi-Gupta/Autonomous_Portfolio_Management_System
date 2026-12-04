"""End-to-end 50-account x 504-day async multi-agent simulation runner."""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import numpy as np
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apms.agents import (
    build_portfolio_graph,
    build_run_config,
    create_run_control,
    make_thread_id,
    mandate_to_dict,
    resolve_macro_regime,
)
from apms.audit import append_audit_event
from apms.compliance.profiles import (
    apply_mid_horizon_profile_event,
    load_client_mandates,
    seed_client_accounts,
)
from apms.compliance.risk_profile import ClientArchetype, ClientMandate
from apms.compliance.rules import (
    ComplianceStatus,
    ComplianceVerdict,
    has_active_mandate_breach,
    persist_compliance_decision,
)
from apms.config import Settings, get_settings
from apms.db.ledger import PostingSpec, post_balanced_transaction, quantize_decimal
from apms.db.models import (
    Client,
    Holding,
    LedgerAccount,
    Order,
    Portfolio,
    RebalanceCycle,
    RiskProfile,
)
from apms.db.session import (
    create_checkpointer_pool,
    create_engine,
    create_session_factory,
    init_checkpointer,
)
from apms.market.analytics import estimate_market_inputs
from apms.market.fetcher import fetch_market_prices_with_fallback
from apms.market.scenarios import inject_default_stress_schedule
from apms.market.seed import seed_market_prices
from apms.market.synthetic import generate_synthetic_market, load_prices_from_csv
from apms.market.universe import ASSET_CODES
from apms.simulation.metrics import (
    PortfolioMetrics,
    SimulationSummary,
    compute_portfolio_metrics,
    verify_database_invariants,
)

ZERO = Decimal("0.00000000")

STRESS_SHOCK_DAYS: dict[int, str] = {
    65: "RATE_HIKE_DURATION_SELLOFF",
    145: "CREDIT_SPREAD_BLOWOUT",
    230: "EQUITY_CONCENTRATION_MELT_UP",
    315: "LIQUIDITY_CRASH",
    410: "STAGFLATION_SPIKE",
    465: "FLASH_CRASH",
}

LIVE_LLM_SHOCKS = frozenset(
    {
        "RATE_HIKE_DURATION_SELLOFF",
        "LIQUIDITY_CRASH",
        "STAGFLATION_SPIKE",
        "FLASH_CRASH",
    }
)


@dataclass(slots=True)
class _AccountRuntime:
    mandate: ClientMandate
    cash_dec: Decimal
    quantities: dict[str, Decimal]
    ledger_ids: dict[str, int]
    nav_history: list[float] = field(default_factory=list)
    peak_nav: Decimal = ZERO
    turnover_window: deque[tuple[int, float]] = field(default_factory=deque)
    cumulative_fees: Decimal = ZERO
    initial_nav: Decimal = ZERO
    orders_executed: int = 0


def _build_active_cycle_schedule(
    days: int, *, include_shocks: bool = True
) -> list[tuple[int, str]]:
    """Build monthly + optional shock active rebalance days across the horizon."""
    monthly_days = set(range(1, days + 1, 21))
    shock_days = {d for d in STRESS_SHOCK_DAYS if d <= days} if include_shocks else set()
    combined = sorted(monthly_days | shock_days)
    return [
        (d, STRESS_SHOCK_DAYS[d] if d in shock_days else "MONTHLY")
        for d in combined
    ]


def _load_market_dataframe(
    *,
    market_source: Literal["synthetic", "yfinance", "csv"],
    days: int,
    seed: int,
    inject_shocks: bool,
    csv_path: str | Path | None,
):
    """Load market price panel from synthetic generator, cached yfinance, or custom CSV."""
    if market_source == "synthetic":
        return generate_synthetic_market(seed=seed, days=days, inject_shocks=inject_shocks)
    if market_source == "yfinance":
        df = fetch_market_prices_with_fallback(days=days, seed=seed)
    elif market_source == "csv":
        if not csv_path:
            raise ValueError("csv_path is required when market_source='csv'")
        df = load_prices_from_csv(csv_path, max_days=days)
    else:
        raise ValueError(f"Unsupported market_source: {market_source!r}")

    if inject_shocks and not df.empty:
        df = inject_default_stress_schedule(df)
    return df


async def _ensure_account_ledgers(
    session: AsyncSession,
    mandates: list[ClientMandate],
) -> tuple[int, dict[str, dict[str, int]]]:
    """Ensure REALIZED_PNL, FEE:{acct}, and ASSET:{acct}:{code} ledger accounts exist."""
    pnl_acct = await session.scalar(
        select(LedgerAccount).where(LedgerAccount.account_code == "SYSTEM:REALIZED_PNL")
    )
    if pnl_acct is None:
        pnl_acct = LedgerAccount(
            portfolio_id=None,
            account_code="SYSTEM:REALIZED_PNL",
            account_type="EQUITY",
            currency="USD",
            balance=ZERO,
            allow_overdraft=True,
        )
        session.add(pnl_acct)
        await session.flush()

    existing = {
        acct.account_code: acct.id
        for acct in (await session.scalars(select(LedgerAccount))).all()
    }

    to_create: list[LedgerAccount] = []
    for m in mandates:
        fee_code = f"FEE:{m.external_code}"
        if fee_code not in existing:
            to_create.append(
                LedgerAccount(
                    portfolio_id=m.portfolio_id,
                    account_code=fee_code,
                    account_type="FEE",
                    currency="USD",
                    balance=ZERO,
                    allow_overdraft=True,
                )
            )
        for asset in ASSET_CODES:
            asset_code = f"ASSET:{m.external_code}:{asset}"
            if asset_code not in existing:
                to_create.append(
                    LedgerAccount(
                        portfolio_id=m.portfolio_id,
                        account_code=asset_code,
                        account_type="ASSET",
                        currency="USD",
                        balance=ZERO,
                        allow_overdraft=False,
                    )
                )

    if to_create:
        session.add_all(to_create)
        await session.flush()
        for acct in to_create:
            existing[acct.account_code] = acct.id

    acct_maps: dict[str, dict[str, int]] = {}
    for m in mandates:
        mapping = {
            "CASH": existing[f"CASH:{m.external_code}"],
            "FEE": existing[f"FEE:{m.external_code}"],
            "REALIZED_PNL": pnl_acct.id,
        }
        for asset in ASSET_CODES:
            mapping[asset] = existing[f"ASSET:{m.external_code}:{asset}"]
        acct_maps[m.external_code] = mapping

    return pnl_acct.id, acct_maps


async def _load_runtime_states(
    session: AsyncSession,
    mandates: list[ClientMandate],
    ledger_maps: dict[str, dict[str, int]],
) -> dict[str, _AccountRuntime]:
    """Load current cash and holdings from PG18 into runtime state structures."""
    portfolios = {
        p.id: p for p in (await session.scalars(select(Portfolio))).all()
    }
    cash_accts = {
        a.id: quantize_decimal(a.balance)
        for a in (
            await session.scalars(
                select(LedgerAccount).where(LedgerAccount.account_type == "CASH")
            )
        ).all()
    }
    holdings_by_pid: dict[int, dict[str, Decimal]] = {}
    for h in (await session.scalars(select(Holding))).all():
        holdings_by_pid.setdefault(h.portfolio_id, {})[h.asset_code] = quantize_decimal(h.quantity)

    runtimes: dict[str, _AccountRuntime] = {}
    for m in mandates:
        p = portfolios[m.portfolio_id]
        cash_bal = cash_accts.get(p.cash_ledger_account_id or -1, quantize_decimal(p.nav))
        qty_map = {
            c: holdings_by_pid.get(m.portfolio_id, {}).get(c, ZERO)
            for c in ASSET_CODES
        }
        nav_dec = quantize_decimal(p.nav)
        runtimes[m.external_code] = _AccountRuntime(
            mandate=m,
            cash_dec=cash_bal,
            quantities=qty_map,
            ledger_ids=ledger_maps[m.external_code],
            peak_nav=quantize_decimal(p.peak_nav),
            initial_nav=nav_dec,
        )
    return runtimes


def _compute_portfolio_snapshot(
    rt: _AccountRuntime,
    trading_day: int,
    prices_dec: dict[str, Decimal],
) -> tuple[dict[str, Any], Decimal, Decimal]:
    """Build JSON-safe portfolio_snapshot + current NAV and drawdown."""
    holdings_val = sum((rt.quantities[c] * prices_dec[c] for c in ASSET_CODES), ZERO)
    nav_dec = quantize_decimal(rt.cash_dec + holdings_val)
    if nav_dec > rt.peak_nav:
        rt.peak_nav = nav_dec
    dd_dec = (
        quantize_decimal((rt.peak_nav - nav_dec) / rt.peak_nav)
        if rt.peak_nav > ZERO
        else ZERO
    )

    # Prune turnover window older than 252 trading days
    while rt.turnover_window and (trading_day - rt.turnover_window[0][0]) > 252:
        rt.turnover_window.popleft()
    annualized_turnover = sum(t for _, t in rt.turnover_window)

    if holdings_val <= ZERO:
        cur_weights: dict[str, float] = {}
    else:
        cur_weights = {
            c: float((rt.quantities[c] * prices_dec[c]) / nav_dec)
            for c in ASSET_CODES
        }
        uninv_w = float(rt.cash_dec / nav_dec)
        # Attribute residual uninvested settlement cash up to remaining room without breaching cap
        room = max(0.0, rt.mandate.max_single - cur_weights["TBILL_CASH"])
        cur_weights["TBILL_CASH"] += min(uninv_w, room)

    cost_ratio = float(rt.cumulative_fees / rt.initial_nav) if rt.initial_nav > ZERO else 0.0
    snapshot = {
        "nav": str(nav_dec),
        "current_cash": str(rt.cash_dec),
        "current_quantities": {c: str(rt.quantities[c]) for c in ASSET_CODES},
        "current_weights": cur_weights,
        "current_drawdown": float(dd_dec),
        "annualized_turnover": float(annualized_turnover),
        "cumulative_cost_ratio": cost_ratio,
    }
    return snapshot, nav_dec, dd_dec


async def _renew_all_profiles(session: AsyncSession, as_of: datetime) -> None:
    """Perform annual SEBI risk-profile renewal so Year 2 stays within 365-day window."""
    profiles = (
        await session.scalars(select(RiskProfile).where(RiskProfile.is_active.is_(True)))
    ).all()
    clients = {c.id: c for c in (await session.scalars(select(Client))).all()}
    new_expiry = as_of + timedelta(days=365)

    for prof in profiles:
        prof.assessed_at = as_of
        prof.expires_at = new_expiry
        client = clients[prof.client_id]
        client.consent_signed_at = as_of
        await append_audit_event(
            session,
            account_chain_key=client.external_code,
            event_type="RISK_PROFILE_RENEWED",
            actor="apms.simulation.runner",
            payload={
                "external_code": client.external_code,
                "version": prof.version,
                "renewed_at": as_of,
                "expires_at": new_expiry,
            },
            created_at=as_of,
        )
    await session.flush()


async def _process_account_cycle(
    *,
    sem: asyncio.Semaphore,
    session_factory: async_sessionmaker[AsyncSession],
    graph: Any,
    run_id: str,
    cycle_id: int,
    cycle_idx: int,
    trading_day: int,
    as_of_dt: datetime,
    macro_dict: dict[str, Any],
    market_inputs_base: dict[str, Any],
    prices_dec: dict[str, Decimal],
    rt: _AccountRuntime,
    auto_resolve_hitl: bool,
    run_control: Any,
) -> dict[str, Any]:
    """Execute one account's LangGraph workflow and settle orders atomically in PG18."""
    async with sem:
        if run_control.drain_requested:
            return {"orders": 0, "hitl": 0, "fallback": 0, "breaches": 0, "drained": True}

        snapshot, nav_dec, dd_dec = _compute_portfolio_snapshot(rt, trading_day, prices_dec)
        thread_id = make_thread_id(
            run_id=run_id,
            external_code=rt.mandate.external_code,
            cycle_idx=cycle_idx,
        )
        cfg = build_run_config(thread_id=thread_id)
        init_state = {
            "run_id": run_id,
            "cycle_idx": cycle_idx,
            "trading_day": trading_day,
            "as_of_iso": as_of_dt.isoformat(),
            "portfolio_id": rt.mandate.portfolio_id,
            "client_id": rt.mandate.client_id,
            "external_code": rt.mandate.external_code,
            "mandate": mandate_to_dict(rt.mandate),
            "macro_regime": macro_dict,
            "market_inputs": market_inputs_base,
            "portfolio_snapshot": snapshot,
        }

        hitl_count = 0
        hitl_approved = False
        out = await graph.ainvoke(init_state, config=cfg, durability="exit")
        if "__interrupt__" in out:
            hitl_count = 1
            if auto_resolve_hitl:
                out = await graph.ainvoke(
                    Command(resume={"approved": True, "reviewer": "sim_risk_committee"}),
                    config=cfg,
                    durability="exit",
                )
                hitl_approved = out.get("execution_status") == "EXECUTED"

        verdict_raw = out.get("compliance_verdict", {})
        verdict_status = ComplianceStatus(
            verdict_raw.get("status", ComplianceStatus.REJECT.value)
        )
        executed_orders = (
            out.get("proposed_orders", [])
            if out.get("execution_status") == "EXECUTED"
            else []
        )

        # Persist orders, double-entry ledger, holdings, compliance & audit inside 1 ACID tx
        async with session_factory() as session:
            verdict_obj = ComplianceVerdict(
                status=verdict_status,
                rule_ids=list(verdict_raw.get("rule_ids", [])),
                measured=dict(verdict_raw.get("measured", {})),
                limits=dict(verdict_raw.get("limits", {})),
                policy_version=str(verdict_raw.get("policy_version", "2026.1")),
                reason=str(verdict_raw.get("reason", "Cycle compliance verdict")),
            )
            await persist_compliance_decision(
                session,
                portfolio_id=rt.mandate.portfolio_id,
                cycle_id=cycle_id,
                verdict=verdict_obj,
            )
            if hitl_approved:
                await persist_compliance_decision(
                    session,
                    portfolio_id=rt.mandate.portfolio_id,
                    cycle_id=cycle_id,
                    verdict=ComplianceVerdict(
                        status=ComplianceStatus.PASS,
                        rule_ids=["CB_DRAWDOWN_HITL_APPROVED"],
                        measured=verdict_obj.measured,
                        limits=verdict_obj.limits,
                        policy_version="2026.1-HITL",
                        reason="HITL risk committee approved compliant rebalance after drawdown.",
                    ),
                )

            # Query current asset ledger balances for realized gain splits on SELL
            asset_balances_res = await session.execute(
                select(LedgerAccount.id, LedgerAccount.balance).where(
                    LedgerAccount.portfolio_id == rt.mandate.portfolio_id,
                    LedgerAccount.account_type == "ASSET",
                )
            )
            asset_ledger_bal = {
                int(row[0]): quantize_decimal(row[1]) for row in asset_balances_res.all()
            }

            settled_count = 0
            cycle_fees = ZERO
            old_weights = snapshot["current_weights"]

            for ord_dict in executed_orders:
                asset_code = str(ord_dict["asset_code"])
                side = str(ord_dict["side"])
                qty = quantize_decimal(ord_dict["quantity"])
                limit_px = quantize_decimal(ord_dict["limit_price"])
                filled_px = quantize_decimal(ord_dict["filled_price"])
                notional = quantize_decimal(ord_dict["notional"])
                slip_fee = quantize_decimal(ord_dict["slippage_fee"])
                brok_fee = quantize_decimal(ord_dict["brokerage_fee"])
                tot_fee = quantize_decimal(ord_dict["total_fee"])
                idem_key = str(ord_dict["idempotency_key"])

                cash_lid = rt.ledger_ids["CASH"]
                fee_lid = rt.ledger_ids["FEE"]
                asset_lid = rt.ledger_ids[asset_code]
                pnl_lid = rt.ledger_ids["REALIZED_PNL"]

                if side == "BUY":
                    cash_out = quantize_decimal(notional + tot_fee)
                    postings = [
                        PostingSpec(asset_lid, "DEBIT", notional),
                        PostingSpec(fee_lid, "DEBIT", tot_fee),
                        PostingSpec(cash_lid, "CREDIT", cash_out),
                    ]
                    rt.cash_dec = quantize_decimal(rt.cash_dec - cash_out)
                    rt.quantities[asset_code] = quantize_decimal(rt.quantities[asset_code] + qty)
                else:
                    cash_in = quantize_decimal(notional - tot_fee)
                    cur_basis = asset_ledger_bal.get(asset_lid, ZERO)
                    basis_credit = min(notional, cur_basis)
                    gain_credit = quantize_decimal(notional - basis_credit)

                    postings = [
                        PostingSpec(cash_lid, "DEBIT", cash_in),
                        PostingSpec(fee_lid, "DEBIT", tot_fee),
                    ]
                    if basis_credit > ZERO:
                        postings.append(PostingSpec(asset_lid, "CREDIT", basis_credit))
                        asset_ledger_bal[asset_lid] = quantize_decimal(cur_basis - basis_credit)
                    if gain_credit > ZERO:
                        postings.append(PostingSpec(pnl_lid, "CREDIT", gain_credit))

                    rt.cash_dec = quantize_decimal(rt.cash_dec + cash_in)
                    rt.quantities[asset_code] = quantize_decimal(
                        max(ZERO, rt.quantities[asset_code] - qty)
                    )

                await post_balanced_transaction(
                    session,
                    source="simulation_order",
                    idempotency_key=idem_key,
                    description=f"{side} {qty} {asset_code} ({rt.mandate.external_code})",
                    postings=postings,
                )

                order_stmt = (
                    pg_insert(Order)
                    .values(
                        cycle_id=cycle_id,
                        portfolio_id=rt.mandate.portfolio_id,
                        asset_code=asset_code,
                        side=side,
                        quantity=qty,
                        limit_price=limit_px,
                        filled_price=filled_px,
                        notional=notional,
                        slippage_fee=slip_fee,
                        brokerage_fee=brok_fee,
                        idempotency_key=idem_key,
                        status="FILLED",
                    )
                    .on_conflict_do_nothing(constraint="uq_orders_idempotency_key")
                )
                await session.execute(order_stmt)
                settled_count += 1
                cycle_fees = quantize_decimal(cycle_fees + tot_fee)

            rt.cumulative_fees = quantize_decimal(rt.cumulative_fees + cycle_fees)
            rt.orders_executed += settled_count

            # Recompute post-trade portfolio valuation & check mandate invariants
            post_holdings_val = sum((rt.quantities[c] * prices_dec[c] for c in ASSET_CODES), ZERO)
            post_nav = quantize_decimal(rt.cash_dec + post_holdings_val)
            if post_nav > rt.peak_nav:
                rt.peak_nav = post_nav
            post_dd = (
                quantize_decimal((rt.peak_nav - post_nav) / rt.peak_nav)
                if rt.peak_nav > ZERO
                else ZERO
            )
            post_weights = {
                c: float((rt.quantities[c] * prices_dec[c]) / post_nav) if post_nav > ZERO else 0.0
                for c in ASSET_CODES
            }
            uninv_cash_w = float(rt.cash_dec / post_nav) if post_nav > ZERO else 0.0

            if old_weights and settled_count > 0:
                l1 = sum(
                    abs(post_weights[c] - float(old_weights.get(c, 0.0))) for c in ASSET_CODES
                )
                rt.turnover_window.append((trading_day, 0.5 * l1))

            ann_turn = sum(t for _, t in rt.turnover_window)
            cost_ratio = (
                quantize_decimal(rt.cumulative_fees / rt.initial_nav)
                if rt.initial_nav > ZERO
                else ZERO
            )

            # Upsert holdings
            holding_rows = [
                {
                    "portfolio_id": rt.mandate.portfolio_id,
                    "asset_code": c,
                    "quantity": rt.quantities[c],
                    "avg_cost_basis": prices_dec[c],
                    "market_price": prices_dec[c],
                    "market_value": quantize_decimal(rt.quantities[c] * prices_dec[c]),
                    "current_weight": quantize_decimal(post_weights[c]),
                }
                for c in ASSET_CODES
            ]
            h_stmt = pg_insert(Holding).values(holding_rows)
            h_stmt = h_stmt.on_conflict_do_update(
                constraint="uq_holdings_portfolio_asset",
                set_={
                    "quantity": h_stmt.excluded.quantity,
                    "market_price": h_stmt.excluded.market_price,
                    "market_value": h_stmt.excluded.market_value,
                    "current_weight": h_stmt.excluded.current_weight,
                },
            )
            await session.execute(h_stmt)

            portfolio_row = await session.get(Portfolio, rt.mandate.portfolio_id)
            if portfolio_row is not None:
                portfolio_row.nav = post_nav
                portfolio_row.peak_nav = rt.peak_nav
                portfolio_row.current_drawdown = post_dd
                portfolio_row.annualized_turnover = quantize_decimal(ann_turn)
                portfolio_row.cumulative_cost_ratio = cost_ratio

            # Verify zero post-trade mandate breach whenever trades executed
            post_trade_breach = (
                1
                if (
                    settled_count > 0
                    and has_active_mandate_breach(
                        rt.mandate,
                        post_weights,
                        uninvested_cash_weight=uninv_cash_w,
                    )
                )
                else 0
            )

            await append_audit_event(
                session,
                account_chain_key=rt.mandate.external_code,
                event_type="CYCLE_SETTLED" if settled_count > 0 else "CYCLE_HELD",
                actor="apms.simulation.runner",
                payload={
                    "run_id": run_id,
                    "cycle_idx": cycle_idx,
                    "trading_day": trading_day,
                    "execution_status": out.get("execution_status", "UNKNOWN"),
                    "orders_settled": settled_count,
                    "nav": post_nav,
                    "drawdown": post_dd,
                    "compliance_status": verdict_status.value,
                },
                created_at=as_of_dt,
            )
            await session.commit()

        return {
            "orders": settled_count,
            "hitl": hitl_count,
            "fallback": 1 if out.get("used_fallback") else 0,
            "breaches": post_trade_breach,
            "drained": False,
        }


async def run_simulation(
    *,
    accounts: int = 50,
    days: int = 504,
    seed: int = 42,
    mode: Literal["deterministic", "hybrid"] = "deterministic",
    market_source: Literal["synthetic", "yfinance", "csv"] = "synthetic",
    csv_path: str | Path | None = None,
    run_id: str | None = None,
    max_concurrency: int | None = None,
    inject_shocks: bool = True,
    auto_resolve_hitl: bool = True,
    settings: Settings | None = None,
    progress_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> SimulationSummary:
    """Execute end-to-end multi-agent portfolio simulation over synthetic or real data."""
    t_wall_start = time.perf_counter()
    cfg = settings or get_settings()
    conc = max_concurrency or cfg.max_concurrency
    ts_slug = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    sim_run_id = run_id or f"sim_{ts_slug}_{uuid.uuid4().hex[:6]}"

    market_df = _load_market_dataframe(
        market_source=market_source,
        days=days,
        seed=seed,
        inject_shocks=inject_shocks,
        csv_path=csv_path,
    )
    px_pivot = market_df.pivot(index="trading_day", columns="asset_code", values="close_price")[
        list(ASSET_CODES)
    ]
    ret_pivot = market_df.pivot(index="trading_day", columns="asset_code", values="daily_return")[
        list(ASSET_CODES)
    ]
    effective_days = len(px_pivot)
    if effective_days < 1:
        raise ValueError("Market dataset contains zero trading days.")
    day_dates = (
        market_df.drop_duplicates("trading_day")
        .set_index("trading_day")["trade_date"]
        .to_dict()
    )
    prices_mat = px_pivot.to_numpy(dtype=np.float64)
    returns_mat = ret_pivot.to_numpy(dtype=np.float64)

    engine = create_engine(cfg)
    session_factory = create_session_factory(engine)
    pool = create_checkpointer_pool(cfg, min_size=2, max_size=max(16, conc * 2))

    run_control = create_run_control()
    loop = asyncio.get_running_loop()

    def _handle_signal(sig_name: str) -> None:
        run_control.request_drain(sig_name)

    registered_signals: list[signal.Signals] = []
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _handle_signal, sig.name)
            registered_signals.append(sig)
        except (NotImplementedError, RuntimeError):
            pass

    await pool.open()
    try:
        checkpointer = await init_checkpointer(pool, cfg)
        graph = build_portfolio_graph(checkpointer=checkpointer)

        first_date = day_dates[1]
        first_dt = datetime(first_date.year, first_date.month, first_date.day, 9, 30, tzinfo=UTC)

        async with session_factory() as session:
            await seed_market_prices(session, market_df)
            await seed_client_accounts(session, count=accounts, seed=seed, as_of=first_dt)
            mandates = await load_client_mandates(session)
            mandates = mandates[:accounts]
            if any(m.expires_at < first_dt for m in mandates):
                await _renew_all_profiles(session, first_dt)
                mandates = (await load_client_mandates(session))[:accounts]
            _, ledger_maps = await _ensure_account_ledgers(session, mandates)
            runtimes = await _load_runtime_states(session, mandates, ledger_maps)
            await session.commit()

        schedule = _build_active_cycle_schedule(effective_days, include_shocks=inject_shocks)
        cycle_map = {day: (idx + 1, trig) for idx, (day, trig) in enumerate(schedule)}
        sem = asyncio.Semaphore(conc)

        # Pick up to 8 quarterly cycles + 4 severe shock cycles for hybrid LLM budget (<= 12 calls)
        quarterly_days = {
            schedule[i][0] for i in range(0, len(schedule), max(1, len(schedule) // 8))
        }

        total_orders = 0
        total_hitl = 0
        total_fallbacks = 0
        runtime_breaches = 0
        llm_calls = 0
        cycles_completed = 0
        cycle_latencies_ms: list[float] = []

        for t_day in range(1, effective_days + 1):
            t_idx = t_day - 1
            t_date = day_dates[t_day]
            as_of_dt = datetime(t_date.year, t_date.month, t_date.day, 16, 0, tzinfo=UTC)
            day_prices_vec = prices_mat[t_idx]

            # Dynamic mid-horizon lifecycle events
            if t_day == 180 and "ACCT_0003" in runtimes:
                async with session_factory() as session:
                    await apply_mid_horizon_profile_event(
                        session,
                        external_code="ACCT_0003",
                        new_archetype=ClientArchetype.CONSERVATIVE,
                        as_of=as_of_dt,
                        reason="Mid-horizon client risk tolerance downgrade",
                    )
                    await session.commit()
                    refreshed = {m.external_code: m for m in await load_client_mandates(session)}
                    runtimes["ACCT_0003"].mandate = refreshed["ACCT_0003"]

            if t_day == 225:
                async with session_factory() as session:
                    await _renew_all_profiles(session, as_of_dt)
                    await session.commit()
                    refreshed = {m.external_code: m for m in await load_client_mandates(session)}
                    for code, rt in runtimes.items():
                        if code in refreshed:
                            rt.mandate = refreshed[code]

            if t_day == 290 and "ACCT_0013" in runtimes:
                async with session_factory() as session:
                    await apply_mid_horizon_profile_event(
                        session,
                        external_code="ACCT_0013",
                        new_archetype=ClientArchetype.ESG_INSTITUTIONAL,
                        as_of=as_of_dt,
                        reason="Mid-horizon institutional ESG conversion",
                        esg_only_override=True,
                    )
                    await session.commit()
                    refreshed = {m.external_code: m for m in await load_client_mandates(session)}
                    runtimes["ACCT_0013"].mandate = refreshed["ACCT_0013"]

            # Daily MTM tracking across all portfolios
            for rt in runtimes.values():
                qty_vec = np.array(
                    [float(rt.quantities[c]) for c in ASSET_CODES], dtype=np.float64
                )
                nav_float = float(rt.cash_dec) + float(qty_vec @ day_prices_vec)
                rt.nav_history.append(nav_float)
                nav_d = quantize_decimal(nav_float)
                if nav_d > rt.peak_nav:
                    rt.peak_nav = nav_d

            if t_day not in cycle_map:
                continue

            if run_control.drain_requested:
                break

            cycle_idx, trigger_type = cycle_map[t_day]
            c_t0 = time.perf_counter()

            # Compute trailing 20d stats & Ledoit-Wolf inputs once per cycle
            ret_win = returns_mat[max(1, t_idx - 63) : t_idx + 1]
            trail20 = returns_mat[max(1, t_idx - 19) : t_idx + 1]
            eq_20d = float(np.mean(trail20[:, 4:7].sum(axis=0))) if len(trail20) else 0.0
            fi_20d = float(np.mean(trail20[:, 0:3].sum(axis=0))) if len(trail20) else 0.0
            vol_20d = (
                float(np.std(trail20[:, 4], ddof=1) * np.sqrt(252.0))
                if len(trail20) > 2
                else 0.14
            )

            shock_label = trigger_type if trigger_type != "MONTHLY" else None
            allow_live = (
                mode == "hybrid"
                and llm_calls < 12
                and (t_day in quarterly_days or trigger_type in LIVE_LLM_SHOCKS)
            )
            macro_out = await resolve_macro_regime(
                equity_20d_ret=eq_20d,
                fi_20d_ret=fi_20d,
                realized_vol_20d=vol_20d,
                shock_label=shock_label,
                allow_live_call=allow_live,
                settings=cfg,
            )
            if macro_out.provider != "deterministic":
                llm_calls += 1

            mu, cov = estimate_market_inputs(ret_win, macro_regime=macro_out.regime)
            prices_dec = {
                c: quantize_decimal(float(day_prices_vec[i]))
                for i, c in enumerate(ASSET_CODES)
            }
            market_inputs_base = {
                "mu": mu.tolist(),
                "cov": cov.tolist(),
                "prices": {c: str(prices_dec[c]) for c in ASSET_CODES},
                "has_stale_prices": False,
                "equity_20d_ret": eq_20d,
                "fi_20d_ret": fi_20d,
                "realized_vol_20d": vol_20d,
                "shock_label": shock_label,
                "allow_live_llm": False,
            }
            macro_dict = macro_out.model_dump()

            async with session_factory() as session:
                cyc = RebalanceCycle(
                    run_id=sim_run_id,
                    cycle_idx=cycle_idx,
                    trading_day=t_day,
                    trigger_type=trigger_type,
                    macro_regime=macro_out.regime,
                    status="RUNNING",
                )
                session.add(cyc)
                await session.commit()
                cycle_id = cyc.id

            results = await asyncio.gather(
                *[
                    _process_account_cycle(
                        sem=sem,
                        session_factory=session_factory,
                        graph=graph,
                        run_id=sim_run_id,
                        cycle_id=cycle_id,
                        cycle_idx=cycle_idx,
                        trading_day=t_day,
                        as_of_dt=as_of_dt,
                        macro_dict=macro_dict,
                        market_inputs_base=market_inputs_base,
                        prices_dec=prices_dec,
                        rt=rt,
                        auto_resolve_hitl=auto_resolve_hitl,
                        run_control=run_control,
                    )
                    for rt in runtimes.values()
                ]
            )

            for r in results:
                total_orders += r["orders"]
                total_hitl += r["hitl"]
                total_fallbacks += r["fallback"]
                runtime_breaches += r["breaches"]

            async with session_factory() as session:
                cyc_row = await session.get(RebalanceCycle, cycle_id)
                if cyc_row is not None:
                    cyc_row.status = "DRAINED" if run_control.drain_requested else "COMPLETED"
                    cyc_row.completed_at = datetime.now(UTC)
                    await session.commit()

            cycles_completed += 1
            cyc_ms = (time.perf_counter() - c_t0) * 1000.0
            cycle_latencies_ms.append(cyc_ms)

            if progress_callback is not None:
                await progress_callback(
                    {
                        "run_id": sim_run_id,
                        "cycle_idx": cycle_idx,
                        "total_cycles": len(schedule),
                        "trading_day": t_day,
                        "trigger_type": trigger_type,
                        "macro_regime": macro_out.regime,
                        "cycle_ms": round(cyc_ms, 2),
                        "orders_settled": total_orders,
                    }
                )

        # Finalize portfolio metrics and verify DB invariants
        p_metrics: list[PortfolioMetrics] = []
        for rt in runtimes.values():
            ann_turn = (
                sum(t for _, t in rt.turnover_window)
                if rt.turnover_window
                else 0.0
            )
            p_metrics.append(
                compute_portfolio_metrics(
                    external_code=rt.mandate.external_code,
                    archetype=rt.mandate.archetype.value,
                    nav_series=rt.nav_history,
                    annualized_turnover=ann_turn,
                    total_fees=float(rt.cumulative_fees),
                    orders_executed=rt.orders_executed,
                )
            )

        async with session_factory() as session:
            db_inv = await verify_database_invariants(session)

        archetype_groups: dict[str, list[PortfolioMetrics]] = {}
        for pm in p_metrics:
            archetype_groups.setdefault(pm.archetype, []).append(pm)

        archetype_summary = {
            arch: {
                "accounts": float(len(items)),
                "mean_cagr": round(float(np.mean([i.cagr for i in items])), 6),
                "mean_sharpe": round(float(np.mean([i.sharpe for i in items])), 4),
                "worst_max_drawdown": round(float(np.max([i.max_drawdown for i in items])), 6),
            }
            for arch, items in sorted(archetype_groups.items())
        }

        avg_cyc_ms = float(np.mean(cycle_latencies_ms)) if cycle_latencies_ms else 0.0
        total_elapsed_s = time.perf_counter() - t_wall_start
        return SimulationSummary(
            run_id=sim_run_id,
            accounts=len(runtimes),
            trading_days=effective_days,
            active_cycles=cycles_completed,
            llm_mode=mode,
            llm_calls=llm_calls,
            total_elapsed_s=round(total_elapsed_s, 3),
            avg_cycle_ms=round(avg_cyc_ms, 2),
            orders_settled=total_orders,
            hitl_interrupts=total_hitl,
            fallbacks_triggered=total_fallbacks,
            compliance_breaches=runtime_breaches + db_inv["compliance_breaches"],
            unbalanced_tx=db_inv["unbalanced_tx"],
            broken_audit_chains=db_inv["broken_audit_chains"],
            total_audit_events=db_inv["total_audit_events"],
            fleet_initial_aum=round(sum(m.initial_nav for m in p_metrics), 2),
            fleet_final_aum=round(sum(m.final_nav for m in p_metrics), 2),
            mean_cagr=round(float(np.mean([m.cagr for m in p_metrics])), 6),
            mean_sharpe=round(float(np.mean([m.sharpe for m in p_metrics])), 4),
            mean_sortino=round(float(np.mean([m.sortino for m in p_metrics])), 4),
            worst_max_drawdown=round(float(np.max([m.max_drawdown for m in p_metrics])), 6),
            mean_annualized_turnover=round(
                float(np.mean([m.annualized_turnover for m in p_metrics])), 4
            ),
            drained_early=run_control.drain_requested,
            archetype_metrics=archetype_summary,
        )
    finally:
        for sig in registered_signals:
            loop.remove_signal_handler(sig)
        await pool.close()
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run end-to-end APMS portfolio simulation.")
    parser.add_argument("--accounts", type=int, default=50, help="Number of client accounts.")
    parser.add_argument("--days", type=int, default=504, help="Trading days horizon.")
    parser.add_argument("--seed", type=int, default=42, help="Deterministic RNG seed.")
    parser.add_argument(
        "--mode",
        choices=["deterministic", "hybrid"],
        default="deterministic",
        help="LLM routing mode.",
    )
    parser.add_argument(
        "--market-source",
        choices=["synthetic", "yfinance", "csv"],
        default="synthetic",
        help="Market price dataset source.",
    )
    parser.add_argument(
        "--csv-path",
        type=Path,
        default=None,
        help="CSV path when --market-source=csv.",
    )
    parser.add_argument(
        "--no-shocks",
        dest="inject_shocks",
        action="store_false",
        help="Disable synthetic stress shocks across the horizon.",
    )
    parser.add_argument("--run-id", type=str, default=None, help="Explicit simulation run ID.")
    parser.add_argument("--concurrency", type=int, default=None, help="Bounded worker count.")
    args = parser.parse_args()

    summary = asyncio.run(
        run_simulation(
            accounts=args.accounts,
            days=args.days,
            seed=args.seed,
            mode=args.mode,
            market_source=args.market_source,
            csv_path=args.csv_path,
            run_id=args.run_id,
            max_concurrency=args.concurrency,
            inject_shocks=args.inject_shocks,
        )
    )
    print(json.dumps(summary.to_dict(), indent=2))

    if (
        summary.compliance_breaches != 0
        or summary.unbalanced_tx != 0
        or summary.broken_audit_chains != 0
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
