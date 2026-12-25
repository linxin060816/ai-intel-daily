#!/usr/bin/env python3
"""AI 情报采集器：零依赖、零付费 API Key。

数据源（全部公开免费）：
- Hacker News (Algolia API)         -> 新闻/讨论热度
- GitHub Search API                 -> 过去24小时新建的高星开源项目
                                      (Actions 里自动用 GITHUB_TOKEN 提额，本地无 token 也能跑)
- Hugging Face API                  -> 过去24小时更新的模型
- 官方博客 / 科技媒体 RSS            -> AI 新闻与模型发布

输出：
- data/latest.json        结构化原始情报（给 Muse 做中文编辑）
- reports/YYYY-MM-DD-raw.md  原始清单（标题保留原文，不冒充翻译）
中文早报由 Muse 每天读取 latest.json 后分类、翻译、点评并推送到专属空间。
"""
import json
import math
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BJ = timezone(timedelta(hours=8))
NOW = datetime.now(timezone.utc)
SINCE = NOW - timedelta(hours=24)
UA = {"User-Agent": "ai-intel-daily/1.0 (+github-actions)"}

RSS_FEEDS = [
    ("OpenAI 官方", "https://openai.com/news/rss.xml", "news"),
    ("Google DeepMind 官方", "https://deepmind.google/blog/rss.xml", "news"),
    ("Hugging Face 官方博客", "https://huggingface.co/blog/feed.xml", "model"),
    ("Google AI 官方", "https://blog.google/technology/ai/rss/", "news"),
    ("NVIDIA 官方博客", "https://blogs.nvidia.com/feed/", "news"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/", "news"),
    ("The Verge AI", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", "news"),
    ("量子位", "https://www.qbitai.com/feed", "news"),
]

PRACTICAL_KEYWORDS = [
    "open source", "open-source", "开源", "release", "发布", "api", "sdk",
    "agent", "智能体", "tool", "工具", "free", "免费", "local", "本地",
    "model", "模型", "framework", "框架", "workflow", "自动化", "tutorial",
    "benchmark", "评测", "inference", "推理", "fine-tun", "微调", "rag",
    "mcp", "cli", "plugin", "插件", "dataset", "数据集",
]
AUTHORITY = {"OpenAI 官方": 3, "Google DeepMind 官方": 3, "Hugging Face 官方博客": 2,
             "Google AI 官方": 2, "NVIDIA 官方博客": 2, "量子位": 1}
AI_RE = re.compile(r"(\bai\b|a\.i\.|llm|gpt|claude|gemini|openai|anthropic|deepmind|"
                   r"agent|智能体|人工智能|大模型|模型|neural|machine learning|"
                   r"chatbot|机器人|具身|推理|多模态|生成式)", re.I)
SPAM_RE = re.compile(r"(uncensored|nsfw|smut|porn|adult|18\+|crack|keygen|"
                     r"free[- ]?download|internal-testing|spicy)", re.I)


def fetch(url, headers=None, timeout=25):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_json(url, headers=None):
    return json.loads(fetch(url, headers).decode("utf-8", "replace"))


def iso(dt):
    return dt.astimezone(BJ).strftime("%Y-%m-%d %H:%M")


def score(item):
    """热度分：真实互动指标取对数；实用分：关键词 + 来源权威。均为 0-10。"""
    m = item.get("metrics", {})
    heat_raw = (m.get("points", 0) * 2 + m.get("comments", 0) * 3
                + m.get("stars", 0) * 2 + m.get("likes", 0) * 5
                + math.log10(m.get("downloads", 0) + 1) * 8)  # HF 下载量是累计值，降权
    if heat_raw:
        heat = round(min(10.0, math.log10(heat_raw + 1) * 3.2), 1)
    else:  # RSS 无互动指标，按来源权威给基准热度
        heat = 4.0 + AUTHORITY.get(item["source"], 0) * 0.8
    text = (item["title"] + " " + item.get("summary", "")).lower()
    hits = sum(1 for k in PRACTICAL_KEYWORDS if k in text)
    practical = round(min(10.0, 3.0 + hits * 0.9 + AUTHORITY.get(item["source"], 0)), 1)
    item["heat_score"] = heat
    item["practical_score"] = practical
    item["total_score"] = round(heat * 0.55 + practical * 0.45, 2)
    return item


def collect_hn(status):
    items, seen = [], set()
    for q in ["AI", "LLM", "OpenAI", "Anthropic", "AI agent", "open source model"]:
        params = urllib.parse.urlencode({
            "query": q, "tags": "story", "hitsPerPage": 40,
            "numericFilters": f"created_at_i>{int(SINCE.timestamp())},points>8",
        })
        try:
            data = fetch_json(f"https://hn.algolia.com/api/v1/search?{params}")
        except Exception as e:  # noqa: BLE001
            status.append({"source": f"Hacker News/{q}", "ok": False, "error": str(e)[:120]})
            continue
        for h in data.get("hits", []):
            oid = h.get("objectID")
            if oid in seen or not h.get("title") or not AI_RE.search(h["title"]):
                continue
            seen.add(oid)
            items.append({
                "category": "news", "source": "Hacker News",
                "title": h["title"],
                "url": h.get("url") or f"https://news.ycombinator.com/item?id={oid}",
                "discussion_url": f"https://news.ycombinator.com/item?id={oid}",
                "published_at": iso(datetime.fromtimestamp(h["created_at_i"], timezone.utc)),
                "summary": "",
                "metrics": {"points": h.get("points", 0), "comments": h.get("num_comments", 0)},
            })
    status.append({"source": "Hacker News", "ok": True, "count": len(items)})
    return items


def collect_github(status):
    items, seen = [], set()
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    since_date = SINCE.strftime("%Y-%m-%d")
    queries = [
        f"created:>={since_date} stars:>15 ai",
        f"created:>={since_date} stars:>15 llm",
        f"created:>={since_date} stars:>15 agent",
        f"created:>={since_date} stars:>30 machine-learning",
    ]
    for q in queries:
        params = urllib.parse.urlencode({"q": q, "sort": "stars", "order": "desc", "per_page": 30})
        try:
            data = fetch_json(f"https://api.github.com/search/repositories?{params}", headers)
        except Exception as e:  # noqa: BLE001
            status.append({"source": f"GitHub/{q}", "ok": False, "error": str(e)[:120]})
            continue
        for r in data.get("items", []):
            if r["full_name"] in seen:
                continue
            blob = r["full_name"] + " " + (r.get("description") or "")
            stars, forks = r.get("stargazers_count", 0), r.get("forks_count", 0)
            if SPAM_RE.search(blob):
                continue
            if stars > 500 and forks < stars * 0.01:  # 高星零 fork 多为刷星/SEO 仓库
                continue
            created = datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
            if created < SINCE:
                continue
            seen.add(r["full_name"])
            items.append({
                "category": "open_source", "source": "GitHub",
                "title": r["full_name"],
                "url": r["html_url"],
                "published_at": iso(created),
                "summary": (r.get("description") or "")[:300],
                "language": r.get("language") or "",
                "topics": r.get("topics", [])[:6],
                "metrics": {"stars": r.get("stargazers_count", 0), "forks": r.get("forks_count", 0)},
            })
    status.append({"source": "GitHub", "ok": True, "count": len(items)})
    return items


def collect_hf(status):
    items = []
    try:
        data = fetch_json("https://huggingface.co/api/models"
                          "?sort=lastModified&direction=-1&limit=200&full=false")
    except Exception as e:  # noqa: BLE001
        status.append({"source": "Hugging Face", "ok": False, "error": str(e)[:120]})
        return items
    for m in data:
        lm = m.get("lastModified") or m.get("createdAt")
        if not lm:
            continue
        dt = datetime.fromisoformat(lm.replace("Z", "+00:00"))
        if dt < SINCE:
            continue
        likes, downloads = m.get("likes", 0), m.get("downloads", 0)
        if SPAM_RE.search(m["id"]):
            continue
        if likes < 5 and not (downloads >= 5000 and likes >= 2):
            continue  # 过滤无人问津的微调灌水模型
        items.append({
            "category": "model", "source": "Hugging Face",
            "title": m["id"],
            "url": f"https://huggingface.co/{m['id']}",
            "published_at": iso(dt),
            "summary": f"pipeline: {m.get('pipeline_tag') or '未标注'}",
            "metrics": {"likes": likes, "downloads": downloads},
        })
    status.append({"source": "Hugging Face", "ok": True, "count": len(items)})
    return items


def _text(el, *names):
    for n in names:
        child = el.find(n)
        if child is not None and child.text:
            return child.text.strip()
    return ""


def collect_rss(status):
    items = []
    for name, url, category in RSS_FEEDS:
        try:
            root = ET.fromstring(fetch(url))
        except Exception as e:  # noqa: BLE001
            status.append({"source": name, "ok": False, "error": str(e)[:120]})
            continue
        count = 0
        entries = root.findall(".//item") or root.findall(
            ".//{http://www.w3.org/2005/Atom}entry")
        for e in entries:
            title = _text(e, "title", "{http://www.w3.org/2005/Atom}title")
            link = _text(e, "link")
            if not link:
                le = e.find("{http://www.w3.org/2005/Atom}link")
                link = le.get("href", "") if le is not None else ""
            raw_date = _text(e, "pubDate", "{http://www.w3.org/2005/Atom}published",
                             "{http://www.w3.org/2005/Atom}updated")
            try:
                dt = parsedate_to_datetime(raw_date)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except Exception:  # noqa: BLE001
                try:
                    dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
                except Exception:  # noqa: BLE001
                    continue
            if dt < SINCE or not title or not link:
                continue
            if name in ("量子位", "TechCrunch AI", "The Verge AI", "NVIDIA 官方博客") \
                    and not AI_RE.search(title):
                continue  # 媒体源只留标题明确与 AI 相关的，避免电视/硬件稿混入
            summary = re.sub(r"<[^>]+>", " ", _text(
                e, "description", "{http://www.w3.org/2005/Atom}summary"))
            items.append({
                "category": category, "source": name, "title": title, "url": link,
                "published_at": iso(dt),
                "summary": re.sub(r"\s+", " ", summary).strip()[:300],
                "metrics": {},
            })
            count += 1
        status.append({"source": name, "ok": True, "count": count})
    return items


def dedupe(items):
    seen, out, token_sets = set(), [], []
    stop = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "is", "now", "has"}
    for it in sorted(items, key=lambda x: x["total_score"], reverse=True):
        key = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", it["title"].lower())[:60]
        url_key = it["url"].split("?")[0].rstrip("/")
        if key in seen or url_key in seen:
            continue
        tokens = {t for t in re.findall(r"[a-z0-9]+", it["title"].lower())
                  if t not in stop and len(t) > 2}
        if tokens and any(len(tokens & prev) / max(1, min(len(tokens), len(prev))) >= 0.55
                          for prev in token_sets):
            continue  # 同一事件的不同标题只留热度最高的一条
        seen.add(key)
        seen.add(url_key)
        token_sets.append(tokens)
        out.append(it)
    return out


def main():
    status = []
    items = []
    for fn in (collect_rss, collect_hn, collect_github, collect_hf):
        try:
            items += fn(status)
        except Exception as e:  # noqa: BLE001 - 单个源挂了不拖垮整期
            status.append({"source": fn.__name__, "ok": False, "error": str(e)[:160]})
    items = dedupe([score(i) for i in items])
    # 每类保留上限，避免早报变成流水账
    caps = {"news": 25, "open_source": 20, "model": 20}
    kept, counts = [], {}
    for it in items:
        c = it["category"]
        if counts.get(c, 0) >= caps.get(c, 15):
            continue
        counts[c] = counts.get(c, 0) + 1
        kept.append(it)

    today_bj = NOW.astimezone(BJ).strftime("%Y-%m-%d")
    payload = {
        "date_beijing": today_bj,
        "generated_at_beijing": iso(NOW),
        "window_hours": 24,
        "window_start_beijing": iso(SINCE),
        "total": len(kept),
        "counts": counts,
        "source_status": status,
        "items": kept,
    }
    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "data" / "latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (ROOT / "data" / f"{today_bj}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    labels = {"news": "📰 AI 新闻", "open_source": "🚀 开源项目", "model": "🧠 模型更新"}
    lines = [f"# AI 情报原始清单 · {today_bj}（北京时间）", "",
             f"窗口：过去 24 小时（{iso(SINCE)} 起）｜共 {len(kept)} 条｜"
             "标题为原文，中文编辑版由 Muse 生成", ""]
    for cat in ("news", "open_source", "model"):
        group = [i for i in kept if i["category"] == cat]
        lines += [f"## {labels[cat]}（{len(group)}）", ""]
        for i in group:
            m = " ".join(f"{k}={v}" for k, v in i["metrics"].items() if v)
            lines.append(f"- [{i['title']}]({i['url']}) — {i['source']} · {i['published_at']}"
                         f" · 热度 {i['heat_score']} / 实用 {i['practical_score']}"
                         + (f" · {m}" if m else ""))
            if i.get("summary"):
                lines.append(f"  - {i['summary']}")
        lines.append("")
    failed = [s for s in status if not s["ok"]]
    if failed:
        lines += ["## ⚠️ 本期未取到的源", ""] + [
            f"- {s['source']}: {s.get('error', '')}" for s in failed] + [""]
    (ROOT / "reports" / f"{today_bj}-raw.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"date": today_bj, "total": len(kept), "counts": counts,
                      "failed_sources": [s["source"] for s in failed]},
                     ensure_ascii=False))
    return 0 if kept else 1


if __name__ == "__main__":
    sys.exit(main())
