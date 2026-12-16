"""Claude helpers: style classification, language refinement, comment insights.

All functions need ANTHROPIC_API_KEY (or an `ant auth login` profile).
Call `available()` first and fall back to the heuristics when it is False.
"""

from __future__ import annotations

import json
import os
from typing import Any

MODEL = "claude-opus-5-5"
# Re-run on a fallback model if a safety classifier declines the request.
_FALLBACK = dict(betas=["server-side-fallback-2026-07-01"], fallbacks="default")

PRESENTER_TYPES = ["face_on_camera", "faceless_voiceover", "ai_generated", "animation",
                   "screen_recording", "text_and_music", "clips_compilation", "mixed", "unknown"]


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _client():
    import anthropic
    return anthropic.Anthropic()


def _check(message) -> None:
    if message.stop_reason == "refusal":
        raise RuntimeError(f"Claude declined the request: {getattr(message, 'stop_details', None)}")


def json_call(system: str, content: Any, schema: dict, effort: str = "low", max_tokens: int = 16000) -> dict:
    """Single request whose answer is guaranteed to match `schema`."""
    message = _client().beta.messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        system=system,
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": content}],
        **_FALLBACK,
    )
    _check(message)
    text = next(b.text for b in message.content if b.type == "text")
    return json.loads(text)


def stream_text(system: str, messages: list[dict], effort: str = "high", max_tokens: int = 64000) -> str:
    """Long-form answer; streamed so big outputs don't hit HTTP timeouts."""
    with _client().beta.messages.stream(
        model=MODEL,
        max_tokens=max_tokens,
        system=system,
        thinking={"type": "adaptive"},
        output_config={"effort": effort},
        messages=messages,
        **_FALLBACK,
    ) as stream:
        message = stream.get_final_message()
    _check(message)
    text = "".join(b.text for b in message.content if b.type == "text")
    if message.stop_reason == "max_tokens":
        text += "\n\n> Note: output was truncated (max_tokens reached)."
    return text


WEB_SEARCH_TOOL = {"type": "web_search_20260318", "name": "web_search", "max_uses": 15}


def stream_research(system: str, prompt: str, web_search: bool = True, effort: str = "high",
                    max_tokens: int = 64000, max_continuations: int = 6) -> str:
    """Long answer that may research the web first. Returns markdown with a Sources list.

    If web search is unavailable for the account, retries once without it and says so.
    """
    import anthropic

    messages: list[dict] = [{"role": "user", "content": prompt}]
    tools = [WEB_SEARCH_TOOL] if web_search else []
    parts: list[str] = []
    sources: dict[str, str] = {}
    note = ""
    for _ in range(max_continuations):
        try:
            with _client().beta.messages.stream(
                model=MODEL, max_tokens=max_tokens, system=system, thinking={"type": "adaptive"},
                output_config={"effort": effort}, messages=messages, **({"tools": tools} if tools else {}),
                **_FALLBACK,
            ) as stream:
                message = stream.get_final_message()
        except anthropic.BadRequestError as e:
            if not tools or "web_search" not in str(e).lower() and "tool" not in str(e).lower():
                raise
            tools, note = [], "\n\n> Note: web search is not enabled for this API account, so this was written " \
                              "without live research. Turn it on in the Claude Console (Settings → Privacy/Features)."
            continue
        _check(message)
        for b in message.content:
            if b.type == "text":
                parts.append(b.text)
            elif b.type == "web_search_tool_result" and isinstance(b.content, list):
                for r in b.content:
                    url = getattr(r, "url", None)
                    if url:
                        sources.setdefault(url, getattr(r, "title", None) or url)
        if message.stop_reason != "pause_turn":
            break
        # Server tool loop hit its step limit — continue the same turn.
        messages = messages + [{"role": "assistant", "content": message.content}]
    text = "".join(parts).strip()
    if message.stop_reason == "max_tokens":
        text += "\n\n> Note: output was truncated (max_tokens reached)."
    if sources:
        text += "\n\n---\n**Sources searched**\n" + "\n".join(f"- [{t}]({u})" for u, t in list(sources.items())[:40])
    return text + note


