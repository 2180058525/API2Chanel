#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$SCRIPT_DIR/compile_connector.sh" "${1:-agent/feishu_calendar/ConnectorFeishuCalendar.cpp}"
