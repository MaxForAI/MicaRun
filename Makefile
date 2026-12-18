SHELL := /bin/bash
PYTHON := python3
.NOTPARALLEL:
.PHONY: build deps whisper models runtime app check test smoke api-test recovery ui-test dmg check-image
.PHONY: extras full full-app full-dmg check-full-image video-test

build: deps test app

full: deps extras test full-app

extras:
	$(PYTHON) -B tools/stage.py --fetch-extras

full-app:
	$(PYTHON) -B tools/stage.py --full
	$(PYTHON) -B tools/verify.py dist/full/MicaRun.app

full-dmg:
	./tools/dmg.sh full

check-full-image:
	./tools/check_image.sh full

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

video-test:
	$(PYTHON) -B tools/video_smoke.py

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
