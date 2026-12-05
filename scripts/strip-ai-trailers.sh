#!/usr/bin/env bash
# commit-msg hook: remove AI attribution lines from the commit message.
set -euo pipefail
msg_file="$1"
tmp="$(mktemp)"
grep -viE '^(co-authored-by:.*(claude|anthropic)|claude-session:|.*generated with \[?claude)' "$msg_file" > "$tmp" || true
# drop trailing blank lines left behind
sed -e ':a' -e '/^\n*$/{$d;N;ba' -e '}' "$tmp" > "$msg_file"
rm -f "$tmp"
