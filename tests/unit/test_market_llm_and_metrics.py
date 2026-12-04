"""Unit tests covering config guards, market CSV/yfinance fallback, LLM router, and metrics."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest
import yfinance as yf
from pydantic import ValidationError

from apms.agents.llm import deterministic_macro_regime, resolve_macro_regime
from apms.config import Settings
from apms.market.fetcher import fetch_market_prices_with_fallback
from apms.market.scenarios import InvalidMarketDataError, StressScenario, inject_stress_scenario
from apms.market.synthetic import generate_synthetic_market, load_prices_from_csv
from apms.simulation.metrics import compute_portfolio_metrics


def test_config_rejects_disabled_strict_msgpack() -> None:
    with pytest.raises(ValidationError, match="LANGGRAPH_STRICT_MSGPACK"):
        Settings(langgraph_strict_msgpack=False)


def test_deterministic_macro_regime_covers_all_regimes() -> None:
    assert deterministic_macro_regime(
        equity_20d_ret=0.0, fi_20d_ret=0.0, realized_vol_20d=0.1, shock_label="LIQUIDITY_CRASH"
    ).regime == "RISK_OFF"
    assert deterministic_macro_regime(
        equity_20d_ret=0.0,
        fi_20d_ret=0.0,
        realized_vol_20d=0.1,
        shock_label="RATE_HIKE_DURATION_SELLOFF",
    ).regime == "RATE_HIKE"
    assert deterministic_macro_regime(
        equity_20d_ret=0.0, fi_20d_ret=0.0, realized_vol_20d=0.1, shock_label="STAGFLATION_SPIKE"
    ).regime == "STAGFLATION"
    assert deterministic_macro_regime(
        equity_20d_ret=0.05, fi_20d_ret=0.01, realized_vol_20d=0.12
    ).regime == "EXPANSION"
    assert deterministic_macro_regime(
        equity_20d_ret=-0.03, fi_20d_ret=-0.03, realized_vol_20d=0.15
    ).regime == "STAGFLATION"
    assert deterministic_macro_regime(
        equity_20d_ret=0.02, fi_20d_ret=0.0, realized_vol_20d=0.18
    ).regime == "RECOVERY"
    assert deterministic_macro_regime(
        equity_20d_ret=0.0, fi_20d_ret=0.0, realized_vol_20d=0.12
    ).regime == "NORMAL"


async def test_hybrid_llm_router_fallback_on_provider_errors() -> None:
    settings = Settings(
        llm_mode="hybrid",
        groq_api_key="fake-groq",
        google_api_key="fake-gemini",
    )
    bad_runnable = MagicMock()
    bad_runnable.ainvoke = AsyncMock(side_effect=RuntimeError("HTTP 429 rate limited"))

    with (
        patch("apms.agents.llm.ChatGroq") as mock_groq,
        patch("apms.agents.llm.ChatGoogleGenerativeAI") as mock_gemini,
    ):
        mock_groq.return_value.with_structured_output.return_value = bad_runnable
        mock_gemini.return_value.with_structured_output.return_value = bad_runnable

        out = await resolve_macro_regime(
            equity_20d_ret=0.04,
            fi_20d_ret=0.01,
            realized_vol_20d=0.12,
            allow_live_call=True,
            settings=settings,
        )
        assert out.provider == "deterministic"
        assert out.regime == "EXPANSION"


def test_csv_loader_stress_and_yfinance_cache_roundtrip(tmp_path: Path) -> None:
    df = generate_synthetic_market(seed=7, days=20)
    wide = df.pivot(index="trade_date", columns="asset_code", values="close_price")
    csv_path = tmp_path / "prices.csv"
    wide.to_csv(csv_path)

    loaded = load_prices_from_csv(csv_path)
    assert len(loaded) == 20 * 12

    shocked = inject_stress_scenario(loaded, StressScenario.FLASH_CRASH, trigger_day=10)
    assert (shocked["close_price"] > 0).all()

    with pytest.raises(FileNotFoundError):
        load_prices_from_csv(tmp_path / "does_not_exist.csv")

    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("trade_date,GSEC\n", encoding="utf-8")
    with pytest.raises(InvalidMarketDataError):
        load_prices_from_csv(empty_csv)

    with patch("apms.market.fetcher.yf.download", side_effect=yf.exceptions.YFRateLimitError()):
        fb = fetch_market_prices_with_fallback(
            start=date(2024, 1, 2), cache_dir=tmp_path, seed=7, days=20
        )
        assert len(fb) == 20 * 12

    # Cache hit respects requested days truncation cleanly
    from apms.market.fetcher import _save_cache

    cache_stem = tmp_path / "yfinance_2024-01-02_2024-02-03"
    _save_cache(df, cache_stem)
    cached_trimmed = fetch_market_prices_with_fallback(
        start=date(2024, 1, 2), end=date(2024, 2, 3), cache_dir=tmp_path, seed=7, days=10
    )
    assert cached_trimmed["trading_day"].max() == 10
    assert len(cached_trimmed) == 10 * 12


def test_portfolio_metrics_edge_and_normal_cases() -> None:
    single = compute_portfolio_metrics(
        external_code="A1",
        archetype="CONSERVATIVE",
        nav_series=[100.0],
        annualized_turnover=0.0,
        total_fees=0.0,
        orders_executed=0,
    )
    assert single.cagr == 0.0 and single.max_drawdown == 0.0

    # Simulate upward path with a mid-horizon dip
    navs = [100.0 * (1.0004**i) for i in range(252)]
    navs[100] = navs[99] * 0.94
    pm = compute_portfolio_metrics(
        external_code="A2",
        archetype="MODERATE",
        nav_series=navs,
        annualized_turnover=1.2,
        total_fees=150.0,
        orders_executed=12,
    )
    assert pm.cagr > 0.0 and np.isfinite(pm.sharpe) and pm.max_drawdown > 0.05
