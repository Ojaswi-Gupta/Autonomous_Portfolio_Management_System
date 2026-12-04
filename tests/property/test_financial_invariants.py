"""Hypothesis property-based tests proving financial, optimization, and compliance invariants."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from apms.compliance import (
    ARCHETYPE_BASELINES,
    ClientArchetype,
    ClientMandate,
    ComplianceStatus,
    evaluate_compliance,
)
from apms.market.analytics import ledoit_wolf_shrinkage_cov
from apms.market.scenarios import sanitize_market_prices
from apms.market.synthetic import generate_synthetic_market
from apms.market.universe import ASSET_CODES, ASSET_UNIVERSE, DURATIONS, EQUITY_MASK
from apms.optimizer import optimize_portfolio, size_orders_decimal

_ARCHETYPES = st.sampled_from(list(ClientArchetype))
_RESTRICTED_CHOICES = st.lists(
    st.sampled_from(["GOLD", "REIT_INVIT", "INTL_EQ"]),
    max_size=2,
    unique=True,
)
_N_ASSETS = len(ASSET_UNIVERSE)


def _build_mandate(archetype: ClientArchetype, restricted: list[str]) -> ClientMandate:
    base = ARCHETYPE_BASELINES[archetype]
    assessed = datetime(2024, 1, 2, tzinfo=UTC)
    return ClientMandate(
        client_id=1,
        portfolio_id=1,
        external_code="ACCT_PROP",
        archetype=archetype,
        consent_signed=True,
        advisory_agreement_signed=True,
        assessed_at=assessed,
        expires_at=assessed + timedelta(days=365),
        restricted_tickers=tuple(restricted),
        risk_aversion=base.risk_aversion,
        max_equity=base.max_equity,
        min_cash=base.min_cash,
        max_single=base.max_single,
        allow_hy=base.allow_hy,
        esg_only=base.esg_only,
        max_fi_duration=base.max_fi_duration,
        max_drawdown=base.max_drawdown,
    )


@settings(max_examples=40, deadline=None)
@given(
    archetype=_ARCHETYPES,
    restricted=_RESTRICTED_CHOICES,
    mu_vals=st.lists(
        st.floats(min_value=-0.25, max_value=0.35, allow_nan=False, allow_infinity=False),
        min_size=_N_ASSETS,
        max_size=_N_ASSETS,
    ),
    diag_vols=st.lists(
        st.floats(min_value=0.01, max_value=0.45, allow_nan=False, allow_infinity=False),
        min_size=_N_ASSETS,
        max_size=_N_ASSETS,
    ),
)
def test_slsqp_always_satisfies_mandate_constraints(
    archetype: ClientArchetype,
    restricted: list[str],
    mu_vals: list[float],
    diag_vols: list[float],
) -> None:
    """For arbitrary returns/vols and archetypes, SLSQP never emits an infeasible portfolio."""
    mandate = _build_mandate(archetype, restricted)
    mu = np.array(mu_vals, dtype=np.float64)
    vols = np.array(diag_vols, dtype=np.float64)
    cov = np.diag(vols**2) + 0.0005 * np.ones((_N_ASSETS, _N_ASSETS), dtype=np.float64)

    res = optimize_portfolio(mandate, mu=mu, cov=cov)
    w = res.weights_array

    assert np.all(np.isfinite(w))
    assert abs(float(np.sum(w)) - 1.0) <= 1e-5
    assert np.all(w >= -1e-9)
    assert np.all(w <= mandate.max_single + 1e-5)
    assert float(EQUITY_MASK @ w) <= mandate.max_equity + 1e-5
    assert float(DURATIONS @ w) <= mandate.max_fi_duration + 1e-5
    assert res.weights["TBILL_CASH"] >= mandate.min_cash - 1e-5
    if not mandate.allow_hy:
        assert res.weights["HY_CREDIT"] <= 1e-7
    if mandate.esg_only:
        for spec in ASSET_UNIVERSE:
            if not spec.esg_eligible:
                assert res.weights[spec.code] <= 1e-7
    for ticker in restricted:
        assert res.weights[ticker] <= 1e-7


@settings(max_examples=40, deadline=None)
@given(
    archetype=_ARCHETYPES,
    cash_float=st.floats(min_value=50_000.0, max_value=10_000_000.0, allow_nan=False),
    px_mult=st.lists(
        st.floats(min_value=0.4, max_value=2.5, allow_nan=False, allow_infinity=False),
        min_size=_N_ASSETS,
        max_size=_N_ASSETS,
    ),
)
def test_decimal_order_sizer_never_overdrafts_and_preserves_precision(
    archetype: ClientArchetype,
    cash_float: float,
    px_mult: list[float],
) -> None:
    """Order sizer always keeps post_trade_cash >= 0 and exact 8-decimal quantization."""
    mandate = _build_mandate(archetype, [])
    mu = np.array([a.base_annual_return for a in ASSET_UNIVERSE], dtype=np.float64)
    cov = np.diag([a.base_annual_vol**2 for a in ASSET_UNIVERSE])
    target = optimize_portfolio(mandate, mu=mu, cov=cov).weights

    prices = {
        spec.code: Decimal(str(round(spec.init_price * px_mult[i], 4)))
        for i, spec in enumerate(ASSET_UNIVERSE)
    }
    sizing = size_orders_decimal(
        current_cash=Decimal(str(round(cash_float, 2))),
        current_quantities={},
        target_weights=target,
        prices=prices,
        min_cash_ratio=mandate.min_cash,
    )

    assert sizing.post_trade_cash >= Decimal("0")
    assert sizing.post_trade_cash_weight >= mandate.min_cash - 1e-3
    for order in sizing.orders:
        assert order.quantity > Decimal("0")
        assert order.notional > Decimal("0")
        assert order.total_fee >= Decimal("0")
        assert order.quantity == order.quantity.quantize(Decimal("0.00000001"))


@settings(max_examples=40, deadline=None)
@given(
    archetype=_ARCHETYPES,
    breach_kind=st.sampled_from(
        [
            "neg_weight",
            "leverage_sum",
            "excess_equity",
            "excess_single",
            "expired_sebi",
            "no_consent",
            "excess_turnover",
            "excess_cost",
        ]
    ),
)
def test_compliance_gate_never_passes_adversarial_proposals(
    archetype: ClientArchetype,
    breach_kind: str,
) -> None:
    """Adversarial proposals violating any regulatory/mandate rule are always rejected."""
    mandate = _build_mandate(archetype, [])
    as_of = datetime(2024, 6, 15, tzinfo=UTC)
    w = {c: 0.0 for c in ASSET_CODES}
    w["TBILL_CASH"] = 0.20
    w["AA_BOND"] = 0.25
    w["AAA_BOND"] = 0.25
    w["GREEN_BOND"] = 0.20
    w["INTL_EQ"] = 0.10

    ann_turnover = 0.5
    cost_ratio = 0.01

    if breach_kind == "neg_weight":
        w["LARGE_CAP"] = -0.05
        w["TBILL_CASH"] = 0.25
    elif breach_kind == "leverage_sum":
        w["AA_BOND"] = 0.45
    elif breach_kind == "excess_equity":
        w = {c: 0.0 for c in ASSET_CODES}
        w["INTL_EQ"] = 0.25
        w["ESG_EQ"] = 0.25
        w["LARGE_CAP"] = 0.25
        w["MID_CAP"] = 0.20
        w["TBILL_CASH"] = 0.05
    elif breach_kind == "excess_single":
        w["TBILL_CASH"] = 0.55
        w["AA_BOND"] = 0.25
        w["AAA_BOND"] = 0.20
    elif breach_kind == "expired_sebi":
        as_of = mandate.assessed_at + timedelta(days=400)
    elif breach_kind == "no_consent":
        mandate = replace(mandate, consent_signed=False)
    elif breach_kind == "excess_turnover":
        ann_turnover = 6.2
    elif breach_kind == "excess_cost":
        cost_ratio = 0.21

    verdict = evaluate_compliance(
        mandate,
        current_weights={},
        proposed_weights=w,
        as_of=as_of,
        annualized_turnover=ann_turnover,
        cumulative_cost_ratio=cost_ratio,
    )
    assert verdict.status != ComplianceStatus.PASS


@settings(max_examples=20, deadline=None)
@given(
    rows=st.integers(min_value=2, max_value=15),
    corrupt_idx=st.integers(min_value=0, max_value=20),
    bad_val=st.sampled_from([float("nan"), float("inf"), -5.0, 0.0]),
)
def test_ledoit_wolf_spd_and_price_sanitizer_resilience(
    rows: int,
    corrupt_idx: int,
    bad_val: float,
) -> None:
    """Ledoit-Wolf always returns SPD covariance and sanitizer repairs bad prices."""
    rng = np.random.default_rng(rows)
    rets = rng.normal(0.0, 0.01, size=(rows, _N_ASSETS))
    cov = ledoit_wolf_shrinkage_cov(rets)
    assert cov.shape == (_N_ASSETS, _N_ASSETS)
    assert np.allclose(cov, cov.T, atol=1e-12)
    assert float(np.min(np.linalg.eigvalsh(cov))) > 0.0

    df = generate_synthetic_market(seed=42, days=5)
    idx = corrupt_idx % len(df)
    df.loc[df.index[idx], "close_price"] = bad_val
    clean = sanitize_market_prices(df)
    assert np.all(np.isfinite(clean["close_price"]))
    assert (clean["close_price"] > 0.0).all()
    assert bool(clean["is_stale"].any())
