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
                   progress: Callable[[float], None] | None = None) -> list[dict]:
    """Side-by-side niche report from each niche's most-viewed recent videos (~102 units per niche)."""
    out = []
    fmt = "short" if duration == "short" else "long"
    for i, niche in enumerate(niches):
        videos, total = yt.search_with_total(niche, region=region, language=language, order="viewCount", limit=50,
                                             published_after=_since(days), duration=duration)
        rows = _rows(yt, videos, region)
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