def _batches(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


# ---------------------------------------------------------------- 2. channel style
_STYLE_SYSTEM = """You label YouTube channels by the kind of content they make, so a new
creator can see which *formats* are trending. YouTube's own categories
("Entertainment", "People & Blogs") are too coarse; describe the actual format.

For each channel return:
- style: 3-7 words, format first, e.g. "faceless AI horror story Shorts",
  "Hindi stock-market explainer with charts", "Telugu movie trailer / studio",
  "prank vlog family channel", "cricket highlights compilation".
  Mention the language only when it is part of the niche.
- presenter: one of the allowed values.
- is_big_media: true for TV networks, film studios, music labels, news
  broadcasters and celebrity/official channels a newcomer cannot copy.
Base it only on the titles, tags and category given."""

_STYLE_SCHEMA = {
    "type": "object",
    "properties": {
        "channels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "channel_id": {"type": "string"},
                    "style": {"type": "string"},
                    "presenter": {"type": "string", "enum": PRESENTER_TYPES},
                    "is_big_media": {"type": "boolean"},
                },
                "required": ["channel_id", "style", "presenter", "is_big_media"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["channels"],
    "additionalProperties": False,
}


def classify_channel_styles(channels: list[dict]) -> dict[str, dict]:
    """channels: [{channel_id, channel, category, titles: [...], tags: [...]}] -> {channel_id: labels}."""
    out: dict[str, dict] = {}
    for batch in _batches(channels, 40):
        payload = json.dumps(batch, ensure_ascii=False)
        data = json_call(_STYLE_SYSTEM, f"<channels>\n{payload}\n</channels>", _STYLE_SCHEMA)
        for c in data["channels"]:
            out[c["channel_id"]] = {k: c[k] for k in ("style", "presenter", "is_big_media")}
    return out


# ---------------------------------------------------------------- 4. language
_LANG_SYSTEM = """Identify the spoken language of each YouTube video from its title and
description snippet. Return an ISO 639-1 code (e.g. hi, mr, ne, ur, en, ta, bn).
Tell Hindi from Marathi and Nepali (all Devanagari) by vocabulary. Hindi or
other Indian languages written in Latin letters ("Hinglish": "kya baat hai",
"bhai log") are that Indian language, not English. Use "en" only for English."""

_LANG_SCHEMA = {
    "type": "object",
    "properties": {
        "videos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"video_id": {"type": "string"}, "language": {"type": "string"}},
                "required": ["video_id", "language"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["videos"],
    "additionalProperties": False,
}


def refine_languages(videos: list[dict]) -> dict[str, str]:
    """videos: [{video_id, title, description}] -> {video_id: language code}."""
    out: dict[str, str] = {}
    for batch in _batches(videos, 80):
        payload = json.dumps(batch, ensure_ascii=False)
        data = json_call(_LANG_SYSTEM, f"<videos>\n{payload}\n</videos>", _LANG_SCHEMA)
        for v in data["videos"]:
            out[v["video_id"]] = v["language"].lower().split("-")[0]
    return out


# ---------------------------------------------------------------- AI-generated video detection
AI_VERDICTS = ["ai_generated", "likely_ai", "unclear", "not_ai"]

_AIDETECT_SYSTEM = """You judge whether YouTube videos are AI-generated content: visuals made
with image/video generators (Midjourney, Flux, Sora, Veo, Kling, Runway, Pika,
Hailuo…), AI avatars, or AI-voiced slideshows of generated images. Real footage,
game footage, film trailers, music videos, vlogs and hand-made animation are not_ai.

You get each video's title, channel, tags, description snippet, the uploader's
synthetic-media disclosure (true/false/null) and sometimes its thumbnail image.
Thumbnail tells: waxy/plastic skin, over-smooth lighting, surreal or impossible
scenes, warped hands/text, uniform "AI art" look across a channel.

For each video return:
- verdict: ai_generated (clear), likely_ai, unclear, not_ai
- confidence: 0-100
- niche: 2-6 words naming the AI content type, e.g. "AI animal rescue Shorts",
  "AI Hindi moral stories", "AI historical POV", "AI baby dance", "AI horror story",
  "AI kids cartoon songs". Use "not AI" when verdict is not_ai.
- reason: one short sentence with the evidence."""

_AIDETECT_SCHEMA = {
    "type": "object",
    "properties": {
        "videos": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "video_id": {"type": "string"},
                    "verdict": {"type": "string", "enum": AI_VERDICTS},
                    "confidence": {"type": "integer"},
                    "niche": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["video_id", "verdict", "confidence", "niche", "reason"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["videos"],
    "additionalProperties": False,
}


def detect_ai_videos(videos: list[dict], use_thumbnails: bool = True) -> dict[str, dict]:
    """videos: [{video_id, title, channel, tags, description, synthetic_disclosure, thumbnail}]."""
    out: dict[str, dict] = {}
    size = 10 if use_thumbnails else 40
    for batch in _batches(videos, size):
        meta = [{k: v[k] for k in ("video_id", "title", "channel", "tags", "description",
                                   "synthetic_disclosure")} for v in batch]
        content: list[dict] = [{"type": "text", "text": "<videos>\n" + json.dumps(meta, ensure_ascii=False)
                                + "\n</videos>"}]
        if use_thumbnails:
            for v in batch:
                if v.get("thumbnail"):
                    content.append({"type": "text", "text": f"Thumbnail of {v['video_id']}:"})
                    content.append({"type": "image", "source": {"type": "url", "url": v["thumbnail"]}})
        try:
            data = json_call(_AIDETECT_SYSTEM, content, _AIDETECT_SCHEMA)
        except Exception:
            if not use_thumbnails:
                raise
            # A thumbnail URL that can't be fetched fails the whole request; retry on text only.
            data = json_call(_AIDETECT_SYSTEM, content[:1], _AIDETECT_SCHEMA)
        for r in data["videos"]:
            out[r["video_id"]] = {k: r[k] for k in ("verdict", "confidence", "niche", "reason")}
    return out


# ---------------------------------------------------------------- 6. comments
_COMMENTS_SYSTEM = """You read viewer comments from a YouTube channel's best videos and pull
out what the audience wants. Quote or paraphrase briefly, keep each item short,
merge duplicates, and order by how often/strongly it comes up. Write in English
even if the comments are in another language."""

_COMMENTS_SCHEMA = {
    "type": "object",
    "properties": {
        "requested_topics": {"type": "array", "items": {"type": "string"}},
        "unanswered_questions": {"type": "array", "items": {"type": "string"}},
        "what_viewers_love": {"type": "array", "items": {"type": "string"}},
        "complaints": {"type": "array", "items": {"type": "string"}},
        "audience_profile": {"type": "string"},
    },
    "required": ["requested_topics", "unanswered_questions", "what_viewers_love",
                 "complaints", "audience_profile"],
    "additionalProperties": False,
}


def comment_insights(comments: list[dict]) -> dict:
    """comments: [{video, text, likes}] -> structured audience insights."""
    payload = json.dumps(comments[:400], ensure_ascii=False)
    return json_call(_COMMENTS_SYSTEM, f"<comments>\n{payload}\n</comments>", _COMMENTS_SCHEMA,
                     effort="medium")
