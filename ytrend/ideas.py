"""Keyword -> researched video ideas -> voice-over script (Claude, optional web research)."""

from __future__ import annotations

from . import ai
from .prompts import IDEA_PLACEHOLDER, IDEAS_PROMPT, KEYWORDS_PLACEHOLDER, SCRIPT_PROMPT

_SYSTEM = ("You help a YouTube creator plan and write videos. Follow the user's prompt exactly. "
           "Answer in clean Markdown.")

SHORT_OVERRIDE = """

# LENGTH OVERRIDE (takes priority over PART 4 and the chapter timings above)

This script is for a YouTube Short / vertical video of about {seconds} seconds
(roughly {words} spoken words). Keep the same storytelling spirit but compress it:
- Hook in the first 2 seconds (no intro at all).
- One quick emotional connection line.
- A countdown of {count} discoveries instead of seven, number one strongest.
- One-line payoff that answers the hook, then a short loop-back line so the Short replays.
Label sections the same way (HOOK, NUMBER {count}, …, NUMBER ONE, ENDING)."""


def _youtube_context(keyword_rows: list[dict] | None) -> str:
    if not keyword_rows:
        return ""
    lines = ["", "", "---", "REAL YOUTUBE DATA FROM MY RESEARCH TOOL (use it; these numbers are real):"]
    for k in keyword_rows:
        lines.append(f"- Keyword \"{k['keyword']}\": demand {k.get('demand', '?')}/10, competition "
                     f"{k.get('competition', '?')}/10 (tool estimates), {k.get('small_channel_wins', 0)} "
                     "small-channel videos with high views in the top results.")
        for v in k.get("top_videos", [])[:5]:
            subs = f"{v['subscribers']:,}" if v.get("subscribers") is not None else "hidden"
            lines.append(f"    · \"{v['title']}\" — {v['views']:,} views, channel {v['channel']} ({subs} subs)")
    return "\n".join(lines)


def ideas_prompt(keywords: list[str], keyword_rows: list[dict] | None = None, language: str = "",
                 audience_note: str = "") -> str:
    text = IDEAS_PROMPT.replace(KEYWORDS_PLACEHOLDER, "\n".join(f"- {k}" for k in keywords))
    extra = []
    if language:
        extra.append(f"Write the titles in {language} (the channel's language); keep explanations in English.")
    if audience_note:
        extra.append(f"Channel / audience notes: {audience_note}")
    if extra:
        text += "\n\n" + "\n".join(extra)
    return text + _youtube_context(keyword_rows)


def script_prompt(idea: str, length: str = "long", language: str = "", narrator_note: str = "",
                  reference_notes: str = "") -> str:
    text = SCRIPT_PROMPT.replace(IDEA_PLACEHOLDER, idea.strip())
    if length.startswith("short"):
        seconds = 60 if length == "short60" else 30
        text += SHORT_OVERRIDE.format(seconds=seconds, words=int(seconds * 2.5),
                                      count=3 if seconds >= 60 else 2)
    if language:
        text += f"\n\nWrite the narration in {language}, natural spoken style for that audience."
    if narrator_note:
        text += f"\n\nNarrator / channel identity: {narrator_note}"
    if reference_notes:
        text += ("\n\nPacing reference from successful videos in this niche (match the rhythm, do not copy "
                 f"wording):\n{reference_notes}")
    return text


def generate_ideas(keywords: list[str], keyword_rows: list[dict] | None = None, language: str = "",
                   audience_note: str = "", web_search: bool = True) -> str:
    return ai.stream_research(_SYSTEM, ideas_prompt(keywords, keyword_rows, language, audience_note),
                              web_search=web_search, effort="high")


def write_script(idea: str, length: str = "long", language: str = "", narrator_note: str = "",
                 reference_notes: str = "", web_search: bool = True) -> str:
    return ai.stream_research(_SYSTEM, script_prompt(idea, length, language, narrator_note, reference_notes),
                              web_search=web_search, effort="high")


def reference_notes_from_analysis(analysis: dict | None) -> str:
    """Short pacing notes from a tab-④ channel analysis, if one is loaded."""
    if not analysis:
        return ""
    out = []
    for d in (analysis.get("deep_dive") or [])[:3]:
        transcript = d.get("transcript") or ""
        opening = "\n".join(transcript.splitlines()[:2])[:500]
        if opening:
            out.append(f"- \"{d.get('title', '')}\" ({d.get('duration', '?')}) opens with:\n{opening}")
        elif d.get("chapters"):
            out.append(f"- \"{d.get('title', '')}\" chapters: {d['chapters']}")
    return "\n".join(out)
