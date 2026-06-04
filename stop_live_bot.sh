#!/bin/bash
# 🌙 Moon Dev Live Trading Bot Stopper
# Gracefully stops the running live bot

echo "🛑 Stopping live trading bot..."
pkill -f "python3 run_live_bot.py"

if [ $? -eq 0 ]; then
    echo "✅ Bot stopped successfully"
    sleep 1
    if pgrep -f "python3 run_live_bot.py" > /dev/null; then
        echo "⚠️  Bot still running, force killing..."
        pkill -9 -f "python3 run_live_bot.py"
        echo "✅ Force killed"
    fi
else
    echo "⚠️  No running bot process found"
fi
