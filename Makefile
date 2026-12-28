.PHONY: update solver-check solver-update
update:
	python -m scripts.update_master_data

solver-check:
	python -m scripts.update_master_data --solver-check

solver-update:
	python -m scripts.update_master_data --solver-update

backup:
	python scripts/pretranslate_process.py --backup

gen-todo:
	python scripts/pretranslate_process.py --gen_todo

merge:
	python scripts/incremental_merge.py

.PHONY: description-rules
description-rules:
	python scripts/description_rules.py
