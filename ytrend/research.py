"""Niche & keyword research — a vidIQ-style workflow built on public data.

Search volume and competition scores from paid tools are proprietary. Everything
here is an *estimate* from what YouTube exposes:

- demand: YouTube search suggestions (what people type) and how many views the
  top results for a keyword collect per day;
- competition: how many videos YouTube reports for the keyword and how many of
  the top results come from big channels;
- "small channels winning": recent videos with lots of views from channels with
  few subscribers — proof that a newcomer can break in.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from statistics import median
from typing import Callable

import requests

from . import storage
from .ai_finder import _enrich, _since
from .trending import _video_row
from .utils import hours_since
from .youtube import YouTubeClient

SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
BIG_CHANNEL = 100_000

# ---------------------------------------------------------------- RPM estimates
# Rough long-form RPM (creator revenue per 1,000 views, USD) for a mostly US/UK
# audience. Real RPM varies a lot by audience country, season and video length.
RPM_TABLE: list[tuple[str, str, float, float]] = [
    # label, regex, low, high
    ("Insurance / loans / credit", r"insurance|loan|credit card|mortgage|bima", 15, 40),
    ("Finance / investing", r"financ|invest|stock|share market|trading|crypto|money|tax|mutual fund|paisa", 12, 30),
    ("Real estate", r"real estate|property|house flip", 10, 25),
    ("Cars / automobiles", r"\bcar\b|cars|auto|vehicle|mechanic|bike|motorcycle|gaadi", 10, 30),
    ("Business / marketing", r"business|marketing|startup|entrepreneur|side hustle|ecommerce", 8, 20),
    ("Tech / software", r"tech|software|\bai\b|gadget|phone|laptop|coding|programming", 5, 15),
    ("Parenting", r"parent|baby|toddler|pregnan|mom\b|kids? (?:care|health)", 6, 14),
    ("Relationships", r"relationship|dating|marriage|breakup|love life|psychology", 5, 14),
    ("Health / fitness", r"health|fitness|workout|diet|weight loss|yoga|nutrition|ayurved", 4, 10),
    ("Education / science / history", r"history|science|space|education|explain|facts|documentary|itihas", 3, 8),
    ("Travel", r"travel|tour|trip|vlog", 3, 8),
    ("Motivation / self-help", r"motivat|self.?help|success|habit|productiv|stoic", 2, 6),
    ("News / politics", r"news|politic", 2, 6),
    ("Cooking / food", r"cook|recipe|food|kitchen|khana", 2, 5),
    ("Stories / horror / mystery", r"story|stories|horror|mystery|kahani|bhoot|crime|scary", 1, 4),
    ("Comedy / entertainment", r"comedy|funny|prank|meme|entertain", 1, 4),
    ("Gaming", r"gaming|game|minecraft|gta|free fire|bgmi", 1, 4),
    ("Devotional / mythology", r"devotion|bhakti|god|mythology|mahabharat|ramayan|krishna|shiv|bhajan", 0.5, 3),
    ("Music", r"music|song|lofi|remix", 0.5, 2),
    ("Kids / animation", r"kids|nursery|cartoon|rhymes", 0.5, 2),
]
DEFAULT_RPM = ("Other / unknown", 1.0, 5.0)
AUDIENCE_FACTOR = {"US / UK / Canada / Australia": 1.0, "Europe": 0.6, "Global mix": 0.45, "India": 0.2}
SHORTS_RPM = (0.03, 0.10)  # Shorts revenue share is pooled and much lower everywhere


def rpm_estimate(text: str, audience: str = "Global mix", fmt: str = "long") -> dict:
    """Rough RPM range for a niche/keyword. Always label the result as an estimate."""
    t = (text or "").lower()
    label, low, high = DEFAULT_RPM
    for name, pattern, lo, hi in RPM_TABLE:
        if re.search(pattern, t):
            label, low, high = name, lo, hi
            break
    f = AUDIENCE_FACTOR.get(audience, 0.45)
    if fmt == "short":
        low, high = SHORTS_RPM[0] * max(f, 0.3), SHORTS_RPM[1] * max(f, 0.3)
    else:
        low, high = low * f, high * f
    return {"rpm_group": label, "rpm_low": round(low, 2), "rpm_high": round(high, 2)}


# ---------------------------------------------------------------- search suggestions
def suggestions(query: str, hl: str = "en", gl: str = "US", session: requests.Session | None = None) -> list[str]:
    """YouTube search autocomplete for `query` (free, no API key). [] on any failure."""
    key = f"suggest?{json.dumps([query, hl, gl])}"
    cached = storage.cache_get(key, 24 * 3600)
    if cached is not None:
        return cached
    try:
        resp = (session or requests).get(
            SUGGEST_URL, params={"client": "firefox", "ds": "yt", "q": query, "hl": hl, "gl": gl, "oe": "utf-8"},
            timeout=10)
        if resp.status_code != 200:
            return []
        body = json.loads(resp.content.decode("utf-8", errors="replace"))
        out = [s for s in body[1] if isinstance(s, str)]
    except Exception:
        return []
    storage.cache_put(key, out)
    return out


EXPAND_SUFFIXES = list("abcdefghijklmnoprstuvwy")
EXPAND_PREFIXES = ["how", "why", "what", "best", "top"]


def expand_keywords(seed: str, hl: str = "en", gl: str = "US", deep: bool = False,
                    session: requests.Session | None = None) -> list[dict]:
    """Grow a seed into real search phrases, ranked by how strongly YouTube suggests them.

    `suggest_score` (0-10) rises when a phrase shows up high in the list and for
    several different partial queries — a proxy for search demand.
    """
    seed = seed.strip()
    queries = [seed]
    if deep:
        queries += [f"{seed} {c}" for c in EXPAND_SUFFIXES] + [f"{p} {seed}" for p in EXPAND_PREFIXES]
    seen: dict[str, dict] = {}
    for q in queries:
        for pos, s in enumerate(suggestions(q, hl, gl, session)):
            k = s.strip().lower()
            item = seen.setdefault(k, {"keyword": s.strip(), "hits": 0, "best_pos": pos, "score": 0.0})
            item["hits"] += 1
            item["best_pos"] = min(item["best_pos"], pos)
            item["score"] += 1.0 / (1 + pos)
    if not seen:
        return []
    top = max(i["score"] for i in seen.values())
    out = []
    for i in seen.values():
        out.append({"keyword": i["keyword"], "suggest_score": round(10 * i["score"] / top, 1),
                    "suggested_for": i["hits"], "best_position": i["best_pos"] + 1})
    out.sort(key=lambda r: (-r["suggest_score"], r["keyword"]))
    return out


# ---------------------------------------------------------------- scoring helpers
def _views_per_day(r: dict) -> float:
    return r["views"] / max(hours_since(r["published_at"]) / 24, 1)


def _demand_score(views_per_day: float) -> float:
    # 10 views/day -> ~2, 1k -> ~6, 100k -> 10
    return round(min(10.0, max(0.0, math.log10(views_per_day + 1) * 2)), 1)


def _competition_score(big_share: float, total_results: int) -> float:
    volume = min(1.0, math.log10(total_results + 1) / 6)  # 1M+ results -> 1.0
    return round(10 * (0.6 * big_share + 0.4 * volume), 1)


def _opportunity(demand: float, competition: float) -> float:
    return round(demand * (10 - competition) / 10, 1)


def _rows(yt: YouTubeClient, videos: list[dict], region: str | None) -> list[dict]:
    if not videos:
        return []
    cats = yt.categories(region or "US")
    rows = [_video_row(v, cats) for v in videos]
    _enrich(yt, rows)
    return rows


def keyword_metrics(yt: YouTubeClient, keyword: str, region: str | None = None, language: str | None = None,
                    small_subs: int = 10_000, min_views: int = 100_000) -> dict:
    """Score one keyword from its top 20 search results. Costs ~102 quota units."""
    videos, total = yt.search_with_total(keyword, region=region, language=language, order="relevance", limit=20)
    rows = _rows(yt, videos, region)
    if not rows:
        return {"keyword": keyword, "results": total, "demand": 0.0, "competition": 0.0, "opportunity": 0.0,
                "median_views_per_day": 0, "big_channel_share": 0.0, "small_channel_wins": 0, "top_videos": []}
    recent = [r for r in rows if hours_since(r["published_at"]) <= 365 * 24] or rows
    vpd = median(_views_per_day(r) for r in recent)
    known = [r for r in rows if r["subscribers"] is not None]
    big_share = sum(r["subscribers"] >= BIG_CHANNEL for r in known) / max(len(known), 1)
    small_wins = [r for r in known if r["subscribers"] < small_subs and r["views"] >= min_views]
    demand = _demand_score(vpd)
    competition = _competition_score(big_share, total)
    return {
        "keyword": keyword,
        "results": total,
        "median_views_per_day": round(vpd),
        "big_channel_share": round(big_share, 2),
        "small_channel_wins": len(small_wins),
        "demand": demand,
        "competition": competition,
        "opportunity": _opportunity(demand, competition),
        "top_videos": [{k: r[k] for k in ("title", "channel", "subscribers", "views", "url", "thumbnail")}
                       for r in sorted(rows, key=lambda r: -r["views"])[:8]],
    }


def compare_niches(yt: YouTubeClient, niches: list[str], region: str | None = None, language: str | None = None,
                   days: int = 30, duration: str | None = None, small_subs: int = 10_000,
                   min_views: int = 100_000, audience: str = "Global mix",
                   exclude_categories: list[str] | None = None, progress: Callable[[float], None] | None = None) -> list[dict]:
    """Side-by-side niche report from each niche's most-viewed recent videos (~102 units per niche)."""
    out = []
    fmt = "short" if duration == "short" else "long"
    for i, niche in enumerate(niches):
        videos, total = yt.search_with_total(niche, region=region, language=language, order="viewCount", limit=50,
                                             published_after=_since(days), duration=duration)
        rows = [r for r in _rows(yt, videos, region) if r["category"] not in set(exclude_categories or [])]
        known = [r for r in rows if r["subscribers"] is not None]
        winners = sorted((r for r in known if r["subscribers"] < small_subs and r["views"] >= min_views),
                         key=lambda r: -r["views"])
        big_share = sum(r["subscribers"] >= BIG_CHANNEL for r in known) / max(len(known), 1)
        vph = median(r["views_per_hour"] for r in rows) if rows else 0
        demand = _demand_score(vph * 24)
        competition = _competition_score(big_share, total)
        out.append({
            "niche": niche,
            "videos_checked": len(rows),
            "results": total,
            "median_vph": round(vph),
            "small_channel_wins": len(winners),
            "small_winner_channels": len({r["channel_id"] for r in winners}),
            "big_channel_share": round(big_share, 2),
            "demand": demand,
            "competition": competition,
            "opportunity": _opportunity(demand, competition),
            **rpm_estimate(niche, audience, fmt),
            "winners": winners[:12],
        })
        if progress:
            progress((i + 1) / len(niches))
    out.sort(key=lambda r: (-r["opportunity"], -r["small_channel_wins"]))
    return out


