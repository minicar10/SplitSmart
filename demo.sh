#!/bin/sh
set -eu
cd "$(dirname "$0")"
case $# in
    0) demo_dir=$(mktemp -d "${TMPDIR:-/tmp}/splitsmart.XXXXXXXX") ;;
    1) demo_dir=$1
       if [ ! -f "$demo_dir/splitsmart.sqlite3" ]; then
           echo "No saved rehearsal in $demo_dir" >&2
           exit 1
       fi ;;
    *) echo "Usage: sh demo.sh [saved-rehearsal-directory]" >&2; exit 2 ;;
esac

export SPLITSMART_LOCAL_DEMO=1
export SPLITSMART_DB="$demo_dir/splitsmart.sqlite3"
printf 'Rehearsal directory: %s\n' "$demo_dir"
exec uv run --frozen streamlit run app.py --server.address 127.0.0.1
