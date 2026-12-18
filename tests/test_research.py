"""Offline tests for niche/keyword research, ideas and scripts (fake YouTube + fake Claude)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from test_pipeline import VIDEOS, client, tmp_db  # noqa: F401  (tmp_db is an autouse fixture)

from ytrend import ai, ideas, research
from ytrend.prompts import IDEA_PLACEHOLDER, KEYWORDS_PLACEHOLDER


class SuggestResp:
    def __init__(self, body, status=200):
        self.status_code, self.content = status, json.dumps(body).encode()


class SuggestSession:
    def __init__(self):
        self.queries = []

    def get(self, url, params, timeout):
        q = params["q"]
        self.queries.append(q)
        if q == "car maintenance":
            return SuggestResp([q, ["car maintenance tips", "car maintenance checklist", "car maintenance cost"]])
        if q.endswith(" c"):
            return SuggestResp([q, ["car maintenance checklist", "car maintenance cost india"]])
        return SuggestResp([q, []])


def test_rpm_and_goal():
    assert research.rpm_estimate("car maintenance", "US / UK / Canada / Australia")["rpm_group"] == "Cars / automobiles"
    india = research.rpm_estimate("parenting tips", "India")
    us = research.rpm_estimate("parenting tips", "US / UK / Canada / Australia")
    assert india["rpm_high"] < us["rpm_high"]
    assert research.rpm_estimate("horror story", fmt="short")["rpm_high"] < 0.2
    assert research.rpm_estimate("zzz")["rpm_group"] == "Other / unknown"
    plan = research.goal_plan(84_000, 10, videos_per_week=3)
    assert plan["views_per_month"] == 8_400_000 and plan["yearly_income"] == 1_008_000
    kw = research.channel_keywords(["car care", "car care", "engine"] + [f"keyword number {i}" for i in range(60)])
    assert kw.startswith('"car care" engine') and len(kw) <= 500


def test_suggestions_and_expand():
    s = SuggestSession()
    out = research.expand_keywords("car maintenance", deep=True, session=s)
    assert len(s.queries) == 1 + len(research.EXPAND_SUFFIXES) + len(research.EXPAND_PREFIXES)
    top = {o["keyword"]: o for o in out}
    # suggested for two different partial queries -> ranked first
    assert out[0]["keyword"] == "car maintenance checklist" and top["car maintenance checklist"]["suggested_for"] == 2
    assert out[0]["suggest_score"] == 10.0
    # cached: a second call makes no requests
    s2 = SuggestSession()
    assert research.suggestions("car maintenance", session=s2) and s2.queries == []
    # failures are swallowed
    bad = SimpleNamespace(get=lambda *a, **k: SuggestResp({}, 500))
    assert research.suggestions("x", session=bad) == []


def test_keyword_metrics_and_niches():
    yt = client()
    m = research.keyword_metrics(yt, "horror story", "IN", "hi", small_subs=50_000, min_views=300_000)
    assert m["results"] == 6 and m["small_channel_wins"] == 2  # v1 (900k) and v2 (400k) on the 40k channel
    assert 0 < m["demand"] <= 10 and 0 <= m["competition"] <= 10
    assert m["big_channel_share"] == round(2 / 6, 2)
    assert m["top_videos"][0]["views"] == 900_000

    rep = research.compare_niches(yt, ["horror story", "car repair"], "IN", None, small_subs=50_000,
                                  min_views=100_000, audience="India")
    assert len(rep) == 2 and rep[0]["opportunity"] >= rep[1]["opportunity"]
    horror = next(r for r in rep if r["niche"] == "horror story")
    assert horror["small_winner_channels"] == 1 and horror["winners"][0]["video_id"] == "v1"
    assert horror["rpm_group"] == "Stories / horror / mystery"


def test_consistency_and_min_views():
    from ytrend import trending
    c = research.consistency(client(), "UCaaaaaaaaaaaaaaaaaaaaaa", hit_views=900_000, exclude="v1")
    assert c["videos"] == 3 and c["median_views"] == 120_000  # v2 400k, v5 120k, v6 80k
    assert c["verdict"].startswith("🟡")
    res = trending.find_breakouts(client(), "IN", None, max_subscribers=500_000, min_views=300_000)
    assert {r["video_id"] for r in res} == {"v1", "v2"}


def test_idea_and_script_prompts():
    p = ideas.ideas_prompt(["car maintenance checklist"], [{
        "keyword": "car maintenance checklist", "demand": 6.1, "competition": 3.0, "small_channel_wins": 2,
        "top_videos": [{"title": "Do this every month", "views": 1_200_000, "channel": "Garage", "subscribers": 8000}]}],
        language="Hindi")
    assert KEYWORDS_PLACEHOLDER not in p and "- car maintenance checklist" in p
    assert "1,200,000 views" in p and "Hindi" in p
    s = ideas.script_prompt("Why your car battery dies in winter", length="short60", language="Hinglish")
    assert IDEA_PLACEHOLDER not in s and "Why your car battery dies in winter" in s
    assert "LENGTH OVERRIDE" in s and "NUMBER 3" in s and "Hinglish" in s
    assert "LENGTH OVERRIDE" not in ideas.script_prompt("x")
    notes = ideas.reference_notes_from_analysis({"deep_dive": [
        {"title": "T", "duration": "8:30", "transcript": "[0:00] Imagine this.\n[0:20] Then...\n[0:40] more"}]})
    assert "Imagine this." in notes and "more" not in notes


def _block(**kw):
    return SimpleNamespace(**kw)


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.message


def test_stream_research_continues_and_lists_sources(monkeypatch):
    calls = []
    msgs = [
        _block(stop_reason="pause_turn", content=[
            _block(type="text", text="Researching… "),
            _block(type="web_search_tool_result", content=[_block(url="https://a.example", title="A")])]),
        _block(stop_reason="end_turn", content=[_block(type="text", text="## 30 ideas")]),
    ]

    def stream(**kw):
        calls.append(kw)
        return FakeStream(msgs[len(calls) - 1])

    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    monkeypatch.setattr(ai, "_client", lambda: fake)
    out = ai.stream_research("sys", "prompt")
    assert out.startswith("Researching… ## 30 ideas") and "[A](https://a.example)" in out
    assert len(calls) == 2 and calls[0]["tools"][0]["type"] == "web_search_20260318"
    assert calls[0]["thinking"] == {"type": "adaptive"} and calls[0]["fallbacks"] == "default"
    assert calls[1]["messages"][-1]["role"] == "assistant"  # continued the paused turn

    calls.clear()
    msgs[:] = [_block(stop_reason="end_turn", content=[_block(type="text", text="no web")])]
    assert ai.stream_research("sys", "p", web_search=False) == "no web" and "tools" not in calls[0]


def test_trending_keywords(monkeypatch):
    import time
    from test_pipeline import VIDEOS
    # Two channels share "#bhootkikahani" / "haunted village"; channel A alone uses "raat 3".
    monkeypatch.setitem(VIDEOS["v1"]["snippet"], "description", "Watch till end #BhootKiKahani #shorts")
    monkeypatch.setitem(VIDEOS["v3"]["snippet"], "description", "#bhootkikahani")
    monkeypatch.setitem(VIDEOS["v1"]["snippet"], "tags", ["haunted village", "Chan UCaaaaaaaaaaaaaaaaaaaaaa"])
    monkeypatch.setitem(VIDEOS["v4"]["snippet"], "tags", ["Haunted Village"])
    terms = research.video_terms(VIDEOS["v1"])
    assert "bhootkikahani" in terms and "shorts" not in terms
    assert "real horror" in terms.values() or "real horror story" in terms.values()

    res = research.trending_keywords(client(), "IN", None, days=30, duration=None)
    kws = {r["keyword"]: r for r in res["keywords"]}
    assert res["videos_scanned"] == 6 and res["queries"] == ["(everything popular)"]
    assert "#bhootkikahani" in kws and kws["#bhootkikahani"]["channels"] == 2
    assert "haunted village" in kws and kws["haunted village"]["videos"] == 2
    assert all(r["channels"] >= 2 for r in res["keywords"])
    assert not any("chan" in k for k in kws)  # channel names are not keywords
    assert all(r["trend"] == "" for r in res["keywords"])  # first run: nothing to compare
    urls = [r["example_url"] for r in res["keywords"]]
    assert len(set(urls)) == len(urls)  # each keyword gets its own example while videos last

    # A run from >12 h ago without "haunted village" makes it new.
    key = next(iter(storage_keys()))
    runs = research.storage.kv_get(key)
    runs[0]["ts"] -= 13 * 3600
    runs[0]["scores"].pop("hauntedvillage")
    research.storage.kv_put(key, runs)
    res2 = research.trending_keywords(client(), "IN", None, days=30, duration=None)
    kws2 = {r["keyword"]: r["trend"] for r in res2["keywords"]}
    assert kws2["haunted village"] == "🆕 new" and kws2["#bhootkikahani"] == "➡️ steady"
    assert len(research.storage.kv_get(key)) == 2

    # Excluding the only category drops every video.
    none = research.trending_keywords(client(), "IN", None, days=30, duration=None,
                                      exclude_categories=["Entertainment"])
    assert none["keywords"] == [] and none["excluded_videos"] == 6 and none["videos_scanned"] == 0


def storage_keys():
    import sqlite3
    with sqlite3.connect(research.storage.DB_PATH) as c:
        return [r[0] for r in c.execute("SELECT key FROM kv")]


def test_exclude_categories_everywhere():
    from ytrend import ai_finder, trending
    ex = ["Entertainment"]  # the fake API files every video under Entertainment
    found, funnel = ai_finder.discover(client(), ["ai"], "IN", None, exclude_categories=ex)
    assert found == [] and funnel["after excluded categories"] == 0
    found, funnel = ai_finder.discover(client(), ["ai"], "IN", None, exclude_categories=["Gaming"], min_vph=1)
    assert found and funnel["after excluded categories"] == 6
    rows, funnel = ai_finder.scan_channels(client(), ["UCaaaaaaaaaaaaaaaaaaaaaa"], days=30, exclude_categories=ex)
    assert rows == [] and funnel["after excluded categories"] == 0
    assert trending.find_breakouts(client(), "IN", None, exclude_categories=ex) == []
    assert trending.find_breakouts(client(), "IN", None, exclude_categories=["Music"])
    rep = research.compare_niches(client(), ["horror story"], "IN", exclude_categories=ex)
    assert rep[0]["videos_checked"] == 0 and rep[0]["winners"] == []
