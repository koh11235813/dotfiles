#!/bin/sh

# UserPromptSubmit hook: モデルごとに prompts/by-model/ の断片を注入する。
# default.md → <family>.md → <version>.md の順に、存在するものを全部つなげて出す。
#   claude-opus-5-5[1m] → default.md + opus.md + opus-5-5.md
# opus-5.md は opus-5-5 に継承させない。版ごとに調整の向きが変わる項目があるため
# （委譲は Fable 5.1 には勧め、Fable 5.2 には勧めない）、共通にしたいものだけ <family>.md に置く。
# mythos-<n> は fable-<n> の断片を読む。同じ番号の Fable と同じモデルなので、断片を別に持たない。
# モデル名は model-state.sh が書いた ~/.claude/state/model.d/<session_id> から読む。

PROMPT_DIR="$HOME/.claude/prompts/by-model"
SESSION_ID=$(python3 -c '
import json, sys
try:
    print(json.load(sys.stdin).get("session_id") or "")
except Exception:
    print("")
' 2>/dev/null)

case "$SESSION_ID" in
    ''|*/*|.|..) MODEL= ;;
    *) MODEL=$(cat "$HOME/.claude/state/model.d/$SESSION_ID" 2>/dev/null) ;;
esac

MODEL=${MODEL%%\[*}
VERSION=${MODEL#claude-}
case "$VERSION" in
    mythos|mythos-*) VERSION=fable${VERSION#mythos} ;;
esac
FAMILY=${VERSION%%-*}

[ -r "$PROMPT_DIR/default.md" ] && cat "$PROMPT_DIR/default.md"
case "$MODEL" in
    */*|*..*) ;;
    claude-?*)
        [ -r "$PROMPT_DIR/$FAMILY.md" ] && cat "$PROMPT_DIR/$FAMILY.md"
        [ "$VERSION" != "$FAMILY" ] && [ -r "$PROMPT_DIR/$VERSION.md" ] && cat "$PROMPT_DIR/$VERSION.md"
        ;;
esac
exit 0
