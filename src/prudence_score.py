"""
Financing Prudence Scoring Module.

Scores companies on 5 financial prudence dimensions using SEC EDGAR
standardized Balance Sheet and Cash Flow data:

1. Liquidity       -- Cash / Current Liabilities (higher = better)
2. Equity Ratio    -- Equity / Assets (higher = better)
3. OCF Generation  -- Operating CF / Assets (higher = better)
4. Payout Discipline -- Total Returns / |Operating CF| (lower = better, inverted)
5. Deleveraging    -- -NetDebtChange / Assets (higher = better)

Each dimension is normalized 0-100 via min-max scaling; the composite score
is the unweighted mean of all five dimensions.
"""

import pandas as pd
import numpy as np
from typing import List

from secfsdstools.e_collector.companycollecting import CompanyReportCollector
from secfsdstools.u_usecases.bulk_loading import default_postloadfilter
from secfsdstools.f_standardize.bs_standardize import BalanceSheetStandardizer
from secfsdstools.f_standardize.cf_standardize import CashFlowStandardizer

from src.sector_utils import get_sector_ciks, get_company_info


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _collect_bs_data(ciks: List[int]) -> pd.DataFrame:
    """Collect and standardize Balance Sheet data for a list of CIKs."""
    collector = CompanyReportCollector.get_company_collector(
        ciks=ciks, forms_filter=['10-K', '10-Q'], stmt_filter=['BS'])
    raw = collector.collect()
    filtered = default_postloadfilter(raw)
    joined = filtered.join()
    return joined.present(BalanceSheetStandardizer())


def _collect_cf_data(ciks: List[int]) -> pd.DataFrame:
    """Collect and standardize Cash Flow data for a list of CIKs."""
    collector = CompanyReportCollector.get_company_collector(
        ciks=ciks, forms_filter=['10-K', '10-Q'], stmt_filter=['CF'])
    raw = collector.collect()
    filtered = default_postloadfilter(raw)
    joined = filtered.join()
    return joined.present(CashFlowStandardizer())


def _prepare_bs(df: pd.DataFrame, start_date: str, end_date: str) -> pd.DataFrame:
    """Filter BS data to date range, deduplicate, return latest per company."""
    bs = df[(df['date'] >= start_date) & (df['date'] <= end_date)].copy()
    bs = (bs.sort_values(['cik', 'date', 'filed'])
            .drop_duplicates(subset=['cik', 'date'], keep='last'))
    # Return the latest row per company
    return bs.sort_values('date').groupby('cik').last().reset_index()


# Cash-flow columns that represent period FLOWS (cumulative over `qtrs`
# quarters) and must be annualized before cross-company comparison. Balance
# sheet items (Cash, Assets, Equity, ...) are point-in-time and never scaled.
_CF_FLOW_COLS = [
    'NetCashProvidedByUsedInOperatingActivities',
    'PaymentsOfDividends',
    'PaymentsForRepurchaseOfCommonStock',
    'ProceedsFromIssuanceOfDebt',
    'RepaymentsOfDebt',
]


def _annualize_cf_flows(cf: pd.DataFrame) -> pd.DataFrame:
    """Scale interim cumulative flows to a 12-month (annual) basis.

    A Q1 filing carries 3-month flows (qtrs=1), a 10-K carries 12-month flows
    (qtrs=4). Multiplying each flow by 4/qtrs puts every company on a
    comparable annual basis so a 3-month OCF is never compared to a 12-month
    OCF. FY rows (qtrs=4) are unchanged (factor 1.0).
    """
    cf = cf.copy()
    factor = 4.0 / cf['qtrs']
    for col in _CF_FLOW_COLS:
        if col in cf.columns:
            cf[col] = cf[col] * factor
    return cf


def _prepare_cf(df: pd.DataFrame, start_date: str, end_date: str) -> pd.DataFrame:
    """Filter CF cumulative rows to date range, deduplicate, annualize, return latest per company."""
    cf = df[(df['date'] >= start_date) & (df['date'] <= end_date)].copy()
    # Keep cumulative rows matching fiscal period
    cf = cf[
        ((cf['fp'] == 'Q1') & (cf['qtrs'] == 1)) |
        ((cf['fp'] == 'Q2') & (cf['qtrs'] == 2)) |
        ((cf['fp'] == 'Q3') & (cf['qtrs'] == 3)) |
        ((cf['fp'] == 'FY') & (cf['qtrs'] == 4))
    ].copy()
    cf = (cf.sort_values(['cik', 'date', 'filed'])
            .drop_duplicates(subset=['cik', 'date'], keep='last'))
    latest = cf.sort_values('date').groupby('cik').last().reset_index()
    # Normalize mixed period lengths (Q1=3mo, FY=12mo) to an annual basis.
    return _annualize_cf_flows(latest)


