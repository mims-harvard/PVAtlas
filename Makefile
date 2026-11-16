.PHONY: check smoke serve

check:
	bash scripts/check_release.sh

smoke:
	python3 tests/smoke_imports.py

serve:
	python3 -m pvatlas.server --index_dir "$(PVATLAS_INDEX_DIR)" --port 8010
