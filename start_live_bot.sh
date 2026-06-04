#!/bin/bash
# 🌙 Moon Dev Live Trading Bot Launcher
# Auto-confirms startup via environment variable

cd "$(dirname "$0")"
export MOONDEV_LIVE_CONFIRMED=true
./.venv/bin/python3 run_live_bot.py
