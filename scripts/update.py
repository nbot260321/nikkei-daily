"""日経平均の日足を取得し、当日の値動きの理由を Claude で調べて data/ に保存する。

大引け後に GitHub Actions から1日1回実行される想定。
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import anthropic

JST = timezone(timedelta(hours=9))
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PRICES_PATH = DATA_DIR / "prices.json"
REASONS_PATH = DATA_DIR / "reasons.json"

MODEL = "claude-opus-5-5"
START_DATE = "2026-11-27"  # これより前の日は理由を生成しない
BACKFILL_DAYS = 5  # 定期実行が飛んだ日を何営業日さかのぼって埋めるか


def load_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def fetch_prices_yfinance():
    import yfinance as yf

    df = yf.Ticker("^N225").history(period="2y", interval="1d", auto_adjust=False)
    rows = []
    for ts, r in df.iterrows():
        # 未確定の足は終値などが NaN になる（NaN は JSON として壊れるので除外）
        if r[["Open", "High", "Low", "Close"]].isna().any():
            continue
        rows.append({
            "date": ts.strftime("%Y-%m-%d"),
            "open": round(float(r["Open"]), 2),
            "high": round(float(r["High"]), 2),
            "low": round(float(r["Low"]), 2),
            "close": round(float(r["Close"]), 2),
        })
    return rows


def fetch_prices():
    rows = fetch_prices_yfinance()
    if not rows:
        raise RuntimeError("株価データを取得できませんでした")
    print(f"prices: {len(rows)} rows")
    return rows


PROMPT = """あなたは日本株の市場解説者です。Web検索を使って、{date}（日本時間）の東京株式市場で日経平均株価が{direction}した理由を調べてください。

当日のデータ:
- 終値: {close:,.2f}円
- 前日比: {change:+,.2f}円（{change_pct:+.2f}%）

調査の指針:
- {date}当日（大引け後）の市況記事を優先してください（日経、ロイター、Bloomberg、株探、みんかぶ等）。
- 別の日の記事を当日の理由として扱わないでください。
- 主な要因（海外市場・為替・金利・決算・指数寄与度の大きい銘柄・政策・地政学など）を重要度順に挙げてください。
- 確認できなかった点は推測で埋めず、その旨を書いてください。

最後に、以下の形式のJSONだけを ```json コードブロックで出力してください（日本語で）:
```json
{{
  "headline": "30字以内の見出し",
  "summary": "2〜4文の要約",
  "factors": [{{"title": "要因の短い名前", "detail": "1〜2文の説明"}}],
  "sources": [{{"title": "記事タイトル", "url": "https://..."}}]
}}
```"""


def ask_claude(date, close, change, change_pct):
    client = anthropic.Anthropic()
    direction = "上昇" if change > 0 else "下落" if change < 0 else "横ばい"
    messages = [{
        "role": "user",
        "content": PROMPT.format(date=date, direction=direction, close=close,
                                 change=change, change_pct=change_pct),
    }]
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 8}]

    response = None
    for _ in range(5):  # pause_turn の再開回数の上限
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            tools=tools,
            messages=messages,
        )
        if response.stop_reason != "pause_turn":
            break
        messages = messages[:1] + [{"role": "assistant", "content": response.content}]

    if response.stop_reason == "refusal":
        raise RuntimeError(f"refused: {response.stop_details}")

    text = "".join(b.text for b in response.content if b.type == "text")
    searched = []
    for b in response.content:
        if b.type == "web_search_tool_result" and isinstance(b.content, list):
            searched += [{"title": r.title, "url": r.url} for r in b.content]

    m = re.search(r"```json\s*(\{.*?\})\s*```", text, re.S)
    if not m:
        raise RuntimeError(f"JSONが見つかりません: {text[:500]}")
    result = json.loads(m.group(1))
    if not result.get("sources"):
        result["sources"] = searched[:5]
    print(f"usage: {response.usage.input_tokens} in / {response.usage.output_tokens} out")
    return result


def main():
    DATA_DIR.mkdir(exist_ok=True)
    prices = fetch_prices()
    save_json(PRICES_PATH, prices)

    reasons = load_json(REASONS_PATH, {})
    if os.environ.get("TARGET_DATE"):
        targets = [os.environ["TARGET_DATE"]]
    else:
        # Actions の定期実行は大きく遅れることがあるので「今日」ではなく、
        # 直近の未生成の営業日をまとめて処理する
        now = datetime.now(JST)
        today = now.strftime("%Y-%m-%d")
        before_close = now.strftime("%H:%M") < "15:45"
        targets = [
            p["date"] for p in prices[-BACKFILL_DAYS:]
            if p["date"] >= START_DATE and p["date"] not in reasons
            and not (p["date"] == today and before_close)
        ]
    if not targets:
        print("新しく生成する日はありません。")
        return

    by_date = {p["date"]: i for i, p in enumerate(prices)}
    for target in targets:
        idx = by_date.get(target)
        if not idx:
            print(f"{target} の日足がありません（休場日 or データ未反映）。スキップします。")
            continue
        if target in reasons and not os.environ.get("FORCE"):
            print(f"{target} は生成済みです。")
            continue

        day, prev = prices[idx], prices[idx - 1]
        change = round(day["close"] - prev["close"], 2)
        change_pct = round(change / prev["close"] * 100, 2)
        result = ask_claude(target, day["close"], change, change_pct)

        reasons[target] = {
            "close": day["close"],
            "change": change,
            "change_pct": change_pct,
            **result,
            "generated_at": datetime.now(JST).isoformat(timespec="seconds"),
            "model": MODEL,
        }
        # 途中で失敗しても、それまでの結果は残す
        save_json(REASONS_PATH, dict(sorted(reasons.items())))
        print(f"{target}: {result.get('headline')}")

if __name__ == "__main__":
    main()
