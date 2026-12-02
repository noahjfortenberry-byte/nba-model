#!/usr/bin/env bash
# Publishes the latest data files to the orphan "data" branch (used by the workflow).
set -e
rm -rf /tmp/pub && mkdir /tmp/pub
cp docs/data.json /tmp/pub/data.json
for f in predictions.json cache.json alerts.json history.json; do
  [ -f "data/$f" ] && cp "data/$f" /tmp/pub/
done
cd /tmp/pub
git init -q -b data
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A
git commit -q -m "Data $(date -u +%Y-%m-%dT%H:%M:%SZ)"
git push -q --force "https://x-access-token:${GH_TOKEN}@github.com/${REPO}.git" data
