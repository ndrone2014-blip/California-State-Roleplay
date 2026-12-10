#!/usr/bin/env bash
# Linux / macOS: ./start.sh
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
  [ -f .env ] || cp .env.example .env
  [ -f config.toml ] || cp config.example.toml config.toml
  echo "Fill in .env, then run ./start.sh again." && exit 0
fi
. .venv/bin/activate
while true; do python main.py; echo "Restarting in 5s..."; sleep 5; done
