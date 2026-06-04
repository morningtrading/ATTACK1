#!/bin/bash
# ATTACK1 — VPS installer
# Creates the Python venv, installs pinned dependencies, and checks that the
# .env credentials are in place. Does NOT start the bot.
#
# Usage:  ./install.sh
# Idempotent: safe to re-run (reuses the existing venv, upgrades deps).

set -euo pipefail
cd "$(dirname "$0")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
VENV_DIR=".venv"

echo "🌙 ATTACK1 live-bot installer"
echo "----------------------------------------"

# 1. Python check
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "❌ $PYTHON_BIN not found. Install Python 3.10+ first."
    exit 1
fi
echo "✅ Python: $("$PYTHON_BIN" --version)"

# 2. venv (start_live_bot.sh expects ./.venv/bin/python3)
if [ ! -x "$VENV_DIR/bin/python3" ]; then
    echo "📦 Creating virtualenv at $VENV_DIR ..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
else
    echo "✅ Reusing existing virtualenv at $VENV_DIR"
fi

# 3. Dependencies
echo "⬇️  Installing dependencies from requirements.txt ..."
"$VENV_DIR/bin/pip" install --upgrade pip >/dev/null
"$VENV_DIR/bin/pip" install -r requirements.txt

# 4. Import sanity check
echo "🔎 Verifying imports ..."
"$VENV_DIR/bin/python3" - <<'PY'
import importlib.util, sys
mods = ["pandas", "requests", "aiohttp", "eth_account", "dotenv", "hyperliquid"]
missing = [m for m in mods if importlib.util.find_spec(m) is None]
if missing:
    print("❌ Missing modules:", ", ".join(missing)); sys.exit(1)
print("✅ All live-bot imports resolve")
PY

# 5. Credentials check (.env is git-ignored; must be created on the VPS)
echo "----------------------------------------"
if [ ! -f .env ]; then
    echo "⚠️  No .env found. Create it before starting the bot:"
    echo "      cp .env.example .env && nano .env"
    echo "    Required: HYPER_LIQUID_ETH_PRIVATE_KEY, HYPER_LIQUID_PUBLIC_ADDRESS"
else
    missing_keys=""
    for k in HYPER_LIQUID_ETH_PRIVATE_KEY HYPER_LIQUID_PUBLIC_ADDRESS; do
        if ! grep -qE "^${k}=.+" .env || grep -qE "^${k}=(your_|0xYour)" .env; then
            missing_keys="$missing_keys $k"
        fi
    done
    if [ -n "$missing_keys" ]; then
        echo "⚠️  .env exists but these keys look unset:$missing_keys"
    else
        echo "✅ .env present with required keys set"
    fi
fi

# 6. Make launch scripts executable
chmod +x start_live_bot.sh stop_live_bot.sh 2>/dev/null || true

echo "----------------------------------------"
echo "✅ Install complete."
echo "   Start the bot:  ./start_live_bot.sh"
echo "   Stop the bot:   ./stop_live_bot.sh"
echo "   (Run under tmux/screen/systemd to survive SSH disconnects.)"
