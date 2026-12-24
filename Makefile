SHELL := /bin/bash
PYTHON := python3
.DEFAULT_GOAL := build
ifeq ($(FULL),1)
UI_FLAGS := --full
UI_VARIANT := full/
endif
.PHONY: runtime-kit developer-kits sdk-test sdk-build kit-ui-test
.PHONY: kit-archive kit-delivery-test check-preview-image kit-export-test kit-lines-test
.PHONY: kit-termination-test kit-queue-test kit-quota-test
.PHONY: kit-capacity-test kit-compete-test
kit-capacity-test: sdk-build
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_capacity.py --output .build/logs/capacity.json

kit-compete-test:
	test -n "$(REFERENCE_ENGINE)"
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_compete.py --reference "$(REFERENCE_ENGINE)" --output .build/logs/paired.json

kit-quota-test:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_quota.py --output .build/logs/quota.json

kit-termination-test:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_termination.py --output .build/logs/termination.json

kit-queue-test:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_queue.py --output .build/logs/queue.json

kit-lines-test: sdk-build
	mkdir -p .build/logs
	$(PYTHON) -B tools/kit_lines.py --cli SDK/.build/release/micactl --output .build/logs/kit-lines.json

kit-export-test: sdk-build
	mkdir -p .build/logs
	$(PYTHON) -B tools/kit_export.py --cli SDK/.build/release/micactl --output .build/logs/kit-export.json

check-preview-image:
	./tools/check_image.sh preview

kit-archive: kit-verify
	$(PYTHON) -B -u tools/kit_archive.py --output dist/archives dist/MicaRunKit dist/MicaRunKit-Text dist/MicaRunKit-Speech

kit-delivery-test:
	mkdir -p .build/logs .build/swift-cache
	swiftc -target arm64-apple-macosx14.0 -parse-as-library -O -module-cache-path .build/swift-cache tools/MakeClip.swift -o .build/make-clip
	@set -e; out=$$(mktemp -d "$$PWD/.build/kit-sample.XXXXXXXX"); \
	 .build/make-clip "$$out"; \
	 $(PYTHON) -B -u tools/kit_delivery.py --clip "$$out/演示 01.mov" $(DELIVERY_PACKS) --output .build/logs/delivery.json

developer-kits: sdk-build
	$(PYTHON) -B tools/stage.py --kit --with-cli --profile text
	$(PYTHON) -B tools/stage.py --kit --with-cli --profile speech
	$(PYTHON) -B tools/stage.py --kit --with-cli --profile full

runtime-kit:
	$(PYTHON) -B tools/stage.py --kit

sdk-build:
	swift build --package-path SDK -c release

