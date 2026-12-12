#!/bin/sh
# Store the Claude sign-in token as this repository's CLAUDE_CODE_OAUTH_TOKEN secret, from the clipboard.
#
#   1. claude setup-token            (approve in the browser; it prints a token starting sk-ant-oat)
#   2. copy the whole token          (it may wrap onto a second line; select all of it)
#   3. sh scripts/store-claude-token.sh [owner/repo]
#
# Why not paste into `gh secret set`? The terminal wraps the token over two lines, and a pasted
# line break ends the prompt early, storing an empty or truncated secret. This reads the clipboard,
# removes line breaks and spaces, checks it looks like a token, stores it, and never displays it.
set -eu
REPO="${1:-drabid09/health-check}"

if command -v pbpaste >/dev/null 2>&1; then raw="$(pbpaste)"
elif command -v wl-paste >/dev/null 2>&1; then raw="$(wl-paste)"
elif command -v xclip >/dev/null 2>&1; then raw="$(xclip -selection clipboard -o)"
else echo "No clipboard tool found (pbpaste, wl-paste or xclip)." >&2; exit 2
fi

token="$(printf '%s' "$raw" | tr -d '[:space:]')"
case "$token" in
  sk-ant-oat*) ;;
  *) echo "The clipboard does not hold a Claude token (it should start with sk-ant-oat)." >&2
     echo "Copy the token from the terminal where you ran 'claude setup-token', then run this again." >&2
     exit 1 ;;
esac
length=${#token}
if [ "$length" -lt 60 ]; then
  echo "That is only $length characters, which is too short. Copy the whole token, including any part on the next line." >&2
  exit 1
fi

printf '%s' "$token" | gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo "$REPO"
if command -v pbcopy >/dev/null 2>&1; then printf '' | pbcopy; fi     # do not leave the token on the clipboard
echo "Stored a $length-character token as CLAUDE_CODE_OAUTH_TOKEN on $REPO. The clipboard has been cleared."
