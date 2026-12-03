# APMS Regulatory Compliance Matrix (Policy `2026.1`)

Every portfolio rebalance and individual order MUST pass the deterministic Python compliance engine (`src/apms/compliance/rules.py`) before any ledger posting occurs. LLMs never evaluate, override, or waive compliance rules.

---

## 1. Client Suitability Archetypes

| Archetype | Risk Aversion | Max Equity | Min Cash | Max Single | HY Allowed | ESG Only | Max FI Duration | Max Drawdown |
|---|---:|---:|---:|---:|---|---|---:|---:|
| `CONSERVATIVE` | `8.0` | `20%` | `10%` | `25%` | `False` | `False` | `5.0y` | `8%` |
| `MODERATE` | `4.0` | `50%` | `5%` | `25%` | `False` | `False` | `6.0y` | `15%` |
| `GROWTH` | `2.0` | `80%` | `3%` | `25%` | `True` | `False` | `7.0y` | `22%` |
| `AGGRESSIVE` | `1.2` | `90%` | `2%` | `30%` | `True` | `False` | `8.0y` | `30%` |
| `ESG_INSTITUTIONAL` | `5.0` | `45%` | `8%` | `25%` | `False` | `True` | `5.5y` | `12%` |

*(Individual client accounts add per-account AUM heterogeneity, subtle cap adjustments, custom `restricted_tickers`, and mid-horizon profile downgrade/renewal events.)*

---

## 2. SEBI Investment Adviser (IA) + FINRA Rule 2111 / Reg BI Rule Matrix

| Rule ID | Regulation | Formula / Condition | Stage | Outcome |
|---|---|---|---|---|
| `SEBI_CONSENT_MISSING` | SEBI IA Regs | `consent_signed == True` | Pre-trade | `REJECT` |
| `SEBI_AGREEMENT_MISSING` | SEBI IA Regs | `advisory_agreement_signed == True` | Pre-trade | `REJECT` |
| `SEBI_PROFILE_EXPIRED` | SEBI IA Regs | `(as_of - assessed_at) <= 365d` and `as_of <= expires_at` | Pre-trade | `REJECT` |
| `MANDATE_NO_SHORT_NO_LEVERAGE` | Client Mandate | `0 <= w_i <= 1.0` for all assets | Pre & Post | `REJECT` |
| `MANDATE_SUM_WEIGHTS` | Client Mandate | `abs(sum(w_i) - 1.0) <= 1e-4` | Pre & Post | `REJECT` |
| `MANDATE_MAX_EQUITY` | Client Mandate | `sum(w_i * is_equity_i) <= max_equity` | Pre & Post | `REJECT` |
| `MANDATE_MAX_FI_DURATION` | Client Mandate | `sum(w_i * duration_i) <= max_fi_duration` | Pre & Post | `REJECT` |
| `MANDATE_MAX_SINGLE` | Concentration | `max(w_i) <= max_single` | Pre & Post | `REJECT` |
| `MANDATE_NO_HY` | Client Mandate | `w[HY_CREDIT] == 0` when `allow_hy == False` | Pre & Post | `REJECT` |
| `MANDATE_ESG_ONLY` | ESG Mandate | `sum(w_i where not esg_eligible) == 0` when `esg_only == True` | Pre & Post | `REJECT` |
| `MANDATE_RESTRICTED_TICKER` | Client Mandate | `w[t] == 0` for all `t in restricted_tickers` | Pre & Post | `REJECT` |
| `MANDATE_MIN_CASH` | Liquidity Floor | `effective_cash_weight >= min_cash` | Pre & Post | `REJECT` |
| `FINRA_TURNOVER_CEILING` | FINRA Rule 2111 | `annualized_turnover + 0.5 * L1(w - w_cur) < 6.0` | Pre-trade | `REJECT` |
| `FINRA_COST_TO_EQUITY` | FINRA Rule 2111 | `cumulative_cost_ratio + trade_cost_ratio < 0.20` | Pre-trade | `REJECT` |
| `FINRA_DRIFT_DEADBAND` | Reg BI / Cost | `L1(w - w_cur) >= 0.015` unless active mandate breach | Pre-trade | `REJECT` (skip) |
| `CB_DRAWDOWN_ESCALATION` | Risk Governance | `current_drawdown >= max_drawdown` without strictly defensive de-risk | Pre-trade | `ESCALATE_HITL` |