def _compute_raw_metrics(bs_latest: pd.DataFrame,
                         cf_latest: pd.DataFrame) -> pd.DataFrame:
    """Merge BS and CF data, compute 5 raw prudence metrics.

    Parameters
    ----------
    bs_latest : DataFrame with one row per cik, must contain columns:
        cik, Cash, Assets, LiabilitiesCurrent, Equity
    cf_latest : DataFrame with one row per cik, must contain columns:
        cik, NetCashProvidedByUsedInOperatingActivities,
        PaymentsOfDividends, PaymentsForRepurchaseOfCommonStock,
        ProceedsFromIssuanceOfDebt, RepaymentsOfDebt

    Returns
    -------
    DataFrame with columns: cik, liquidity, equity_ratio, ocf_to_assets,
        payout_ratio, deleveraging
    """
    # --- validate expected schema: fail loudly instead of silently zeroing ---
    # (Guards against standardizer column-name drift.)
    required_bs = ['Cash', 'Assets', 'LiabilitiesCurrent', 'Equity']
    missing_bs = [c for c in required_bs if c not in bs_latest.columns]
    ocf_col = 'NetCashProvidedByUsedInOperatingActivities'
    missing_cf = [] if ocf_col in cf_latest.columns else [ocf_col]
    if missing_bs or missing_cf:
        raise KeyError(
            'prudence_score: standardizer output is missing required columns '
            f'(BS: {missing_bs}, CF: {missing_cf}). Column schema changed - '
            'refusing to score with silently-degraded metrics.')

    sc = bs_latest[['cik'] + required_bs].copy()
    # Optional CF components default to 0 (legitimately absent = no such flow);
    # OCF is required and validated above.
    optional_cf = ['PaymentsOfDividends', 'PaymentsForRepurchaseOfCommonStock',
                   'ProceedsFromIssuanceOfDebt', 'RepaymentsOfDebt']
    cf_cols = ['cik', ocf_col] + optional_cf
    cf_sub = cf_latest[[c for c in cf_cols if c in cf_latest.columns]].copy()
    sc = sc.merge(cf_sub, on='cik', how='outer')
    for col in optional_cf:
        if col not in sc.columns:
            sc[col] = np.nan

    sc['liquidity'] = sc['Cash'] / sc['LiabilitiesCurrent'].replace(0, np.nan)
    sc['equity_ratio'] = sc['Equity'] / sc['Assets'].replace(0, np.nan)
    sc['ocf_to_assets'] = sc[ocf_col] / sc['Assets'].replace(0, np.nan)

    # Dividends / buybacks are stored NEGATIVE by the standardizer
    # (PrePivotCorrectSign forces outflow_tags negative); take magnitudes.
    sc['total_returns'] = (
        sc['PaymentsOfDividends'].fillna(0).abs()
        + sc['PaymentsForRepurchaseOfCommonStock'].fillna(0).abs()
    )
    # Payout risk = capital returned / operating cash generated.
    # Do NOT abs() the denominator: a firm with OCF <= 0 that still pays out
    # is a red flag, not a benign positive ratio. Split into cases:
    #   OCF > 0            -> real ratio
    #   OCF <= 0, returns>0 -> unsustainable payout: flag as NaN (scored WORST)
    #   OCF <= 0, returns==0 -> no capital returned: not a payout risk (0.0)
    ocf = sc[ocf_col]
    payout = sc['total_returns'] / ocf.where(ocf > 0)   # OCF<=0 -> NaN
    safe = (ocf <= 0) & (sc['total_returns'] <= 0)
    sc['payout_ratio'] = payout.mask(safe, 0.0)

    # net_debt_chg = new borrowing (Proceeds, +) + repayments (stored NEGATIVE).
    # deleveraging = -net_debt_chg / Assets: positive when a firm nets down debt.
    sc['net_debt_chg'] = (
        sc['ProceedsFromIssuanceOfDebt'].fillna(0)
        + sc['RepaymentsOfDebt'].fillna(0)
    )
    sc['deleveraging'] = -sc['net_debt_chg'] / sc['Assets'].replace(0, np.nan)

    return sc