# ---------------------------------------------------------------- "not luck" check
def consistency(yt: YouTubeClient, channel_id: str, hit_views: int, n: int = 12, exclude: str | None = None) -> dict:
    """Do the channel's other recent uploads also do well, or was the hit a one-off?"""
    others = [v for v in yt.channel_uploads(channel_id, limit=n + 1) if v["id"] != exclude][:n]
    views = [int(v.get("statistics", {}).get("viewCount", 0)) for v in others]
    if not views:
        return {"verdict": "no other videos", "median_views": 0, "videos": 0, "ratio": 0.0}
    med = median(views)
    ratio = med / max(hit_views, 1)
    verdict = ("✅ consistent — the format works" if ratio >= 0.2
               else "🟡 some hits — promising" if ratio >= 0.05 else "🔴 one-off — maybe luck")
    return {"verdict": verdict, "median_views": int(med), "videos": len(views), "ratio": round(ratio, 2),
            "hits": sum(v >= hit_views * 0.5 for v in views)}


# ---------------------------------------------------------------- goal & setup
YPP_RULES = [
    "Full monetization (ad revenue): 1,000 subscribers + 4,000 public watch hours in the last 12 months, "
    "OR 1,000 subscribers + 10 million public Shorts views in the last 90 days.",
    "Early tier (memberships, Super Thanks — no ad revenue): 500 subscribers + 3 public uploads in 90 days + "
    "3,000 watch hours in 12 months or 3 million Shorts views in 90 days.",
    "Thresholds change by country and over time — check YouTube Studio → Earn for the current rules.",
]