sdk-test:
	mkdir -p .build/swift-cache
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -module-cache-path .build/swift-cache -D CLT_CHECKS -parse-as-library SDK/Sources/MicaRunKit/*.swift SDK/Tests/MicaRunKitTests/ProtocolTests.swift -o .build/kit-checks
	.build/kit-checks

.PHONY: kit-engine-swift-test kit-engines-test
kit-engine-swift-test:
	test -f "$(GGUF_FILE)"
	mkdir -p .build/swift-cache
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -module-cache-path .build/swift-cache -parse-as-library SDK/Sources/MicaRunKit/*.swift tools/KitEngineCheck.swift -o .build/kit-engines
	.build/kit-engines "$(CURDIR)/dist/MicaRunKit/engine" "$(GGUF_FILE)"

# Use existing trusted fixtures, not the caller's default data directory.
kit-engines-test: kit-engine-swift-test
	test -d "$(MODEL_PACK)"
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_engines.py --mlx "$(MODEL_PACK)" --gguf "$(GGUF_FILE)" --output .build/logs/engines.json
	$(PYTHON) -B -u tools/kit_engine_policy.py --mlx "$(MODEL_PACK)" --gguf "$(GGUF_FILE)" $(if $(GGUF_SHARD),--split "$(GGUF_SHARD)") --output .build/logs/engine-policy.json

.PHONY: kit-shared-test kit-race-test
kit-race-test:
	mkdir -p .build/swift-cache
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -module-cache-path .build/swift-cache -parse-as-library SDK/Sources/MicaRunKit/*.swift tools/KitSharedRace.swift -o .build/kit-shared-race
	.build/kit-shared-race "$$PWD/dist/MicaRunKit-Text/engine"

.PHONY: kit-batch-test vision-retry-test
kit-batch-test: sdk-build
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_batch.py --output .build/logs/kit-batch.json

vision-retry-test:
	$(PYTHON) -B -u tools/vision_fallback.py

.PHONY: kit-boundary-test
kit-boundary-test:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_context_check.py --output .build/logs/context.json
	$(PYTHON) -B -u tools/kit_boundaries.py --output .build/logs/boundaries.json

.PHONY: kit-prefix-test kit-endpoint-test kit-precision-test kit-load-test kit-soak-test
SOAK_SECONDS ?= 1200
kit-soak-test:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_soak.py --seconds "$(SOAK_SECONDS)" --output .build/logs/soak.json

kit-load-test:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_load.py --output .build/logs/mixed.json

kit-precision-test: sdk-build
	test -n "$(MODEL_PARENT)"
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_precision.py --models "$(MODEL_PARENT)" --output .build/logs/precision.json

kit-endpoint-test: sdk-build
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_endpoint.py --output .build/logs/endpoint.json

kit-prefix-test:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_prefix.py --output .build/logs/prefix.json
	$(PYTHON) -B -u tools/kit_prefix.py --adaptive --output .build/logs/adaptive.json

kit-shared-test:
	mkdir -p .build/swift-cache .build/logs
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -module-cache-path .build/swift-cache -parse-as-library SDK/Sources/MicaRunKit/*.swift tools/KitLeaseCheck.swift -o .build/kit-lease-check
	$(PYTHON) -B -u tools/kit_shared.py --output .build/logs/leases.json
	$(PYTHON) -B -u tools/kit_rejoin.py --output .build/logs/rejoin.json

.PHONY: kit-audio-test
kit-audio-test:
	test -n "$(WHISPER_PACK)"
	mkdir -p .build/swift-cache
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -module-cache-path .build/swift-cache -parse-as-library SDK/Sources/MicaRunKit/*.swift tools/KitAudioCheck.swift -o .build/kit-audio-check
	.build/kit-audio-check "$$PWD/dist/MicaRunKit/engine" "$(WHISPER_PACK)"

.PHONY: kit-interactive-test kit-replay-test kit-verify kit-library-test
kit-interactive-test:
	test -n "$(MODEL_PACK)"
	mkdir -p .build/swift-cache .build/logs
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -module-cache-path .build/swift-cache -parse-as-library SDK/Sources/MicaRunKit/*.swift tools/KitInteractive.swift -o .build/kit-interactive
	.build/kit-interactive "$$PWD/dist/MicaRunKit/engine" "$(MODEL_PACK)" ".build/logs/interactive-$$(basename "$(MODEL_PACK)").json"

kit-replay-test:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_replay.py --output .build/logs/replay.json

kit-verify:
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/verify_kit.py dist/MicaRunKit-Text dist/MicaRunKit-Speech dist/MicaRunKit --compile-example --output .build/logs/kits.json

kit-library-test:
	test -n "$(MODEL_PARENT)"
	mkdir -p .build/logs
	$(PYTHON) -B -u tools/kit_library_check.py --existing-models "$(MODEL_PARENT)" --output .build/logs/library.json

.PHONY: kit-jobs-test
kit-jobs-test:
	mkdir -p .build/swift-cache
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -module-cache-path .build/swift-cache -parse-as-library SDK/Sources/MicaRunKit/*.swift tools/KitJobsCheck.swift -o .build/kit-jobs-check
	.build/kit-jobs-check "$$PWD/dist/MicaRunKit/engine" $(if $(CLIP),"$(CLIP)")

.NOTPARALLEL:

kit-ui-test:
	$(PYTHON) -B tools/stage.py --qa --preview
	@set -e; out=$$(mktemp -d "$$PWD/.build/kit-ui.XXXXXXXX"); \
	 echo "Screenshots: $$out"; \
	 MICARUN_UI_CHECK="$$out" MICARUN_TEST_KIT=1 ".build/desktop-check/preview/MicaRun Preview.app/Contents/MacOS/MicaRun"; \
	 grep -qx PASS "$$out/result.txt"

.PHONY: build deps whisper models runtime app check test smoke api-test recovery ui-test dmg check-image
.PHONY: routing-test speech-test speech-stream-test speech-latency vox-decoder-test fish-decoder-test playback-test
.PHONY: elastic-test video-model generation-test offline-five ui-video ui-nine precision-test precision-kernel
.PHONY: update-catalog-test update-test update-ui-test release-check release-sign

update-catalog-test:
	mkdir -p .build/swift-cache
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -parse-as-library -module-cache-path .build/swift-cache app/UpdateCatalog.swift tools/UpdateCatalogCheck.swift -o .build/update-catalog-check
	.build/update-catalog-check

update-test: update-catalog-test
	$(PYTHON) -B -u tools/update_test.py

.PHONY: input-ui-test layout-ui-test
layout-ui-test:
	MICARUN_TEST_LAYOUT=1 $(MAKE) ui-test FULL=1

input-ui-test:
	MICARUN_TEST_INPUT=1 $(MAKE) ui-test FULL=1

update-ui-test:
	MICARUN_TEST_UPDATES=1 $(MAKE) ui-test FULL=1 UI_START=--updates

release-check:
	$(PYTHON) -B tools/release.py doctor

release-sign: test update-test
	$(PYTHON) -B -u tools/release.py sign

precision-kernel:
	.build/portable/bin/python3.13 -I -B -u tools/check_precision_kernel.py

precision-test:
	$(PYTHON) -B -u tools/precision_smoke.py
VIDEO_PACK = $(CURDIR)/.build/video-pack/fastmetal-1-3b-qad

video-model:
	$(PYTHON) -B runtime/micarun/catalog.py resources/catalog.json .build/video-pack fastmetal-1-3b-qad

routing-test:
	$(PYTHON) -B -u tools/routing_smoke.py $(foreach pack,$(PACKS),--pack "$(pack)")

SPEECH_FLAGS = $(if $(filter 1,$(LIGHTWEIGHT)),--lightweight) $(if $(OUTPUT),--output "$(OUTPUT)")

vox-decoder-test fish-decoder-test:
	dist/full/MicaRun.app/Contents/Resources/engine/python/bin/python3.13 -I -B -u tools/$(patsubst %-decoder-test,%,$@)_decoder_check.py --pack "$(PACK)" $(if $(OUTPUT),--output "$(OUTPUT)")

speech-test:
	$(PYTHON) -B -u tools/speech_smoke.py --pack "$(PACK)" $(SPEECH_FLAGS) $(if $(filter 1,$(STREAM)),--stream)

speech-stream-test:
	$(PYTHON) -B -u tools/speech_stream_smoke.py --pack "$(PACK)" $(SPEECH_FLAGS)

speech-latency:
	$(PYTHON) -B -u tools/speech_latency.py --pack "$(PACK)" $(if $(BASELINE),--baseline "$(BASELINE)") $(SPEECH_FLAGS)

playback-test:
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -parse-as-library -D UI_CHECKS -module-cache-path .build/swift-cache app/Bridge.swift app/LiveSpeech.swift tools/LiveSpeechCheck.swift -o .build/live-speech-check
	.build/live-speech-check

generation-test:
	$(PYTHON) -B -u tools/generation_smoke.py

offline-five:
	$(PYTHON) -B -u tools/offline_test.py --pack "$(VIDEO_PACK)"

ui-nine:
	MICARUN_TEST_NINE="$(CURDIR)/.build/precision-sources/qwen35-9b-8bit" $(MAKE) ui-test FULL=1 UI_START=--models

ui-video:
	MICARUN_TEST_MOTION="$(VIDEO_PACK)" $(MAKE) ui-test FULL=1

elastic-test:
	$(PYTHON) -B tools/elastic_smoke.py

.PHONY: extras full full-app full-dmg check-full-image video-test offline-test launch-test

build: deps test app

full: deps test full-app

.PHONY: offline offline-app ready-app budget-test reclaim-test warm-p14
reclaim-test:
	$(PYTHON) -B -u tools/reclaim_all.py

warm-p14:
	$(PYTHON) -B -u tools/warm_p14.py

ready-app:
	$(PYTHON) -B tools/stage.py --offline --with-video
	$(PYTHON) -B tools/verify.py dist/offline/MicaRun.app

budget-test:
	$(PYTHON) -B -u tools/budget_smoke.py

offline: deps extras test offline-app
offline-app:
	$(PYTHON) -B tools/stage.py --offline
	$(PYTHON) -B tools/verify.py dist/offline/MicaRun.app

extras:
	$(PYTHON) -B tools/stage.py --fetch-extras

.PHONY: preview preview-app preview-ui-test preview-smoke preview-image recovery-ui-test preview-input-test catalog-ui-test preview-snapshot
preview-snapshot:
	$(PYTHON) -B tools/stage.py --preview --snapshot
	./tools/dmg.sh preview-snapshot

preview-image: preview-app
	./tools/dmg.sh preview

preview-smoke:
	$(PYTHON) -B tools/starter_smoke.py

preview-input-test:
	$(PYTHON) -B tools/stage.py --qa --preview
	@set -e; out=$$(mktemp -d "$$PWD/.build/input.XXXXXXXX"); \
	 echo "Screenshots: $$out"; \
	 MICARUN_UI_CHECK="$$out" MICARUN_TEST_INPUT=1 ".build/desktop-check/preview/MicaRun Preview.app/Contents/MacOS/MicaRun"; \
	 grep -qx PASS "$$out/result.txt"

recovery-ui-test:
	$(PYTHON) -B tools/stage.py --qa --preview
	@set -e; out=$$(mktemp -d "$$PWD/.build/restart.XXXXXXXX"); \
	 echo "Screenshots: $$out"; \
	 for phase in save restore; do \
	   MICARUN_UI_CHECK="$$out" MICARUN_TEST_RECOVERY=1 MICARUN_RECOVERY_PHASE="$$phase" ".build/desktop-check/preview/MicaRun Preview.app/Contents/MacOS/MicaRun"; \
	   grep -qx PASS "$$out/$$phase.txt"; \
	 done

catalog-ui-test:
	$(PYTHON) -B tools/stage.py --qa --preview
	@set -e; out=$$(mktemp -d "$$PWD/.build/catalog-ui.XXXXXXXX"); \
	 echo "Screenshots: $$out"; \
	 MICARUN_UI_CHECK="$$out" MICARUN_TEST_CATALOG=1 ".build/desktop-check/preview/MicaRun Preview.app/Contents/MacOS/MicaRun"; \
	 grep -qx PASS "$$out/result.txt"

preview-ui-test:
	$(PYTHON) -B tools/stage.py --qa --preview
	@set -e; out=$$(mktemp -d "$$PWD/.build/locale.XXXXXXXX"); \
	 echo "Screenshots: $$out"; \
	 MICARUN_UI_CHECK="$$out" MICARUN_TEST_LOCALE=1 ".build/desktop-check/preview/MicaRun Preview.app/Contents/MacOS/MicaRun"; \
	 grep -qx PASS "$$out/result.txt"; \
	 MICARUN_UI_CHECK="$$out" MICARUN_TEST_RECOVERY=1 MICARUN_RECOVERY_PHASE=library ".build/desktop-check/preview/MicaRun Preview.app/Contents/MacOS/MicaRun"; \
	 grep -qx PASS "$$out/library.txt"

preview: deps test preview-app

preview-app:
	$(PYTHON) -B tools/stage.py --preview
	$(PYTHON) -B tools/verify.py "dist/preview/MicaRun Preview.app"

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

offline-test:
	$(PYTHON) -B tools/offline_test.py

launch-test:
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -module-cache-path .build/swift-cache tools/LaunchProbe.swift -o .build/launch-probe
	.build/launch-probe dist/$(UI_VARIANT)MicaRun.app

recovery:
	$(PYTHON) -B tools/recovery.py

ui-test:
	$(PYTHON) -B tools/stage.py --qa $(UI_FLAGS)
	swiftc -swift-version 5 -target arm64-apple-macosx14.0 -parse-as-library -O -module-cache-path .build/swift-cache tools/MakeClip.swift -o .build/make-clip
	@set -e; out=$$(mktemp -d "$$PWD/.build/ui.XXXXXXXX"); \
	 .build/make-clip "$$out"; \
	 MICARUN_UI_CHECK="$$out" MICARUN_TEST_CLIP="$$out/演示 01.mov" .build/desktop-check/$(UI_VARIANT)MicaRun.app/Contents/MacOS/MicaRun $(UI_START); \
	 grep -qx PASS "$$out/result.txt"; echo "Screenshots: $$out"

check: test
	$(PYTHON) -B tools/verify.py

dmg:
	./tools/dmg.sh

check-image:
	./tools/check_image.sh