def _normalize_scores(df: pd.DataFrame) -> pd.DataFrame:
    """Apply min-max 0-100 normalization and compute composite score.

    Operates on a DataFrame that already has the 5 raw metric columns:
    liquidity, equity_ratio, ocf_to_assets, payout_ratio, deleveraging.

    Returns the same DataFrame with added s_* score columns and composite.
    """
    def _norm(s: pd.Series, higher_better: bool = True) -> pd.Series:
        # Missing data is NOT rewarded: instead of median-fill (which lands
        # opaque filers mid-pack), missing values are penalized to the worst
        # score (0). Present values are winsorized at the 5th/95th percentile
        # before min-max scaling so a single extreme value cannot flatten the
        # rest of the distribution.
        s = s.astype(float)
        mask = s.notna()
        present = s[mask]
        if len(present) == 0:
            return pd.Series(0.0, index=s.index)  # all missing -> all worst
        lo, hi = present.quantile(0.05), present.quantile(0.95)
        if hi <= lo:                              # too few / degenerate spread
            lo, hi = present.min(), present.max()
        if hi == lo:
            base = pd.Series(50.0, index=s.index)  # no spread -> neutral
        else:
            clipped = s.clip(lo, hi)
            base = (clipped - lo) / (hi - lo) * 100
            if not higher_better:
                base = 100 - base
        # Penalize missingness: NaN inputs -> 0 (worst), regardless of direction.
        return base.where(mask, 0.0)

    df = df.copy()
    df['s_liquidity'] = _norm(df['liquidity'], higher_better=True)
    df['s_equity'] = _norm(df['equity_ratio'], higher_better=True)
    df['s_ocf'] = _norm(df['ocf_to_assets'], higher_better=True)
    df['s_payout'] = _norm(df['payout_ratio'], higher_better=False)
    df['s_delev'] = _norm(df['deleveraging'], higher_better=True)

    dim_cols = ['s_liquidity', 's_equity', 's_ocf', 's_payout', 's_delev']
    df['composite'] = df[dim_cols].mean(axis=1)
    return df


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def compute_prudence_scores(ciks: List[int],
                            start_date: str = '2024-01-01',
                            end_date: str = '2025-12-31') -> pd.DataFrame:
    """Score a list of companies by CIK on financing prudence.

    Parameters
    ----------
    ciks : list of int
        Company CIK identifiers to score.
    start_date : str
        Start of analysis window (YYYY-MM-DD).
    end_date : str
        End of analysis window (YYYY-MM-DD).

    Returns
    -------
    DataFrame sorted by composite score (descending) with columns:
        cik, liquidity, equity_ratio, ocf_to_assets, payout_ratio,
        deleveraging, s_liquidity, s_equity, s_ocf, s_payout, s_delev,
        composite
    """
    print(f'Collecting Balance Sheet data for {len(ciks)} companies...')
    bs_df = _collect_bs_data(ciks)
    print(f'Collecting Cash Flow data for {len(ciks)} companies...')
    cf_df = _collect_cf_data(ciks)

    bs_latest = _prepare_bs(bs_df, start_date, end_date)
    cf_latest = _prepare_cf(cf_df, start_date, end_date)

    sc = _compute_raw_metrics(bs_latest, cf_latest)
    sc = _normalize_scores(sc)

    return sc.sort_values('composite', ascending=False).reset_index(drop=True)


def score_by_sic(sic_codes: List[int],
                 start_date: str = '2024-01-01',
                 end_date: str = '2025-12-31') -> pd.DataFrame:
    """Score all companies in given SIC sectors on financing prudence.

    Enriches results with ticker, company name, and industry title.

    Parameters
    ----------
    sic_codes : list of int
        SIC industry codes (e.g. [3711] for motor vehicles).
    start_date : str
        Start of analysis window (YYYY-MM-DD).
    end_date : str
        End of analysis window (YYYY-MM-DD).

    Returns
    -------
    DataFrame sorted by composite score (descending) with company metadata
    columns prepended: ticker, title, industry_name.
    """
    all_ciks = []
    for sic in sic_codes:
        all_ciks.extend(get_sector_ciks(sic))
    all_ciks = sorted(set(all_ciks))

    if not all_ciks:
        print(f'No companies found for SIC codes: {sic_codes}')
        return pd.DataFrame()

    print(f'Found {len(all_ciks)} companies across SIC codes {sic_codes}')
    scores = compute_prudence_scores(all_ciks, start_date, end_date)

    # Enrich with company metadata
    def _enrich(cik):
        info = get_company_info(cik)
        if info is None:
            return pd.Series({'ticker': '', 'title': '', 'industry_name': ''})
        from src.sector_utils import get_sector_name
        ind_name = get_sector_name(info['industry']) or ''
        return pd.Series({
            'ticker': info.get('ticker', ''),
            'title': info.get('title', ''),
            'industry_name': ind_name,
        })

    meta = scores['cik'].apply(_enrich)
    scores = pd.concat([meta, scores], axis=1)

    return scores