def goal_plan(monthly_income: float, rpm: float, videos_per_week: float = 3.0) -> dict:
    views_month = monthly_income / max(rpm, 0.01) * 1000
    per_video = views_month / max(videos_per_week * 4.33, 0.1)
    return {"views_per_month": round(views_month), "views_per_day": round(views_month / 30),
            "views_per_video": round(per_video), "yearly_income": round(monthly_income * 12)}


SETUP_CHECKLIST = [
    ("Turn on 2-Step Verification for the Google account", "myaccount.google.com → Security"),
    ("Verify the channel (unlocks long videos & custom thumbnails)", "youtube.com/verify"),
    ("Add channel keywords from your research", "Studio → Settings → Channel → Basic info → Keywords"),
    ("Set audience: \"No, it's not made for kids\" (unless it truly is)", "Studio → Settings → Channel → Advanced"),
    ("Upload defaults: visibility, category, tags, description template", "Studio → Settings → Upload defaults"),
    ("Turn on auto-dubbing if available — reaches other-language viewers", "Studio → Settings → Upload defaults → Advanced"),
    ("Disclose realistic AI-generated people/scenes when uploading", "Upload → Details → Altered content"),
    ("Profile picture, banner, and a one-line description saying what the channel is", "Studio → Customization"),
]


