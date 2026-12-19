# Session status — YouTube Trending Analyzer

_Last updated: 19 Dec 2026 · branch `claude/adoring-bohr-bvpyt9` · latest commit `7de960d`_

This file tracks where the project stands, so any new session (or you) can pick up quickly.
The full feature guide is in [README.md](README.md).

## Goal

A web tool (Streamlit) that:
1. finds what kind of YouTube videos are trending, by language and region — with a focus on
   **AI-generated videos (mostly Shorts) with high views per hour**;
2. analyses a channel's video sequence/structure so new videos can follow the same formula;
3. writes a master prompt, video ideas and voice-over scripts for making similar videos;
4. adds a vidIQ-style research workflow: niches → keywords → ideas → script.

## Running it (Windows, `F:\Abhi\YT_Trending`)

| Step | Command / action |
|---|---|
| Update | **Close the `run.bat` window first**, then `git pull`, then start `run.bat` again |
| Check version | `git log --oneline -1` → should show `7de960d` |
| Keys | Sidebar, or `keys.bat` (git-ignored) with `set YOUTUBE_API_KEY=...` and `set ANTHROPIC_API_KEY=...` |
| Data | Everything is stored locally in `data\ytrend.db` (cache, quota, history, watchlist, snapshots) |

Never paste API keys into chat or commit them.

## Tabs and status

| Tab | What it does | Status |
|---|---|---|
| ① Trending by language | YouTube trending chart by region/language, Claude style labels, exclude categories, min VPH, trends over time | ✅ Done, used on real data. Limitation: the chart barely includes Shorts |
| ② 🤖 AI video finder | Keyword packs / similar-to-channels / watchlist; ranked by views per hour; Claude thumbnail check; filter funnel; exclude categories (Gaming by default) | ✅ Done; awaiting real-data feedback |
| ③ Breakout finder | Small channels with outsized views; min views, max subs, exclude categories, **Luck?** consistency check | ✅ Done |
| ④ Analyse channels | Cadence, formats, titles, tags, chapters, transcripts, comments; blend several channels | ✅ Done |
| ⑤ Master prompt | Screenshots + reference video file + brief → master prompt and tool packs; refine by chat | ✅ Done |
| ⑥ History | Reload/delete every saved run (all kinds, incl. niches, keywords, ideas, scripts, trending keywords) | ✅ Done |
| ⑦ 🔬 Niche → ideas → script | 🔥 Trending keywords · 1 Compare niches · 2 Keywords · 3 Video ideas (user's Prompt 2) · 4 Script (user's Prompt 3) · 5 Goal & channel setup | ✅ Done. 🔥 Trending keywords confirmed working on real data |

The user's idea and script prompts are stored verbatim in `ytrend/prompts.py` (Prompt 1, face redesign, was
deliberately not used).

## Recent changes (newest first)

| Commit | Change |
|---|---|
| `7de960d` | Trending keywords: each row shows a different example video (one video tagged with many related keywords used to repeat) |
| `577e334` | Exclude categories in AI finder (default Gaming), Breakout finder and Compare niches |
| `8cad784` | Trending keywords: exclude categories (default Music, Film & Animation, Gaming) |
| `7766fed` | 🔥 Trending keywords view: hashtags/tags/title phrases from fastest-growing videos, 🆕/📈/📉 vs earlier runs |
| `8148f43` | Tab ⑦: niche comparison, keyword suggestions + scoring, ideas and script generation, RPM, goal calculator, setup checklist; Breakout min views + Luck? check; Claude model updated |
| `b5ff942` and earlier | AI finder rework, breakout finder, trends over time, channel blending, video-file analysis, tool packs, web UI |

## Verification

- **Automated:** 20 offline tests pass (`python -m pytest -q`), using a fake YouTube API and fake Claude responses.
- **UI:** simulated click-throughs of all tabs pass with fake data.
- **Real data (user's PC):** app runs; 🔥 Trending keywords returns real results. Other tab ⑦ steps, the
  Claude-powered steps (ideas, scripts, thumbnail checks) and web search have **not yet been confirmed** on real APIs.
- YouTube search suggestions (`suggestqueries.google.com`) can't be reached from the cloud dev environment, so
  keyword expansion is only tested with fakes.

## Known limits

- Demand, competition and RPM are **estimates** from public YouTube data — they won't match vidIQ's numbers.
- Quota: 10,000 units/day. Each search-based step (trending keywords topic, niche, keyword score) costs ~100 units.
- Video ideas / scripts with web research need web search enabled on the Anthropic API account; otherwise they
  run without it and say so.
- Google Trends has no official API, so it isn't used.

## Troubleshooting seen so far

| Problem | Fix |
|---|---|
| `TypeError ... unexpected keyword argument` right after `git pull` | The app was still running with old code loaded. Close `run.bat`, start it again |
| `git pull` → 403 | Stale Windows credential after the repo went private. Remove `git:https://github.com` in Credential Manager (repo is public again) |
| "Enter your YouTube Data API key" | Create a key in Google Cloud Console → enable YouTube Data API v3 → Credentials → API key |
| `use_container_width` warnings | Fixed in an earlier update (Streamlit ≥ 1.46) |

## Open items / next steps

- [ ] Try the Claude steps on real data: ⑦ Video ideas, ⑦ Script, ② "Verify with Claude".
- [ ] Re-run 🔥 Trending keywords ≥ 12 h later with the same settings to see 🆕/📈/📉 markers.
- [ ] Share 2–3 AI Shorts channels you like, to tune ② "Similar to channels I like".
- [ ] Send screenshots of any odd results (include ②'s "How results were narrowed" line).
