SHELL := /bin/bash
PY := python
OUT := out
CIK ?= 320193
SIC ?=
START ?= 2024-01-01
END ?= 2025-12-31

.PHONY: all update index single company present standard prudence test test-live clean

all: update index

update:
	@mkdir -p $(OUT)
	$(PY) src/00_update_data.py

index:
	$(PY) src/10_index_basics.py

single:
	CIK=$(CIK) $(PY) src/20_collect_single_report.py

company:
	CIK=$(CIK) $(PY) src/30_collect_company_10k.py

present:
	CIK=$(CIK) $(PY) src/40_present_statements.py

standard:
	CIK=$(CIK) $(PY) src/50_standardize_statements.py

prudence:
	SIC=$(SIC) CIK=$(CIK) START=$(START) END=$(END) $(PY) src/60_prudence_score.py

test:
	pytest

test-live:
	pytest -m live

clean:
	rm -rf $(OUT)