def channel_keywords(keywords: list[str], limit: int = 500) -> str:
    """Studio's keyword box: multi-word phrases in quotes, ≤ 500 characters."""
    parts, used = [], 0
    for k in dict.fromkeys(k.strip() for k in keywords if k.strip()):
        token = f'"{k}"' if " " in k else k
        if used + len(token) + 1 > limit:
            break
        parts.append(token)
        used += len(token) + 1
    return " ".join(parts)


# ---------------------------------------------------------------- trending keywords
_TK_SPLIT = re.compile(r"[\s|,.!?:;\"'()\[\]{}\-–—/\\@&+*…“”‘’<>=~^`]+")
_TK_STOP = set("""the and for with you your this that from are was were have has how what why when who will can
not but all out new its our get got just into more most than then them they video full part official live
episode vs a an of in on to is it i my me be at by as or so we he she his her do did no yes up one two
ki ka ke ko hai hain se me mein aur ye yeh wo woh ek kya kaise kyu kyun ne bhi par tak hi
की का के को है हैं से में और यह ये वो वह एक क्या कैसे ने भी पर तक ही""".split())
_GENERIC_TERMS = {"shorts", "short", "viral", "trending", "youtubeshorts", "ytshorts", "reels", "fyp", "foryou",
                  "explore", "subscribe", "shortsfeed", "viralshorts", "trendingshorts", "shortvideo", "youtube",
                  "viralvideo", "trendingvideo", "new", "2025", "2026", "2027", "like", "comment", "share", "follow",
                  "foryoupage", "feed", "tiktok", "instagram", "funny", "status", "whatsappstatus"}


def _norm(term: str) -> str:
    return "".join(c for c in term.lower() if c.isalnum() or unicodedata.category(c)[0] == "M")


def _tokens(text: str) -> list[str]:
    out = []
    for tok in _TK_SPLIT.split(text):
        tok = "".join(c for c in tok if unicodedata.category(c)[0] in "LMN").lower()
        if len(tok) >= 2 and any(c.isalpha() for c in tok):
            out.append(tok)
    return out


def video_terms(video: dict) -> dict[str, str]:
    """Candidate keywords of one raw API video: {normalized key: display form}."""
    sn = video["snippet"]
    terms: dict[str, str] = {}

    def add(display: str):
        key = _norm(display)
        if len(key) < 3 or key in _GENERIC_TERMS or key.isdigit():
            return
        # Prefer a spaced form ("horror story") over a hashtag ("#horrorstory").
        if key not in terms or (" " in display and " " not in terms[key]):
            terms[key] = display

    for h in re.findall(r"#([^\s#]{3,40})", sn["title"] + " " + sn.get("description", "")[:1500]):
        add("#" + h.strip(".,!?").lower())
    for t in sn.get("tags", [])[:30]:
        t = t.strip().lower()
        if 3 <= len(t) <= 40 and len(t.split()) <= 4:
            add(t)
    toks = _tokens(sn["title"])
    for n in (2, 3):
        for i in range(len(toks) - n + 1):
            gram = toks[i:i + n]
            if gram[0] in _TK_STOP or gram[-1] in _TK_STOP:
                continue
            add(" ".join(gram))
    return terms


