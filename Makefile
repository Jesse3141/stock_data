SHELL := /bin/bash
PY := python
OUT := out
CIK ?= 320193
SIC ?=
START ?= 2024-01-01
END ?= 2025-12-31

.PHONY: all update index single company present standard prudence test test-live clean globalfs-ingest-us globalfs-ingest-kr globalfs-ingest-jp globalfs-map globalfs-coverage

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

# --- global financials pipeline (src/globalfs) ---
# NOTE: invoked as `-m src.globalfs` (not `-m globalfs`): the package lives at
# src/globalfs and the codebase uses absolute `src.globalfs` imports, so the
# top-level module name is `src.globalfs`.
GFS_YEARS ?= 2021-2025
UNIVERSE ?=

globalfs-ingest-us:
	$(PY) -m src.globalfs ingest us --years $(GFS_YEARS)

globalfs-ingest-kr:
	$(PY) -m src.globalfs ingest kr --years $(GFS_YEARS) $(if $(UNIVERSE),--universe $(UNIVERSE),)

globalfs-ingest-jp:
	$(PY) -m src.globalfs ingest jp --years $(GFS_YEARS)

globalfs-map:
	$(PY) -m src.globalfs map

globalfs-coverage:
	$(PY) -m src.globalfs coverage

clean:
	rm -rf $(OUT)
