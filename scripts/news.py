"""世界の経済ニュースを1本選び、日本株への波及を Claude で解説して data/news.json に保存する。

平日の朝に GitHub Actions から1日1回実行される想定。
"""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import anthropic

JST = timezone(timedelta(hours=9))
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
NEWS_PATH = DATA_DIR / "news.json"

MODEL = "claude-opus-5-5"

PROMPT = """あなたは日本株に詳しいマーケットアナリストで、投資の勉強をしている個人向けに「ニュースから銘柄を連想する力」を鍛える教材を作っています。

Web検索を使って、{since}〜{now}（日本時間）に報じられた世界の経済ニュースの中から、日本株への影響を考える題材として最も学びがある1本を選び、解説してください。

選び方:
- 国内・海外を問いません（米国の金融政策、各国の経済指標、企業決算、政策・規制、地政学、資源価格、技術動向など）。
- 日本株への波及経路が複数あり、連想の練習になるものを優先してください。
- 最近取り上げた次の題材とは重ならないものにしてください: {recent}

解説の指針:
- 波及は「1次（直接影響を受ける企業・業界）→ 2次（取引先・競合・代替品）→ 3次（為替・金利・景気などマクロ経由）」の順に整理してください。
- 銘柄は日本株（東証上場）を中心に、証券コードが確実なものだけ挙げてください。不確かなら銘柄名は書かず業界名にとどめてください。
- 売買の推奨や目標株価は書かないでください。あくまで「どういう連想が成り立つか」の解説です。
- 市場がすでに織り込んでいる可能性や、逆の結果になるシナリオにも触れてください。
- 確認できなかった事実は推測で埋めないでください。

最後に、以下の形式のJSONだけを ```json コードブロックで出力してください（日本語で）:
```json
{{
  "headline": "ニュースの見出し（40字以内）",
  "summary": "ニュースの要約（3〜5文。いつ・どこで・何が起きたか）",
  "question": "読者への問いかけ（例: このニュースで追い風を受けそうな日本の業界は？）",
  "why_important": "なぜ日本株にとって重要か（2〜3文）",
  "ripple": [
    {{"level": "1次", "title": "短い名前", "detail": "1〜2文"}},
    {{"level": "2次", "title": "短い名前", "detail": "1〜2文"}},
    {{"level": "3次", "title": "短い名前", "detail": "1〜2文"}}
  ],
  "tailwinds": [{{"sector": "業界名", "reason": "1文", "stocks": [{{"name": "銘柄名", "code": "4桁コード"}}]}}],
  "headwinds": [{{"sector": "業界名", "reason": "1文", "stocks": [{{"name": "銘柄名", "code": "4桁コード"}}]}}],
  "counterview": "逆の見方・織り込み済みの可能性（2〜3文）",
  "watch": ["今後チェックすべき指標やイベント"],
  "sources": [{{"title": "記事タイトル", "url": "https://..."}}]
}}
```"""


def load_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def previous_weekday(d):
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def ask_claude(since, now, recent):
    client = anthropic.Anthropic()
    messages = [{
        "role": "user",
        "content": PROMPT.format(since=since, now=now, recent=recent or "なし"),
    }]
    tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 10}]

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
    now = datetime.now(JST)
    target = os.environ.get("TARGET_DATE") or now.strftime("%Y-%m-%d")

    news = load_json(NEWS_PATH, {})
    if target in news and not os.environ.get("FORCE"):
        print(f"{target} は生成済みです。")
        return

    # 月曜なら金曜朝以降のニュースが対象になる
    since = previous_weekday(now).replace(hour=7, minute=0).strftime("%Y-%m-%d %H:%M")
    recent = " / ".join(v["headline"] for _, v in sorted(news.items())[-10:])
    result = ask_claude(since, now.strftime("%Y-%m-%d %H:%M"), recent)

    news[target] = {
        **result,
        "generated_at": now.isoformat(timespec="seconds"),
        "model": MODEL,
    }
    save_json(NEWS_PATH, dict(sorted(news.items())))
    print(f"{target}: {result.get('headline')}")


if __name__ == "__main__":
    main()
