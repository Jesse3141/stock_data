"""
CLI script for computing financing prudence scores.

Usage (env-var driven, Makefile compatible):
    SIC=3711 python src/60_prudence_score.py           # All US auto makers
    CIK=320193,789019 python src/60_prudence_score.py  # Specific companies
    SIC=3711 START=2023-01-01 python src/60_prudence_score.py  # Custom date range
"""

import os
import sys
from pathlib import Path

# Ensure project root is on sys.path for src imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.prudence_score import compute_prudence_scores, score_by_sic


def main():
    sic_env = os.environ.get('SIC', '').strip()
    cik_env = os.environ.get('CIK', '').strip()
    start = os.environ.get('START', '2024-01-01').strip()
    end = os.environ.get('END', '2025-12-31').strip()

    if not sic_env and not cik_env:
        print('Error: set SIC or CIK environment variable.')
        print('  SIC=3711 python src/60_prudence_score.py')
        print('  CIK=320193,789019 python src/60_prudence_score.py')
        sys.exit(1)

    if sic_env:
        sic_codes = [int(s) for s in sic_env.split(',') if s.strip()]
        print(f'Scoring SIC sectors: {sic_codes}  ({start} to {end})')
        scores = score_by_sic(sic_codes, start_date=start, end_date=end)
    else:
        ciks = [int(c) for c in cik_env.split(',') if c.strip()]
        print(f'Scoring CIKs: {ciks}  ({start} to {end})')
        scores = compute_prudence_scores(ciks, start_date=start, end_date=end)

    if scores.empty:
        print('No scores computed (no data found for given companies/dates).')
        sys.exit(0)

    # Display formatted scorecard
    display_cols = []
    if 'ticker' in scores.columns:
        display_cols.append('ticker')
    if 'title' in scores.columns:
        display_cols.append('title')
    display_cols.extend(['cik', 's_liquidity', 's_equity', 's_ocf',
                         's_payout', 's_delev', 'composite'])
    display_cols = [c for c in display_cols if c in scores.columns]

    out = scores[display_cols].copy()
    rename = {
        's_liquidity': 'Liquidity',
        's_equity': 'Equity',
        's_ocf': 'OCF',
        's_payout': 'Payout',
        's_delev': 'Delev.',
        'composite': 'COMPOSITE',
        'ticker': 'Ticker',
        'title': 'Company',
        'cik': 'CIK',
    }
    out = out.rename(columns=rename)

    print('\n' + '=' * 80)
    print('FINANCING PRUDENCE SCORECARD')
    print('=' * 80)
    print(out.to_string(index=False, float_format='{:.1f}'.format))
    print('=' * 80)
    print(f'Companies scored: {len(scores)}')


if __name__ == '__main__':
    main()
