# Developer entry points for Winnie.
#
# `make api` sources apps/api/.env when it exists for non-secret local settings
# (the Android default URL). Vendor API keys are stored per supplier in the AI
# registry (data/ai.yaml) and mirrored into packages/winnie-llm/.env; no other
# module sees them.

SHELL := /usr/bin/env bash

ROOT := $(CURDIR)
API_DIR := $(ROOT)/apps/api
ANDROID_DIR := $(ROOT)/apps/android
INDEX_DIR := $(ROOT)/packages/winnie-index
ADMIN_DIR := $(ROOT)/apps/admin
NEWS_DIR := $(ROOT)/packages/winnie-news
SCHEDULE_DIR := $(ROOT)/packages/winnie-schedule
SENSES_DIR := $(ROOT)/packages/winnie-senses
ENV_FILE ?= $(API_DIR)/.env
INDEX_PYTHON ?= $(API_DIR)/.venv/bin/python
INDEX_CONFIG ?= $(HOME)/.config/winnie-index/config.yaml

API_HOST ?= 127.0.0.1
API_PORT ?= 8000
API_RELOAD ?= 1
# uvicorn's default reload target is the directory it was started in, and the API
# runs from apps/api. The capability packages are installed editable from
# packages/*/src, which sits outside that directory: an edit there used to leave
# the running server on the old code while `make status` still said `healthy`,
# because a listening port is not evidence that the code behind it is current.
# Watch every package source tree as well, so the reloader follows the code.
API_RELOAD_DIRS := $(API_DIR) $(wildcard $(ROOT)/packages/*/src)
API_RELOAD_FLAG := $(if $(filter 1 true yes on,$(API_RELOAD)),--reload $(foreach dir,$(API_RELOAD_DIRS),--reload-dir '$(dir)'),)
# Managed local services, in start order. Stop runs in reverse order.
SERVICES ?= api index admin
ADMIN_HOST ?= 127.0.0.1
ADMIN_PORT ?= 5173
INDEX_HOST ?= 127.0.0.1
INDEX_PORT ?= 8790
# The admin dev server proxies its API prefixes to this address. The API binds
# 127.0.0.1 (API_HOST above, and the same address Caddy proxies to), so the
# proxy must use the IPv4 loopback: [::1] answers ECONNREFUSED (LESSONS-api.md,
# host family mismatch).
ADMIN_API_TARGET ?= http://127.0.0.1:$(API_PORT)
# $HOME/.cache is read-only here, so keep the uv cache in the checkout.
UV_CACHE_DIR ?= $(ROOT)/.cache/uv

# Keep every toolchain root inside the checkout. The default Gradle location
# under $HOME is not writable in this environment; see docs/LESSONS-android.md.
BUILD_HOME ?= $(ROOT)/.home
GRADLE_USER_HOME ?= $(ROOT)/.gradle-home
# The sherpa-onnx AAR is a 47 MB release asset, not a Maven Central artifact, so
# it lives in the Android project and is gitignored. `make android-kws` fetches
# it; the byte count is checked because a truncated download still looks like an
# archive.
KWS_AAR ?= $(ROOT)/apps/android/app/libs/sherpa-onnx.aar
KWS_AAR_BYTES ?= 49441341
KWS_AAR_URL ?= https://github.com/k2-fsa/sherpa-onnx/releases/download/v2.0.1/sherpa-onnx-2.0.1.aar
ANDROID_HOME ?= $(ROOT)/.android-sdk
ANDROID_USER_HOME ?= $(ROOT)/.android-user
JAVA_HOME ?= $(shell readlink -f "$$(command -v java)" 2>/dev/null | sed 's:/bin/java$$::')

.DEFAULT_GOAL := help
.PHONY: help audio-check api android android-monitor android-kws admin admin-build start stop restart status watchdog watchdog-once news-fetch index-init index-dry index-build index-serve index-status index-search index-skill index-test index-eval cite-check schedule schedule-test schedule-skill calendar-test calendar-install calendar-check calendar-status calendar-relay calendar-backup calendar-backup-check senses senses-test senses-service senses-service-check stack-service stack-service-check stack-service-status

help: ## Show this help
	@printf 'Winnie developer commands\n\n'
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z0-9_-]+:.*## / {printf "  %-24s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@printf '\nVariables:\n'
	@printf '  API_HOST=%s API_PORT=%s API_RELOAD=%s\n' '$(API_HOST)' '$(API_PORT)' '$(API_RELOAD)'
	@printf '  SERVICES=%s\n' '$(SERVICES)'
	@printf '  ADMIN_HOST=%s ADMIN_PORT=%s\n' '$(ADMIN_HOST)' '$(ADMIN_PORT)'
	@printf '  INDEX_HOST=%s INDEX_PORT=%s\n' '$(INDEX_HOST)' '$(INDEX_PORT)'
	@printf '  JAVA_HOME=%s\n' '$(JAVA_HOME)'
	@printf '  ANDROID_HOME=%s\n' '$(ANDROID_HOME)'
	@printf '  ADMIN_API_TARGET=%s\n' '$(ADMIN_API_TARGET)'
	@printf '\nLocal environment: %s (gitignored)\n' '$(ENV_FILE)'
	@printf '  WINNIE_PUBLIC_URL  Android default server URL\n'
	@printf 'Without WINNIE_PUBLIC_URL the APK falls back to http://10.0.2.2:8000.\n'
	@printf '\nVendor API keys: %s (gitignored, read by winnie-llm only)\n' 'packages/winnie-llm/.env'
	@printf '  DEEPSEEK_API_KEY, OPENAI_API_KEY, DASHSCOPE_API_KEY,\n'
	@printf '  ANTHROPIC_API_KEY, VOLCENGINE_ASR_API_KEY\n'

audio-check: ## Record the local microphone and report whether it hears speech
	@python3 '$(ROOT)/scripts/check-audio-input.py' $(ARGS)

api: ## Run the API on [::]:8000, reachable over IPv6, with reload enabled
	@cd '$(API_DIR)' && \
	if [ -f '$(ENV_FILE)' ]; then \
		set -a; . '$(ENV_FILE)'; set +a; \
		printf 'Loaded local environment from %s\n' '$(ENV_FILE)'; \
	fi; \
	if command -v uv >/dev/null 2>&1; then \
		exec env UV_CACHE_DIR='$(UV_CACHE_DIR)' uv run uvicorn winnie_api.main:app --host '$(API_HOST)' --port '$(API_PORT)' --no-proxy-headers $(API_RELOAD_FLAG); \
	elif [ -x "$$HOME/.local/bin/uv" ]; then \
		exec env UV_CACHE_DIR='$(UV_CACHE_DIR)' "$$HOME/.local/bin/uv" run uvicorn winnie_api.main:app --host '$(API_HOST)' --port '$(API_PORT)' --no-proxy-headers $(API_RELOAD_FLAG); \
	elif [ -x .venv/bin/uvicorn ]; then \
		exec .venv/bin/uvicorn winnie_api.main:app --host '$(API_HOST)' --port '$(API_PORT)' --no-proxy-headers $(API_RELOAD_FLAG); \
	else \
		printf 'error: uv is not installed and apps/api/.venv is missing\n' >&2; \
		printf '       run: cd apps/api && uv sync\n' >&2; \
		exit 1; \
	fi

# All-service lifecycle. The individual targets above stay in the foreground
# for development; these start detached processes with logs under .cache/.
SERVICE_ENV = ROOT='$(ROOT)' API_HOST='$(API_HOST)' API_PORT='$(API_PORT)' API_RELOAD='$(API_RELOAD)' ENV_FILE='$(ENV_FILE)' ADMIN_HOST='$(ADMIN_HOST)' ADMIN_PORT='$(ADMIN_PORT)' ADMIN_API_TARGET='$(ADMIN_API_TARGET)' INDEX_HOST='$(INDEX_HOST)' INDEX_PORT='$(INDEX_PORT)' INDEX_CONFIG='$(INDEX_CONFIG)' INDEX_PYTHON='$(INDEX_PYTHON)'

start: ## Start all SERVICES in the background (API, index, admin)
	@$(SERVICE_ENV) SERVICES='$(SERVICES)' bash '$(ROOT)/scripts/services.sh' start

stop: ## Stop all SERVICES (reverse start order)
	@$(SERVICE_ENV) SERVICES='$(SERVICES)' bash '$(ROOT)/scripts/services.sh' stop

restart: ## Stop then start all SERVICES
	@$(SERVICE_ENV) SERVICES='$(SERVICES)' bash '$(ROOT)/scripts/services.sh' restart

status: ## Show each managed service, its port and health
	@$(SERVICE_ENV) SERVICES='$(SERVICES)' bash '$(ROOT)/scripts/services.sh' status

# A separate process on purpose: the API cannot restart itself, and the incident
# that matters most ("the API was down") cannot be posted to the API. Run this
# only when you want supervision — `make stop` while it runs will be undone.
WATCHDOG_SERVICES ?= api,index,admin
WATCHDOG_INTERVAL ?= 15
watchdog: ## Supervise SERVICES; restart a dead one and record it (Ctrl-C to stop)
	@python3 '$(ROOT)/scripts/watchdog.py' \
		--root '$(ROOT)' \
		--services '$(WATCHDOG_SERVICES)' \
		--interval '$(WATCHDOG_INTERVAL)' $(ARGS)

watchdog-once: ## One supervision pass, for checking the wiring
	@python3 '$(ROOT)/scripts/watchdog.py' \
		--root '$(ROOT)' \
		--services '$(WATCHDOG_SERVICES)' --once $(ARGS)

admin: ## Run the admin console in the foreground (ADMIN_HOST:ADMIN_PORT)
	@test -d '$(ADMIN_DIR)/node_modules' || { \
		printf 'error: admin dependencies are not installed\n' >&2; \
		printf '       run: cd apps/admin && npm install\n' >&2; \
		exit 1; \
	}
	@printf 'Admin console: http://%s:%s (API proxy %s)\n' '$(ADMIN_HOST)' '$(ADMIN_PORT)' '$(ADMIN_API_TARGET)'
	@cd '$(ADMIN_DIR)' && VITE_API_PROXY_TARGET='$(ADMIN_API_TARGET)' npm run dev -- --host '$(ADMIN_HOST)' --port '$(ADMIN_PORT)'

admin-build: ## Build the admin console into apps/admin/dist
	@test -d '$(ADMIN_DIR)/node_modules' || { \
		printf 'error: admin dependencies are not installed\n' >&2; \
		printf '       run: cd apps/admin && npm install\n' >&2; \
		exit 1; \
	}
	@cd '$(ADMIN_DIR)' && npm run build

android-kws: ## Fetch the sherpa-onnx AAR the wake word needs (47 MB, gitignored)
	@mkdir -p "$(dir $(KWS_AAR))"
	@if [ -f '$(KWS_AAR)' ] && [ "$$(stat -c%s '$(KWS_AAR)')" = '$(KWS_AAR_BYTES)' ]; then \
		printf 'sherpa-onnx AAR already present: %s\n' '$(KWS_AAR)'; \
	else \
		printf 'downloading %s\n' '$(KWS_AAR_URL)'; \
		curl -fL --retry 3 --retry-delay 2 -o '$(KWS_AAR)' '$(KWS_AAR_URL)' || exit 1; \
		if [ "$$(stat -c%s '$(KWS_AAR)')" != '$(KWS_AAR_BYTES)' ]; then \
			printf 'error: %s is %s bytes, expected %s\n' '$(KWS_AAR)' "$$(stat -c%s '$(KWS_AAR)')" '$(KWS_AAR_BYTES)' >&2; \
			printf '       the download is truncated; remove it and retry\n' >&2; \
			exit 1; \
		fi; \
	fi

android: ## Build the debug APK at apps/android/app/build/outputs/apk/debug/
	@test -d '$(JAVA_HOME)' || { printf 'error: JAVA_HOME not found: %s\n' '$(JAVA_HOME)' >&2; exit 1; }
	@test -f '$(KWS_AAR)' || { printf 'error: the wake-word library is missing\n       run: make android-kws\n' >&2; exit 1; }
	@test -d '$(ANDROID_HOME)' || { printf 'error: Android SDK not found: %s\n' '$(ANDROID_HOME)' >&2; printf '       set ANDROID_HOME or install the SDK\n' >&2; exit 1; }
	@mkdir -p '$(BUILD_HOME)' '$(GRADLE_USER_HOME)' '$(ANDROID_USER_HOME)'
	@if [ ! -f '$(ANDROID_DIR)/local.properties' ]; then \
		printf 'sdk.dir=%s\n' '$(ANDROID_HOME)' > '$(ANDROID_DIR)/local.properties'; \
	fi
	@apk='$(ANDROID_DIR)/app/build/outputs/apk/debug/app-debug.apk'; \
	before=$$(stat -c %Y "$$apk" 2>/dev/null); \
	before=$${before:-0}; \
	cd '$(ANDROID_DIR)' && \
	if [ -f '$(ENV_FILE)' ]; then set -a; . '$(ENV_FILE)'; set +a; fi; \
	printf 'Default server URL: %s\n' "$${WINNIE_PUBLIC_URL:-http://10.0.2.2:8000}"; \
	HOME='$(BUILD_HOME)' \
	GRADLE_USER_HOME='$(GRADLE_USER_HOME)' \
	ANDROID_HOME='$(ANDROID_HOME)' \
	ANDROID_SDK_ROOT='$(ANDROID_HOME)' \
	ANDROID_USER_HOME='$(ANDROID_USER_HOME)' \
	JAVA_HOME='$(JAVA_HOME)' \
	./gradlew :app:assembleDebug --console=plain; \
	status=$$?; \
	if [ $$status -eq 0 ]; then \
		bash '$(ROOT)/scripts/report-apk.sh' "$$apk" "$$before" || exit $$?; \
	fi; \
	exit $$status

# The monitor app shares the assistant client's Gradle project and version
# catalog but none of its code: only sign-in and the room camera are compiled,
# so it needs no wake-word AAR and no phone-data permissions.
android-monitor: ## Build the standalone camera-monitor debug APK
	@test -d '$(JAVA_HOME)' || { printf 'error: JAVA_HOME not found: %s\n' '$(JAVA_HOME)' >&2; exit 1; }
	@test -d '$(ANDROID_HOME)' || { printf 'error: Android SDK not found: %s\n' '$(ANDROID_HOME)' >&2; printf '       set ANDROID_HOME or install the SDK\n' >&2; exit 1; }
	@mkdir -p '$(BUILD_HOME)' '$(GRADLE_USER_HOME)' '$(ANDROID_USER_HOME)'
	@if [ ! -f '$(ANDROID_DIR)/local.properties' ]; then \
		printf 'sdk.dir=%s\n' '$(ANDROID_HOME)' > '$(ANDROID_DIR)/local.properties'; \
	fi
	@apk='$(ANDROID_DIR)/monitor/build/outputs/apk/debug/monitor-debug.apk'; \
	before=$$(stat -c %Y "$$apk" 2>/dev/null); \
	before=$${before:-0}; \
	cd '$(ANDROID_DIR)' && \
	if [ -f '$(ENV_FILE)' ]; then set -a; . '$(ENV_FILE)'; set +a; fi; \
	printf 'Default server URL: %s\n' "$${WINNIE_PUBLIC_URL:-http://10.0.2.2:8000}"; \
	HOME='$(BUILD_HOME)' \
	GRADLE_USER_HOME='$(GRADLE_USER_HOME)' \
	ANDROID_HOME='$(ANDROID_HOME)' \
	ANDROID_SDK_ROOT='$(ANDROID_HOME)' \
	ANDROID_USER_HOME='$(ANDROID_USER_HOME)' \
	JAVA_HOME='$(JAVA_HOME)' \
	./gradlew :monitor:assembleDebug --console=plain; \
	status=$$?; \
	if [ $$status -eq 0 ]; then \
		bash '$(ROOT)/scripts/report-apk.sh' "$$apk" "$$before" || exit $$?; \
	fi; \
	exit $$status

# News material collectors. Writes one material document per source; no model
# call and no API server are involved, so this is the quickest way to see
# whether a feed still works.
NEWS_MATERIAL_OUT ?= /tmp/winnie-news-material.json
news-fetch: ## Collect news material to /tmp/winnie-news-material.json
	@PYTHONPATH='$(NEWS_DIR)/src' '$(INDEX_PYTHON)' -m winnie_news.material.fetcher \
		-o '$(NEWS_MATERIAL_OUT)' --compact
	@printf 'News material: %s\n' '$(NEWS_MATERIAL_OUT)'

# Local document index. Runs with the API venv so nothing extra is installed;
# `skill install` writes ~/.agents/skills/local-knowledge/SKILL.md.
INDEX_RUN := PYTHONPATH='$(INDEX_DIR)/src' '$(INDEX_PYTHON)' -m winnie_index.cli --config '$(INDEX_CONFIG)'

index-init: ## Write an annotated ~/.config/winnie-index/config.yaml
	@$(INDEX_RUN) init

index-dry: ## Report what the index would ingest, writing nothing
	@$(INDEX_RUN) build --dry-run

index-build: ## Sweep the configured roots and index what changed
	@$(INDEX_RUN) build

index-serve: ## Run the index daemon (sweep loop, HTTP and MCP) in the foreground
	@$(INDEX_RUN) serve --host '$(INDEX_HOST)' --port '$(INDEX_PORT)'

index-status: ## Show index coverage and failures
	@$(INDEX_RUN) status

index-search: ## Search the index: make index-search Q="deployment notes"
	@$(INDEX_RUN) search '$(Q)'

index-skill: ## Install the Agent Skill into ~/.agents/skills/local-knowledge
	@$(INDEX_RUN) skill install

index-test: ## Run the index test suite
	@PYTHONPATH='$(INDEX_DIR)/src' '$(INDEX_PYTHON)' -m pytest '$(INDEX_DIR)/tests' -q

index-eval: ## Measure retrieval recall: make index-eval INDEX_EVAL_ARGS="--min 0.75"
	@'$(INDEX_PYTHON)' scripts/index-eval.py $(INDEX_EVAL_ARGS)

cite-check: ## Check path:line citations: make cite-check ARGS="answer.md --strict"
	@PYTHONPATH='$(INDEX_DIR)/src' '$(INDEX_PYTHON)' scripts/cite-check.py $(ARGS)

# The schedule tool is standard-library only, so it runs on the system python
# and never needs a virtualenv.
SCHEDULE ?= ~/Projects/Mine/WLB
schedule: ## Run the schedule tool: make schedule ARGS="list today"
	@PYTHONPATH='$(SCHEDULE_DIR)/src' python3 -m winnie_schedule --root '$(SCHEDULE)' $(ARGS)

schedule-test: ## Run the schedule test suite (includes a read-only corpus check)
	@PYTHONPATH='$(SCHEDULE_DIR)/src' '$(INDEX_PYTHON)' -m pytest '$(SCHEDULE_DIR)/tests' -q

schedule-skill: ## Install the schedule Agent Skill into ~/.agents/skills/winnie-schedule
	@PYTHONPATH='$(SCHEDULE_DIR)/src' python3 -m winnie_schedule skill install

calendar-test: ## Run the schedule and calendar-sync test suites
	@cd '$(ROOT)' && '$(API_DIR)/.venv/bin/python' -m pytest '$(ROOT)/packages/winnie-schedule/tests' -q
	@cd '$(ROOT)' && '$(API_DIR)/.venv/bin/python' -m pytest '$(ROOT)/packages/winnie-calendar-sync/tests' -q

calendar-install: ## Install/refresh Radicale, the relay tunnel and the sync timer
	@bash '$(ROOT)/scripts/calendar-service.sh' install

calendar-check: ## Diff installed calendar units and Radicale config against git
	@bash '$(ROOT)/scripts/calendar-service.sh' diff

calendar-status: ## Show calendar unit states and Radicale health
	@bash '$(ROOT)/scripts/calendar-service.sh' status

calendar-relay: ## Provision/check the markjour.com tunnel account on woodyhosted01
	@bash '$(ROOT)/scripts/calendar-relay.sh' ${ARGS:-check}

# The camera daemon needs pillow + ffmpeg + numpy; detection adds onnxruntime,
# which lives in the package venv when it exists.
SENSES_PYTHON ?= $(shell test -x $(SENSES_DIR)/.venv/bin/python && echo $(SENSES_DIR)/.venv/bin/python || echo python3)
senses: ## Run the room capture daemon in the foreground
	@PYTHONPATH='$(SENSES_DIR)/src' $(SENSES_PYTHON) -m winnie_senses.roomd $(ARGS)

senses-test: ## Run the room capture daemon test suite
	@cd '$(SENSES_DIR)' && PYTHONPATH='src' python3 -m unittest discover -s tests -t . -q

senses-service: ## Install/refresh the roomd systemd user unit (autostart on login)
	@bash '$(ROOT)/scripts/roomd-service.sh' install

senses-service-check: ## Report drift between the roomd unit in git and the installed one
	@bash '$(ROOT)/scripts/roomd-service.sh' diff

# API, index and admin as systemd user units. Do not run `make start`/`stop`
# while these units are active: scripts/services.sh refuses to manage a
# service systemd owns.
backup: ## Snapshot the application database now
	@bash '$(ROOT)/scripts/backup-db.sh'

backup-restore-check: ## Restore the newest snapshot into a scratch dir and compare row counts
	@bash '$(ROOT)/scripts/restore-check.sh'

calendar-backup: ## Snapshot the Radicale store and the schedule-sync state
	@bash '$(ROOT)/scripts/calendar-backup.sh'

calendar-backup-check: ## Restore the newest calendar snapshot in a scratch dir and round-trip an event
	@bash '$(ROOT)/scripts/calendar-restore-check.sh'

backup-service: ## Install/refresh the daily snapshot systemd user units
	@bash '$(ROOT)/scripts/backup-service.sh' install

backup-service-check: ## Report drift between the backup units in git and the installed ones
	@bash '$(ROOT)/scripts/backup-service.sh' diff

eqr-task-install: ## Install the eqr-task task-board client onto PATH
	@bash '$(ROOT)/scripts/eqr-task-install.sh' install

eqr-task-check: ## Report drift between the eqr-task client in git and the installed one
	@bash '$(ROOT)/scripts/eqr-task-install.sh' diff

stack-service: ## Install/refresh the API, index and admin systemd user units (autostart on login)
	@bash '$(ROOT)/scripts/stack-service.sh' install

stack-service-check: ## Report drift between the stack units in git and the installed ones
	@bash '$(ROOT)/scripts/stack-service.sh' diff

stack-service-status: ## Show the stack units' state, port and health
	@bash '$(ROOT)/scripts/stack-service.sh' status

# Public TLS front: Caddy on :443 serves the built console and proxies /api to
# the loopback API. /etc/caddy is root-owned, so installing needs sudo.
WEBROOT ?= /usr/share/caddy/winnie

web-dist: ## Copy the built console into Caddy's web root (no root needed)
	@WEBROOT='$(WEBROOT)' bash '$(ROOT)/scripts/install-caddy-winnie.sh' dist

web-dist-check: ## Report drift between the built console and the files Caddy serves
	@diff -rq '$(ROOT)/apps/admin/dist' '$(WEBROOT)' && echo 'console deployed: $(WEBROOT) matches the build'

web-service: ## Install/refresh the Caddy TLS site (console + API); run with sudo
	@bash '$(ROOT)/scripts/install-caddy-winnie.sh' install

web-service-check: ## Report drift between the installed Caddy block and git
	@bash '$(ROOT)/scripts/install-caddy-winnie.sh' --check
