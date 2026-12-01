#!/usr/bin/env bash
# Publishes this project to GitHub, turns on the website, and starts the first data refresh.
# Safe to run again: later runs just upload any changes.
set -euo pipefail
cd "$(dirname "$0")"
REPO="nba-model"

echo "1/5  Checking for the GitHub tool..."
if command -v gh >/dev/null 2>&1; then
  GH=gh
else
  GH="$HOME/.nba-tools/gh_2.63.2_macOS_arm64/bin/gh"
  if [ ! -x "$GH" ]; then
    mkdir -p "$HOME/.nba-tools"
    curl -fsSL -o "$HOME/.nba-tools/gh.zip" \
      "https://github.com/cli/cli/releases/download/v2.63.2/gh_2.63.2_macOS_arm64.zip"
    unzip -q -o "$HOME/.nba-tools/gh.zip" -d "$HOME/.nba-tools"
  fi
fi

echo "2/5  Signing in to GitHub (a browser tab will open; click Authorize)..."
if ! "$GH" auth status >/dev/null 2>&1; then
  "$GH" auth login --hostname github.com --git-protocol https --web --scopes repo,workflow
fi
"$GH" auth setup-git
USER_LOGIN="$("$GH" api user --jq .login)"

echo "3/5  Saving the project..."
[ -d .git ] || git init -q -b main
git config user.name "$USER_LOGIN"
git config user.email "${USER_LOGIN}@users.noreply.github.com"
git rm -r -q --cached scripts/__pycache__ tests/__pycache__ >/dev/null 2>&1 || true
git add -A
git diff --cached --quiet || git commit -q -m "Update NBA model site"

echo "4/5  Uploading to GitHub..."
if "$GH" repo view "$USER_LOGIN/$REPO" >/dev/null 2>&1; then
  git remote get-url origin >/dev/null 2>&1 || git remote add origin "https://github.com/$USER_LOGIN/$REPO.git"
  git fetch -q origin main
  git pull -q --rebase --autostash origin main
  git push -u origin main
else
  "$GH" repo create "$REPO" --public --source . --remote origin --push \
    --description "Daily NBA game models with sportsbook and prediction market lines"
fi

echo "5/5  Turning on the website and starting the first refresh..."
"$GH" api -X POST "repos/$USER_LOGIN/$REPO/pages" -f "source[branch]=main" -f "source[path]=/docs" >/dev/null 2>&1 \
  || echo "(website was already enabled)"
sleep 5
"$GH" workflow run update.yml -R "$USER_LOGIN/$REPO" || echo "(could not start the refresh yet; use the Actions tab)"

echo
echo "Done."
echo "  Website:  https://$USER_LOGIN.github.io/$REPO/  (can take a minute or two to appear)"
echo "  Refreshes: https://github.com/$USER_LOGIN/$REPO/actions"
