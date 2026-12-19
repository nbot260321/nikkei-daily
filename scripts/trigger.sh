#!/bin/bash
# GitHub の定期実行は大きく遅れるので、Mac から trigger ブランチへ push して daily-update を即時起動する。
# launchd（~/Library/LaunchAgents/com.nbot.nikkei-daily-trigger.plist）から平日16:30に呼ばれる。
set -euo pipefail
cd "$(dirname "$0")/.."
git fetch -q origin main
# main と同じ内容・親なしのコミットを作って強制 push（trigger ブランチに履歴を溜めない）
sha=$(git commit-tree "origin/main^{tree}" -m "trigger $(date '+%F %T')")
git push -q -f origin "$sha:refs/heads/trigger"
echo "$(date '+%F %T') triggered $sha"
