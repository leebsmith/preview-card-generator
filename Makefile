SHELL := /bin/bash
PORT ?= 8000
HOST ?= 127.0.0.1
PYTHON ?= .venv/bin/python
RUFF ?= .venv/bin/ruff
PYTEST ?= .venv/bin/pytest
ROOT := $(CURDIR)
APP_ENTRY := $(ROOT)/src/ograph/adapters/api/app.py
APP_MODULE := ograph.adapters.api.app:app
ENV_FILE ?= .env

.PHONY: help dev run lint test check clean-port

help:
	@echo "Targets:"
	@echo "  dev / run   Start ograph card generator (aliases sharing the same recipe)"
	@echo "  lint        Run ruff check and format check"
	@echo "  test        Run the offline pytest suite"
	@echo "  check       Run lint and test"
	@echo "  clean-port  Reclaim $(HOST):$(PORT) if held by this repo's uvicorn app"
	@echo ""
	@echo "The dev target loads $(ENV_FILE) when present; shell-exported variables win."
	@echo "Required: SESSION_SECRET, GOOGLE_CLIENT_ID, ALLOWLIST_JSON, and APP_ORIGIN."
	@echo "For local http://localhost development set SESSION_COOKIE_SECURE=false."

# dev and run intentionally share one recipe for ergonomics/backwards compatibility.
dev run: clean-port
	@test -x "$(PYTHON)" || { echo "Missing executable PYTHON: $(PYTHON)" >&2; exit 1; }
	@test -f "$(APP_ENTRY)" || { echo "Missing app entry: $(APP_ENTRY)" >&2; exit 1; }
	@set -euo pipefail; \
	if [ -r "$(ENV_FILE)" ]; then \
	  while IFS= read -r line || [ -n "$$line" ]; do \
	    line=$$(printf '%s' "$$line" | tr -d '\r'); \
	    case "$$line" in ''|'#'*) continue ;; esac; \
	    case "$$line" in *=*) ;; *) continue ;; esac; \
	    key=$${line%%=*}; \
	    value=$${line#*=}; \
	    key=$$(printf '%s' "$$key" | tr -d '[:space:]'); \
	    case "$$value" in \
	      \"*\") value=$${value#\"}; value=$${value%\"} ;; \
	      \'*\') value=$${value#\'}; value=$${value%\'} ;; \
	    esac; \
	    if [ -z "$${!key:-}" ]; then export "$$key=$$value"; fi; \
	  done < "$(ENV_FILE)"; \
	fi; \
	missing=""; \
	for name in SESSION_SECRET GOOGLE_CLIENT_ID ALLOWLIST_JSON APP_ORIGIN; do \
	  if [ -z "$${!name:-}" ]; then missing="$$missing $$name"; fi; \
	done; \
	if [ -n "$$missing" ]; then \
	  echo "Missing required environment variables:$$missing" >&2; \
	  echo "Align $(ENV_FILE) with .env.example (or export them), then rerun make dev/run." >&2; \
	  exit 1; \
	fi; \
	echo "Starting ograph card generator on http://$(HOST):$(PORT)"; \
	server_pgid=""; \
	cleanup() { \
	  local rc=$$?; \
	  trap - INT TERM EXIT; \
	  if [ -n "$$server_pgid" ] && kill -0 -- "-$$server_pgid" 2>/dev/null; then \
	    kill -TERM -- "-$$server_pgid" 2>/dev/null || true; \
	    for _ in 1 2 3 4 5 6 7 8 9 10; do \
	      kill -0 -- "-$$server_pgid" 2>/dev/null || break; \
	      sleep 0.1; \
	    done; \
	    kill -0 -- "-$$server_pgid" 2>/dev/null && kill -KILL -- "-$$server_pgid" 2>/dev/null || true; \
	  fi; \
	  wait 2>/dev/null || true; \
	  echo ""; \
	  echo "stopped (port $(PORT) released)"; \
	  exit $$rc; \
	}; \
	trap cleanup INT TERM EXIT; \
	setsid env PYTHONPATH="$(ROOT)/src$${PYTHONPATH:+:$${PYTHONPATH}}" \
	  "$(PYTHON)" -m uvicorn "$(APP_MODULE)" --host "$(HOST)" --port "$(PORT)" & \
	server_pid=$$!; \
	server_pgid=$$server_pid; \
	wait "$$server_pid"

lint:
	$(RUFF) check .
	$(RUFF) format --check .

test:
	$(PYTEST)

check: lint test

clean-port:
	@set -euo pipefail; \
	pids=""; \
	if command -v lsof >/dev/null 2>&1; then \
	  pids=$$(lsof -ti "TCP@$(HOST):$(PORT)" -sTCP:LISTEN 2>/dev/null || lsof -ti "TCP:$(PORT)" -sTCP:LISTEN 2>/dev/null || true); \
	elif command -v ss >/dev/null 2>&1; then \
	  pids=$$(ss -ltnp "( sport = :$(PORT) )" 2>/dev/null | awk -v host="$(HOST)" ' \
	    $$0 ~ ("(^|[[:space:]])(\\*|0\\.0\\.0\\.0|\\[::\\]|" host ")(:|\\.)" port "([[:space:]]|$)") { \
	      while (match($$0, /pid=[0-9]+/)) { \
	        print substr($$0, RSTART + 4, RLENGTH - 4); \
	        $$0 = substr($$0, RSTART + RLENGTH); \
	      } \
	    }' port="$(PORT)" | sort -u); \
	fi; \
	for pid in $$pids; do \
	  [ -n "$$pid" ] || continue; \
	  cmd=$$(ps -o args= -p "$$pid" 2>/dev/null || true); \
	  case "$$cmd" in \
	    *"$(APP_MODULE)"*|*"ograph/adapters/api/app.py"*) \
	      echo "Reclaiming $(HOST):$(PORT) from stale PID $$pid"; \
	      pgid=$$(ps -o pgid= -p "$$pid" 2>/dev/null | tr -d ' ' || true); \
	      if [ -n "$$pgid" ] && [ "$$pgid" -gt 1 ] 2>/dev/null; then \
	        kill -TERM -- "-$$pgid" 2>/dev/null || kill -TERM "$$pid" 2>/dev/null || true; \
	      else \
	        kill -TERM "$$pid" 2>/dev/null || true; \
	      fi; \
	      for _ in 1 2 3 4 5 6 7 8 9 10 15 20; do \
	        kill -0 "$$pid" 2>/dev/null || break; \
	        sleep 0.1; \
	      done; \
	      if kill -0 "$$pid" 2>/dev/null; then \
	        echo "Escalating stale PID $$pid to SIGKILL"; \
	        [ -n "$$pgid" ] && kill -KILL -- "-$$pgid" 2>/dev/null || kill -KILL "$$pid" 2>/dev/null || true; \
	      fi ;; \
	    *) \
	      echo "Leaving unrelated listener PID $$pid ($(HOST):$(PORT)) alone" ;; \
	  esac; \
	done
