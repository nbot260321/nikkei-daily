#!/bin/bash
# GitHub の定期実行は大きく遅れるので、Mac から trigger 用ブランチへ push してワークフローを即時起動する。
# launchd から呼ばれる:
#   平日16:30 trigger      → daily-update（~/Library/LaunchAgents/com.nbot.nikkei-daily-trigger.plist）
#   平日 7:00 trigger-news → daily-news  （~/Library/LaunchAgents/com.nbot.nikkei-news-trigger.plist）
set -euo pipefail
branch="${1:-trigger}"
cd "$(dirname "$0")/.."
git fetch -q origin main
# main と同じ内容・親なしのコミットを作って強制 push（trigger ブランチに履歴を溜めない）
sha=$(git commit-tree "origin/main^{tree}" -m "$branch $(date '+%F %T')")
git push -q -f origin "$sha:refs/heads/$branch"
echo "$(date '+%F %T') $branch $sha"
