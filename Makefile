SHELL := /bin/bash
PYTHON := python3
.NOTPARALLEL:
.PHONY: build deps whisper models runtime app check test smoke api-test recovery ui-test dmg check-image

build: deps test app

deps: whisper models runtime

whisper:
	./tools/whisper.sh

models:
	$(PYTHON) -B runtime/micarun/catalog.py resources/catalog.json .build/models

runtime:
	$(PYTHON) -B tools/python_runtime.py

app:
	$(PYTHON) -B tools/stage.py
	$(PYTHON) -B tools/verify.py

test:
	$(PYTHON) -B -m unittest discover -s tests -v

smoke:
	$(PYTHON) -B tools/smoke.py

api-test:
	$(PYTHON) -B tools/api_smoke.py

recovery:
	$(PYTHON) -B tools/recovery.py

ui-test:
	$(PYTHON) -B tools/stage.py --qa
	@set -e; out=$$(mktemp -d "$$PWD/.build/ui.XXXXXXXX"); \
	 MICARUN_UI_CHECK="$$out" .build/desktop-check/MicaRun.app/Contents/MacOS/MicaRun; \
	 grep -qx PASS "$$out/result.txt"; echo "Screenshots: $$out"

check: test
	$(PYTHON) -B tools/verify.py

dmg:
	./tools/dmg.sh

check-image:
	./tools/check_image.sh
