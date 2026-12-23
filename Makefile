# Makefile for gen_flist_abs.py
#
# Usage:
#   make                       # run with defaults
#   make run TOP=top.f
#   make run TOP="a.f b.f" OUT_DIR=build ZIP=build/src.zip
#   make run ZIP_ROOT=/home/user/proj
#   make clean

PYTHON   ?= python3
SCRIPT   ?= gen_flist_abs.py

# Input filelist(s), space-separated
TOP      ?= top.f
BASE     ?= $(CURDIR)

# Output
OUT_DIR  ?= out
OUT      ?= $(OUT_DIR)/filelist_abs.f
ZIP      ?= $(OUT_DIR)/src.zip
ZIP_ROOT ?=

# Build the optional --zip-root argument only when ZIP_ROOT is set
ZIP_ROOT_ARG := $(if $(ZIP_ROOT),--zip-root $(ZIP_ROOT),)

.PHONY: all run check clean help

all: run

run: check
	@mkdir -p $(OUT_DIR)
	$(PYTHON) $(SCRIPT) $(TOP) \
		-b $(BASE) \
		-o $(OUT) \
		-z $(ZIP) \
		$(ZIP_ROOT_ARG)

check:
	@test -f $(SCRIPT) || { echo "ERROR: $(SCRIPT) not found"; exit 1; }
	@for f in $(TOP); do \
		test -f $$f || { echo "ERROR: filelist '$$f' not found"; exit 1; }; \
	done

clean:
	rm -rf $(OUT_DIR)

help:
	@echo "Targets:"
	@echo "  run    Generate absolute filelist and zip (default)"
	@echo "  clean  Remove $(OUT_DIR)"
	@echo ""
	@echo "Variables:"
	@echo "  TOP       Input filelist(s)        [$(TOP)]"
	@echo "  BASE      Base directory           [$(BASE)]"
	@echo "  OUT       Output filelist          [$(OUT)]"
	@echo "  ZIP       Output zip               [$(ZIP)]"
	@echo "  ZIP_ROOT  Zip entry root (optional)[$(ZIP_ROOT)]"
	@echo "  PYTHON    Python interpreter       [$(PYTHON)]"