def trending_keywords(yt: YouTubeClient, region: str | None, language: str | None = None, days: int = 3,
                      duration: str | None = "short", queries: list[str] | None = None, pages: int = 1,
                      include_chart: bool = False, min_channels: int = 2, top: int = 60,
                      exclude_categories: list[str] | None = None, progress: Callable[[float], None] | None = None) -> dict:
    """Keywords shared by the videos gaining views fastest right now, weighted by views/hour.

    One search page (100 units) per query; with no queries it searches all recent
    popular uploads in the region. Each keyword must appear on `min_channels`
    different channels, so one channel spamming tags can't dominate.
    """
    cats = yt.categories(region or "US")
    raw: dict[str, dict] = {}
    queries = queries or [None]
    for i, q in enumerate(queries):
        for v in yt.search_videos(query=q, region=region, language=language, published_after=_since(days),
                                  order="viewCount", limit=50 * pages, duration=duration):
            raw.setdefault(v["id"], v)
        if progress:
            progress((i + 1) / (len(queries) + include_chart))
    if include_chart:
        for v in yt.trending(region or "US", limit=50):
            if hours_since(v["snippet"]["publishedAt"]) <= days * 24:
                raw.setdefault(v["id"], v)
    excluded = set(exclude_categories or [])
    rows_by_id = {vid: _video_row(v, cats) for vid, v in raw.items()}
    skipped = [vid for vid, r in rows_by_id.items() if r["category"] in excluded]
    for vid in skipped:
        raw.pop(vid)
    channel_keys = {_norm(v["snippet"]["channelTitle"]) for v in raw.values()}

    stats: dict[str, dict] = {}
    for vid, v in raw.items():
        row = rows_by_id[vid]
        for key, display in video_terms(v).items():
            if key in channel_keys:
                continue
            s = stats.setdefault(key, {"display": {}, "channels": {}, "videos": []})
            s["display"][display] = s["display"].get(display, 0) + 1
            ch = row["channel_id"]
            s["channels"][ch] = max(s["channels"].get(ch, 0), row["views_per_hour"])
            s["videos"].append(row)

    out = []
    for key, s in stats.items():
        if len(s["channels"]) < min_channels:
            continue
        display = max(s["display"], key=lambda d: (" " in d, s["display"][d], -len(d)))
        ranked = sorted({r["video_id"]: r for r in s["videos"]}.values(), key=lambda r: -r["views_per_hour"])
        out.append({
            "keyword": display,
            "kind": "hashtag" if display.startswith("#") else "phrase/tag",
            "score": round(sum(math.log10(1 + vph) for vph in s["channels"].values()), 1),
            "channels": len(s["channels"]),
            "videos": len(s["videos"]),
            "median_vph": round(median(r["views_per_hour"] for r in s["videos"])),
            "_examples": [(r["video_id"], r["title"], r["url"]) for r in ranked[:10]],
        })
    out.sort(key=lambda r: (-r["score"], -r["channels"]))
    # Drop a phrase when a longer phrase with nearly the same reach already covers it.
    kept: list[dict] = []
    for r in out:
        k = _norm(r["keyword"])
        if any(k in _norm(o["keyword"]) and o["channels"] >= r["channels"] * 0.8 for o in kept):
            continue
        kept.append(r)
    kept = kept[:top]
    # Show a different example video per keyword where possible: a video tagged with many
    # related keywords would otherwise be the example for all of them.
    used: set[str] = set()
    for r in kept:
        ex = r.pop("_examples")
        vid, title, url = next((e for e in ex if e[0] not in used), ex[0])
        used.add(vid)
        r["example_video"], r["example_url"] = title, url
    _mark_movement(kept, f"trendkw?{region}|{language}|{duration}|{','.join(q or '*' for q in queries)}|"
                         f"{','.join(sorted(excluded))}")
    return {"keywords": kept, "videos_scanned": len(raw), "excluded_videos": len(skipped),
            "queries": [q or "(everything popular)" for q in queries]}


def _mark_movement(rows: list[dict], key: str, min_gap_h: float = 12) -> None:
    """Compare with an earlier run of the same search: 🆕 new, 📈 rising, 📉 cooling."""
    import time
    runs = storage.kv_get(key) or []
    now = time.time()
    older = [r for r in runs if now - r["ts"] >= min_gap_h * 3600]
    prev = older[-1]["scores"] if older else None
    for r in rows:
        k = _norm(r["keyword"])
        if prev is None:
            r["trend"] = ""
        elif k not in prev:
            r["trend"] = "🆕 new"
        elif r["score"] >= prev[k] * 1.3:
            r["trend"] = "📈 rising"
        elif r["score"] <= prev[k] * 0.7:
            r["trend"] = "📉 cooling"
        else:
            r["trend"] = "➡️ steady"
    runs = [r for r in runs if now - r["ts"] >= 3600] + [
        {"ts": now, "scores": {_norm(r["keyword"]): r["score"] for r in rows}}]
    storage.kv_put(key, runs[-10:])
