#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STUB="$ROOT/cpp_compile_stub"

if [[ -n "${LLMCC_ADAPTIX_ROOT:-}" ]]; then
  ADAPTIX_ROOT="$LLMCC_ADAPTIX_ROOT"
else
  ADAPTIX_ROOT="$(cd "$ROOT/../../.." && pwd)/AdaptixC2"
fi
BEACON_DIR="$ADAPTIX_ROOT/AdaptixServer/extenders/beacon_agent/src_beacon/beacon"

usage() {
  cat <<'USAGE'
Usage:
  cpp_compile_stub/compile_connector.sh [path/to/ConnectorXxx.cpp]
  cpp_compile_stub/compile_connector.sh --framework [path/to/ConnectorXxx.cpp]

Examples:
  cpp_compile_stub/compile_connector.sh agent/feishu_calendar/ConnectorFeishuCalendar.cpp
  cpp_compile_stub/compile_connector.sh --framework AdaptixServer/extenders/beacon_agent/src_beacon/beacon/ConnectorHTTP.cpp

If no source path is provided, this script compiles:
  agent/feishu_calendar/ConnectorFeishuCalendar.cpp

The path may be absolute or relative to the current directory or skill assets.

Default mode is the bundled stub syntax check against cpp_compile_stub/windows.h
and cpp_compile_stub/Connector.h. Use --framework only when you explicitly want
to mirror the Adaptix beacon Makefile with real MinGW compilers and real beacon
headers.
USAGE
}

MODE="stub"

while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --framework)
      MODE="framework"
      shift
      ;;
    --)
      shift
      break
      ;;
    -*)
      echo "[-] Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
    *)
      break
      ;;
  esac
done

SRC_ARG="${1:-agent/feishu_calendar/ConnectorFeishuCalendar.cpp}"
if [[ "$SRC_ARG" = /* ]]; then
  SRC="$SRC_ARG"
else
  if [[ -f "$SRC_ARG" ]]; then
    SRC="$(cd "$(dirname "$SRC_ARG")" && pwd)/$(basename "$SRC_ARG")"
  elif [[ -f "$ROOT/$SRC_ARG" ]]; then
    SRC="$ROOT/$SRC_ARG"
  else
    SRC="$ROOT/$SRC_ARG"
  fi
fi

if [[ ! -f "$SRC" ]]; then
  echo "[-] Source file not found: $SRC_ARG" >&2
  exit 1
fi

SRC_DIR="$(cd "$(dirname "$SRC")" && pwd)"
SRC_NAME="$(basename "$SRC")"

if [[ "$MODE" == "stub" ]]; then
  CXX="${CXX:-g++}"

  "$CXX" -std=c++17 -fpermissive -w -fsyntax-only \
    -I"$STUB" \
    -I"$SRC_DIR" \
    "$SRC"

  if [[ "$SRC_NAME" == Connector*.cpp ]]; then
    CONNECTOR="${SRC_NAME#Connector}"
    CONNECTOR="${CONNECTOR%.cpp}"
    HEADER="$SRC_DIR/Connector$CONNECTOR.h"
    if [[ ! -f "$HEADER" ]]; then
      echo "[-] Connector header not found for factory check: $HEADER" >&2
      exit 1
    fi

    CHECK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/cpp-connector-stub-factory.XXXXXX")"
    trap 'rm -rf "$CHECK_DIR"' EXIT
    FACTORY_SRC="$CHECK_DIR/factory_check.cpp"
    {
      echo '#include "Connector.h"'
      echo '#include "Connector'$CONNECTOR'.h"'
      echo 'static Connector* CompileCheckCreateSelectedConnector()'
      echo '{'
      echo '    return new Connector'$CONNECTOR'();'
      echo '}'
    } > "$FACTORY_SRC"

    "$CXX" -std=c++17 -fpermissive -w -fsyntax-only \
      -I"$STUB" \
      -I"$SRC_DIR" \
      "$FACTORY_SRC"
  fi

  echo "[+] $SRC_NAME stub syntax and factory constructor compile passed"
  exit 0
fi

if [[ ! -d "$BEACON_DIR" ]]; then
  echo "[-] Adaptix beacon source directory not found: $BEACON_DIR" >&2
  echo "    Set LLMCC_ADAPTIX_ROOT to the current AdaptixC2 checkout." >&2
  exit 1
fi

if [[ "$SRC_NAME" != Connector*.cpp ]]; then
  echo "[-] Framework mode expects ConnectorXxx.cpp." >&2
  echo "    Adaptix src_beacon/Makefile only discovers beacon/Connector*.cpp files." >&2
    echo "    Use default mode for a generic syntax-only check." >&2
  exit 1
fi

CONNECTOR="${SRC_NAME#Connector}"
CONNECTOR="${CONNECTOR%.cpp}"
if [[ -z "$CONNECTOR" ]]; then
  echo "[-] Could not derive connector name from $SRC_NAME" >&2
  exit 1
fi
MACRO="BEACON_$(printf '%s' "$CONNECTOR" | tr '[:lower:]' '[:upper:]')"

COMMON_FLAGS=(
  -I "$BEACON_DIR"
  -I "$SRC_DIR"
  -fpermissive
  -w
  -masm=intel
  -fPIC
  -fno-stack-protector
  -fno-strict-overflow
  -fno-delete-null-pointer-checks
  -fno-strict-aliasing
  -fno-builtin
  -fno-exceptions
  -fno-unwind-tables
  -fno-asynchronous-unwind-tables
  -D "$MACRO"
)

OUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/cpp-connector-compile.XXXXXX")"
trap 'rm -rf "$OUT_DIR"' EXIT

compile_one() {
  local arch="$1"
  local compiler="$2"
  local obj="$OUT_DIR/${SRC_NAME%.cpp}.$arch.o"
  local dep="$OUT_DIR/${SRC_NAME%.cpp}.$arch.d"

  if ! command -v "$compiler" >/dev/null 2>&1; then
    echo "[-] Required compiler not found: $compiler" >&2
    exit 1
  fi

  "$compiler" -c "${COMMON_FLAGS[@]}" -MMD -MP -MF "$dep" -c "$SRC" -o "$obj"

  local factory_src="$OUT_DIR/factory_check_$arch.cpp"
  local factory_obj="$OUT_DIR/factory_check_$arch.o"
  {
    echo '#include "Connector.h"'
    echo '#include "Connector'$CONNECTOR'.h"'
    echo 'static Connector* CompileCheckCreateSelectedConnector()'
    echo '{'
    echo '    return new Connector'$CONNECTOR'();'
    echo '}'
  } > "$factory_src"

  "$compiler" -c "${COMMON_FLAGS[@]}" -c "$factory_src" -o "$factory_obj"
  echo "[+] $SRC_NAME framework compile passed ($arch, $compiler, $MACRO)"
}

compile_one x64 "${CXX_X64:-x86_64-w64-mingw32-g++}"
