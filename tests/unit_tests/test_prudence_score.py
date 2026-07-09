"""
Unit tests for prudence_score.py pure scoring functions.

Uses synthetic DataFrames -- no SEC data download required.
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))

import numpy as np
import pandas as pd

from src.prudence_score import _compute_raw_metrics, _normalize_scores, _prepare_cf


def _make_bs(rows):
    """Build a minimal BS DataFrame from list of dicts."""
    cols = ['cik', 'Cash', 'Assets', 'LiabilitiesCurrent', 'Equity']
    df = pd.DataFrame(rows, columns=cols)
    return df


def _make_cf(rows):
    """Build a minimal CF DataFrame from list of dicts."""
    cols = ['cik', 'NetCashProvidedByUsedInOperatingActivities',
            'PaymentsOfDividends', 'PaymentsForRepurchaseOfCommonStock',
            'ProceedsFromIssuanceOfDebt', 'RepaymentsOfDebt']
    df = pd.DataFrame(rows, columns=cols)
    return df


# ---- test _normalize_scores ----

def test_normalize_scores():
    """Min-max scaling: best company gets 100, worst gets 0 for each dimension."""
    data = pd.DataFrame({
        'cik': [1, 2, 3],
        'liquidity':    [0.5, 1.0, 1.5],   # higher = better
        'equity_ratio': [0.2, 0.4, 0.6],   # higher = better
        'ocf_to_assets':[0.05, 0.10, 0.15], # higher = better
        'payout_ratio': [0.3, 0.6, 0.9],   # lower = better (inverted)
        'deleveraging': [0.0, 0.05, 0.10],  # higher = better
    })
    result = _normalize_scores(data)

    # Company 3 has highest liquidity -> 100
    assert result.loc[result.cik == 3, 's_liquidity'].iloc[0] == 100.0
    # Company 1 has lowest liquidity -> 0
    assert result.loc[result.cik == 1, 's_liquidity'].iloc[0] == 0.0

    # Payout is inverted: lowest raw ratio (company 1) -> highest score
    assert result.loc[result.cik == 1, 's_payout'].iloc[0] == 100.0
    assert result.loc[result.cik == 3, 's_payout'].iloc[0] == 0.0

    # Composite is the mean of all 5 dimension scores
    for _, row in result.iterrows():
        expected = np.mean([row['s_liquidity'], row['s_equity'], row['s_ocf'],
                            row['s_payout'], row['s_delev']])
        assert abs(row['composite'] - expected) < 1e-9

    print('PASS: test_normalize_scores')


def test_normalize_edge_cases():
    """Identical values -> 50; NaN filled with median."""
    # All same values
    data = pd.DataFrame({
        'cik': [1, 2, 3],
        'liquidity':    [1.0, 1.0, 1.0],
        'equity_ratio': [0.5, 0.5, 0.5],
        'ocf_to_assets':[0.1, 0.1, 0.1],
        'payout_ratio': [0.4, 0.4, 0.4],
        'deleveraging': [0.0, 0.0, 0.0],
    })
    result = _normalize_scores(data)
    # When all values identical, score should be 50
    assert all(result['s_liquidity'] == 50.0)
    assert all(result['s_payout'] == 50.0)
    assert all(result['composite'] == 50.0)

    print('PASS: test_normalize_edge_cases')


def test_missing_metric_is_penalized_not_midpack():
    """Finding 3: a missing metric must score WORST (0), never median/mid-pack.

    Opaque filers who omit disclosure must not land mid-pack.
    """
    data = pd.DataFrame({
        'cik': [1, 2, 3],
        'liquidity':    [0.5, np.nan, 1.5],   # cik 2 missing
        'equity_ratio': [0.2, 0.4, 0.6],
        'ocf_to_assets':[0.05, 0.10, 0.15],
        'payout_ratio': [0.3, 0.6, 0.9],
        'deleveraging': [0.0, 0.05, 0.10],
    })
    result = _normalize_scores(data)
    s_missing = result.loc[result.cik == 2, 's_liquidity'].iloc[0]
    # Missing -> worst (0), NOT median-filled mid-pack (~50)
    assert s_missing == 0.0
    # It must not beat any firm that actually disclosed
    others = result.loc[result.cik != 2, 's_liquidity']
    assert (s_missing <= others).all()

    print('PASS: test_missing_metric_is_penalized_not_midpack')


def test_payout_negative_ocf_dividend_payer_scores_worst():
    """Finding 1: a firm with NEGATIVE OCF that still pays out must score BAD.

    The old abs()-denominator produced a benign positive ratio, masking the
    red flag. New behavior: neg-OCF payout is flagged (NaN) -> worst score.
    """
    bs = _make_bs([
        [1, 500, 2000, 1000, 800],
        [2, 300, 1500, 600, 600],
        [3, 100, 1000, 500, 400],
    ])
    cf = _make_cf([
        # cik, OperatingCF, Dividends, Buybacks, DebtProceeds, DebtRepayments
        [1, 400, -100, -50, 0, 0],   # healthy payer (ratio 0.375)
        [2, 200, -20, 0, 0, 0],      # healthy payer (ratio 0.10, lowest)
        [3, -100, -10, 0, 0, 0],     # NEGATIVE OCF, small dividend
    ])
    raw = _compute_raw_metrics(bs, cf)

    # Old abs()-denominator would give cik3 ratio 10/100 = 0.1 -- a benign,
    # even *good-looking* number. New behavior flags it (NaN).
    p3 = raw.loc[raw.cik == 3, 'payout_ratio'].iloc[0]
    assert pd.isna(p3), f'expected flagged/NaN payout for neg-OCF payer, got {p3}'

    scored = _normalize_scores(raw)
    s3 = scored.loc[scored.cik == 3, 's_payout'].iloc[0]
    s2 = scored.loc[scored.cik == 2, 's_payout'].iloc[0]  # healthiest payer
    # neg-OCF payer scores worst (0), well below the healthy low-payout firm
    assert s3 == 0.0
    assert s3 < s2

    print('PASS: test_payout_negative_ocf_dividend_payer_scores_worst')


def test_payout_negative_ocf_no_returns_not_penalized():
    """Finding 1: neg-OCF with ZERO capital return is not a payout red flag.

    A firm that returns nothing shouldn't be flagged on the payout axis.
    """
    bs = _make_bs([[1, 100, 1000, 500, 400]])
    cf = _make_cf([[1, -100, 0, 0, 0, 0]])  # neg OCF, no dividends/buybacks
    raw = _compute_raw_metrics(bs, cf)
    p1 = raw.loc[raw.cik == 1, 'payout_ratio'].iloc[0]
    assert p1 == 0.0

    print('PASS: test_payout_negative_ocf_no_returns_not_penalized')


def test_prepare_cf_annualizes_interim_flows():
    """Finding 2: interim (Q1) flows are annualized so they compare to FY flows.

    A Q1 filer contributing 3-month OCF must be scaled to a 12-month basis,
    not compared raw against a 10-K (FY) filer's 12-month OCF.
    """
    cols = ['cik', 'date', 'filed', 'fp', 'qtrs',
            'NetCashProvidedByUsedInOperatingActivities',
            'PaymentsOfDividends', 'PaymentsForRepurchaseOfCommonStock',
            'ProceedsFromIssuanceOfDebt', 'RepaymentsOfDebt']
    cf = pd.DataFrame([
        # FY filer: 12-month OCF = 400
        [1, '2024-12-31', '2025-02-01', 'FY', 4, 400, -40, 0, 0, -80],
        # Q1 filer: 3-month OCF = 100 -> should annualize to 400
        [2, '2024-03-31', '2024-04-15', 'Q1', 1, 100, -10, 0, 0, -20],
    ], columns=cols)

    prepared = _prepare_cf(cf, '2024-01-01', '2025-12-31')

    ocf_fy = prepared.loc[prepared.cik == 1,
                          'NetCashProvidedByUsedInOperatingActivities'].iloc[0]
    ocf_q1 = prepared.loc[prepared.cik == 2,
                          'NetCashProvidedByUsedInOperatingActivities'].iloc[0]
    assert abs(ocf_fy - 400.0) < 1e-9        # FY unchanged (factor 4/4 = 1)
    assert abs(ocf_q1 - 400.0) < 1e-9        # Q1 annualized 100 * 4/1
    # dividends and repayments annualized too
    div_q1 = prepared.loc[prepared.cik == 2, 'PaymentsOfDividends'].iloc[0]
    assert abs(div_q1 - (-40.0)) < 1e-9      # -10 * 4

    print('PASS: test_prepare_cf_annualizes_interim_flows')


# ---- test _compute_raw_metrics ----

def test_compute_raw_metrics():
    """Verify ratio calculations with known inputs."""
    bs = _make_bs([
        # cik, Cash, Assets, LiabilitiesCurrent, Equity
        [100, 500, 2000, 1000, 800],
        [200, 300, 1500, 600, 600],
    ])
    cf = _make_cf([
        # cik, OperatingCF, Dividends, Buybacks, DebtProceeds, DebtRepayments
        [100, 400, -100, -50, 200, -300],
        [200, 150, -30, 0, 0, -100],
    ])

    result = _compute_raw_metrics(bs, cf)

    # Company 100
    r100 = result[result.cik == 100].iloc[0]
    assert abs(r100['liquidity'] - 0.5) < 1e-9           # 500/1000
    assert abs(r100['equity_ratio'] - 0.4) < 1e-9        # 800/2000
    assert abs(r100['ocf_to_assets'] - 0.2) < 1e-9       # 400/2000
    assert abs(r100['total_returns'] - 150.0) < 1e-9     # |−100| + |−50|
    assert abs(r100['payout_ratio'] - 0.375) < 1e-9      # 150/400
    assert abs(r100['net_debt_chg'] - (-100.0)) < 1e-9   # 200 + (−300)
    assert abs(r100['deleveraging'] - 0.05) < 1e-9       # −(−100)/2000

    # Company 200
    r200 = result[result.cik == 200].iloc[0]
    assert abs(r200['liquidity'] - 0.5) < 1e-9           # 300/600
    assert abs(r200['equity_ratio'] - 0.4) < 1e-9        # 600/1500
    assert abs(r200['ocf_to_assets'] - 0.1) < 1e-9       # 150/1500
    assert abs(r200['total_returns'] - 30.0) < 1e-9      # |−30| + 0
    assert abs(r200['payout_ratio'] - 0.2) < 1e-9        # 30/150
    assert abs(r200['net_debt_chg'] - (-100.0)) < 1e-9   # 0 + (−100)
    delev_200 = 100.0 / 1500.0  # −(−100)/1500
    assert abs(r200['deleveraging'] - delev_200) < 1e-9

    print('PASS: test_compute_raw_metrics')


if __name__ == '__main__':
    test_normalize_scores()
    test_normalize_edge_cases()
    test_missing_metric_is_penalized_not_midpack()
    test_payout_negative_ocf_dividend_payer_scores_worst()
    test_payout_negative_ocf_no_returns_not_penalized()
    test_prepare_cf_annualizes_interim_flows()
    test_compute_raw_metrics()
    print('\nAll tests passed!')
