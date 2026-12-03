"""Deterministic macro-regime scorer and bounded Groq/Gemini hybrid LLM router."""

from __future__ import annotations

import logging
from typing import Literal

from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from pydantic import BaseModel, Field

from apms.config import Settings, get_settings

logger = logging.getLogger(__name__)

MacroRegimeLabel = Literal[
    "EXPANSION",
    "RATE_HIKE",
    "RISK_OFF",
    "STAGFLATION",
    "RECOVERY",
    "NORMAL",
]


class MacroRegimeOutput(BaseModel):
    """Structured macro-regime view emitted to all portfolio agents in a cycle."""

    regime: MacroRegimeLabel
    confidence: float = Field(ge=0.0, le=1.0)
    equity_tilt_bps: int = Field(ge=-500, le=500)
    rationale: str = Field(max_length=280)
    provider: str = Field(default="deterministic")


def deterministic_macro_regime(
    *,
    equity_20d_ret: float,
    fi_20d_ret: float,
    realized_vol_20d: float,
    shock_label: str | None = None,
) -> MacroRegimeOutput:
    """Zero-API deterministic macro-regime classifier from trailing returns and shocks."""
    if shock_label in {"LIQUIDITY_CRASH", "FLASH_CRASH", "CREDIT_SPREAD_BLOWOUT"}:
        return MacroRegimeOutput(
            regime="RISK_OFF",
            confidence=0.92,
            equity_tilt_bps=-300,
            rationale=f"Defensive risk-off stance triggered by {shock_label}.",
            provider="deterministic",
        )
    if shock_label == "RATE_HIKE_DURATION_SELLOFF":
        return MacroRegimeOutput(
            regime="RATE_HIKE",
            confidence=0.90,
            equity_tilt_bps=-150,
            rationale="Duration stress regime triggered by rate-hike selloff.",
            provider="deterministic",
        )
    if shock_label == "STAGFLATION_SPIKE":
        return MacroRegimeOutput(
            regime="STAGFLATION",
            confidence=0.90,
            equity_tilt_bps=-200,
            rationale="Stagflation shock: equity and nominal bond headwinds.",
            provider="deterministic",
        )
    if shock_label == "EQUITY_CONCENTRATION_MELT_UP":
        return MacroRegimeOutput(
            regime="EXPANSION",
            confidence=0.85,
            equity_tilt_bps=120,
            rationale="Equity melt-up: trim concentration via mandate bounds.",
            provider="deterministic",
        )

    if realized_vol_20d > 0.24 or equity_20d_ret < -0.04:
        return MacroRegimeOutput(
            regime="RISK_OFF",
            confidence=0.82,
            equity_tilt_bps=-220,
            rationale="Elevated volatility or negative 20d equity momentum.",
            provider="deterministic",
        )
    if equity_20d_ret < -0.015 and fi_20d_ret < -0.015:
        return MacroRegimeOutput(
            regime="STAGFLATION",
            confidence=0.78,
            equity_tilt_bps=-150,
            rationale="Joint equity and fixed-income drawdown indicates inflation pressure.",
            provider="deterministic",
        )
    if fi_20d_ret < -0.02:
        return MacroRegimeOutput(
            regime="RATE_HIKE",
            confidence=0.76,
            equity_tilt_bps=-80,
            rationale="Fixed-income repricing points to tighter rates.",
            provider="deterministic",
        )
    if equity_20d_ret > 0.03 and realized_vol_20d < 0.16:
        return MacroRegimeOutput(
            regime="EXPANSION",
            confidence=0.84,
            equity_tilt_bps=150,
            rationale="Positive equity trend with contained realized volatility.",
            provider="deterministic",
        )
    if equity_20d_ret > 0.015:
        return MacroRegimeOutput(
            regime="RECOVERY",
            confidence=0.75,
            equity_tilt_bps=100,
            rationale="Constructive equity recovery regime.",
            provider="deterministic",
        )
    return MacroRegimeOutput(
        regime="NORMAL",
        confidence=0.72,
        equity_tilt_bps=0,
        rationale="Balanced baseline macro conditions.",
        provider="deterministic",
    )


async def resolve_macro_regime(
    *,
    equity_20d_ret: float,
    fi_20d_ret: float,
    realized_vol_20d: float,
    shock_label: str | None = None,
    allow_live_call: bool = False,
    settings: Settings | None = None,
) -> MacroRegimeOutput:
    """Resolve macro regime view (deterministic offline or Groq/Gemini bounded hybrid)."""
    cfg = settings or get_settings()
    if cfg.llm_mode != "hybrid" or not allow_live_call:
        return deterministic_macro_regime(
            equity_20d_ret=equity_20d_ret,
            fi_20d_ret=fi_20d_ret,
            realized_vol_20d=realized_vol_20d,
            shock_label=shock_label,
        )

    prompt = (
        "Classify macro regime for multi-asset portfolio tilts. "
        f"eq_20d={equity_20d_ret:.4f}, fi_20d={fi_20d_ret:.4f}, "
        f"vol_20d={realized_vol_20d:.4f}, shock={shock_label or 'NONE'}. "
        "Return regime, confidence [0,1], equity_tilt_bps [-500,500], concise rationale."
    )

    if cfg.groq_api_key:
        for model_name in (cfg.groq_primary_model, cfg.groq_fallback_model):
            try:
                llm = ChatGroq(
                    model=model_name,
                    api_key=cfg.groq_api_key,
                    temperature=0.0,
                    max_tokens=180,
                    timeout=8.0,
                ).with_structured_output(MacroRegimeOutput, method="json_schema")
                out = await llm.ainvoke(prompt)
                if isinstance(out, MacroRegimeOutput):
                    return out.model_copy(update={"provider": f"groq:{model_name}"})
            except Exception as exc:
                logger.warning("Groq %s failed (%s); trying fallback.", model_name, exc)

    if cfg.google_api_key:
        for model_name in (cfg.gemini_primary_model, cfg.gemini_fallback_model):
            try:
                llm = ChatGoogleGenerativeAI(
                    model=model_name,
                    google_api_key=cfg.google_api_key,
                    temperature=0.0,
                    max_output_tokens=180,
                    timeout=8.0,
                ).with_structured_output(MacroRegimeOutput, method="json_schema")
                out = await llm.ainvoke(prompt)
                if isinstance(out, MacroRegimeOutput):
                    return out.model_copy(update={"provider": f"gemini:{model_name}"})
            except Exception as exc:
                logger.warning("Gemini %s failed (%s); falling back.", model_name, exc)

    return deterministic_macro_regime(
        equity_20d_ret=equity_20d_ret,
        fi_20d_ret=fi_20d_ret,
        realized_vol_20d=realized_vol_20d,
        shock_label=shock_label,
    )
