# YouTube Trending Analyzer

A local web app that finds which kinds of YouTube channels are trending (by language), works out their content formula, and writes a master prompt you can reuse to make similar, original videos.

## Quick start (Windows)

1. Install Python 3.10+ from https://www.python.org/downloads/ and tick **Add python.exe to PATH**.
2. Double-click **`run.bat`**. The first run creates a virtual environment and installs everything.
3. The app opens at http://localhost:8501. Paste your keys into the sidebar.

To avoid pasting the keys every time, create `keys.bat` next to `run.bat` (it's git-ignored):

```bat
set YOUTUBE_API_KEY=AIza...
set ANTHROPIC_API_KEY=sk-ant-...
```

On Mac/Linux, or to run it by hand: `pip install -r requirements.txt` then `streamlit run app.py`.

| Key | Needed for | Get it |
|---|---|---|
| `YOUTUBE_API_KEY` | everything | Google Cloud Console → enable **YouTube Data API v3** → Credentials → API key |
| `ANTHROPIC_API_KEY` | optional: style labels, language checks, comment insights, image analysis, AI master prompt, refinement chat | https://console.anthropic.com |

Without an Anthropic key the app still works. It skips the Claude features and builds a simpler template prompt from the numbers.

## The seven tabs

**① Trending by language.** Pulls YouTube's trending chart for the regions you pick.
- Claude labels each channel by its real format (e.g. "faceless AI horror Shorts") instead of YouTube's broad category.
- Claude also checks each video's language, telling Hindi from Marathi and catching Hinglish.
- "Hide TV / film / music labels" leaves only channels a newcomer could realistically copy.
- **Exclude categories** (Music, Film & Animation and Gaming by default) and a **minimum views/hour** filter cut out the noise.
- Each run is saved as a daily snapshot. After two or more days, **Trends over time** charts which formats are rising or fading.

**② 🤖 AI video finder.** YouTube's trending chart is dominated by trailers, music videos and big gamers, so AI channels rarely show up there. This tab searches recent uploads with AI-video keyword packs (AI stories, Hindi AI kahani, AI animals/babies Shorts, AI history/what-if, AI horror, AI kids cartoons, AI music, Sora/Veo/Kling), plus your own keywords, and ranks results by **views per hour**.
- Each video is judged AI or not using YouTube's "altered or synthetic content" disclosure and AI terms in the metadata. Optionally, Claude also looks at the thumbnail and gives a verdict, a reason, and the video's niche.
- Results are grouped into **AI niches ranked by median VPH**, so you can see which type of AI video is working right now.
- Each keyword costs 100 quota units per page, and results are cached for 6 hours.
- **Exclude categories** excludes only Gaming by default. AI animation is often filed under Film & Animation and AI songs under Music, so excluding those would hide real AI videos.

**③ Breakout finder.** Finds recent videos from small channels that got far more views than their subscriber count would predict. These are the most copyable formats. Each search page costs 100 quota units.
- **Min views** plus **Max channel subscribers** (e.g. 500,000 views and 10,000 subs) shows small channels that are blowing up.
- **Exclude categories** (Music, Film & Animation and Gaming by default) drops trailers, music videos and gaming clips.
- **Luck?** checks the channel's other recent videos (~3 units). It tells you whether the format keeps working or the hit was a one-off.

**④ Analyse channels.** Enter one channel, or several to blend them into one shared formula. It reports:
- upload rhythm (in your time zone)
- Shorts vs long-form mix and typical lengths
- how the titles of the top 25% of videos differ from the rest
- tags and chapter sequences
- transcripts of the best videos
- what viewers ask for in the comments

**⑤ Master prompt.**
- Add screenshots, and optionally a reference video file. The app finds shot cuts, measures pacing (cuts per minute, hook vs body) and extracts keyframes. Only use videos you're allowed to use; the app never downloads from YouTube.
- Fill in your brief, then generate. Claude returns a beat sheet, packaging rules, a style guide, the **MASTER PROMPT**, topic ideas based on audience comments, and **tool packs** for the tools you list (Midjourney, Leonardo, ElevenLabs, CapCut, Canva, Runway, HeyGen, InVideo…).
- Use **Refine** to make changes by chatting ("make the hook shorter", "adapt for Shorts").

**⑥ History.** Every analysis, master prompt, search, niche report, idea list and script is saved in `data/ytrend.db`. You can reload or delete any of them.

**⑦ 🔬 Niche → ideas → script.** A vidIQ-style workflow in five steps, plus a **🔥 Trending keywords** view:
- **🔥 Trending keywords.** Scans the most-viewed uploads of the last few days, for a region, language and format such as Shorts. Optionally it narrows to your topics and skips excluded categories (Music, Film & Animation and Gaming by default). It then ranks the **hashtags, tags and title phrases** that several fast-growing channels share, weighted by views/hour. Run it again on a later day and each keyword is marked 🆕 new, 📈 rising, 📉 cooling or ➡️ steady. You can send picked keywords straight to step 2 (score them) or step 3 (video ideas). Each topic costs ~100 units per page.
1. **Compare niches.** For each niche you get demand, competition, opportunity (0–10), median views/hour, **small-channel wins** with their thumbnails and titles, and an **RPM estimate**. Excluded categories are skipped, like elsewhere. Claude can explain the title and thumbnail patterns. Costs ~102 units per niche.
2. **Keywords.** Grows a seed keyword into the phrases people actually type, using free YouTube search suggestions. Then it scores the ones you pick on demand vs competition (~102 units each).
3. **Video ideas.** Runs your research prompt (`ytrend/prompts.py`), fed with the real YouTube numbers from step 2. Claude can search the web for sources.
4. **Script.** Runs your storytelling script prompt: hook, countdown 7→1, big reveal, routine, ending. Long video (14–16 min), or a ~60 s / ~30 s Short. You can set the narration language, and optionally match the pacing of the channel analysed in ④.
5. **Goal & channel setup.** Turns an income goal into the views needed at your RPM, and shows the YouTube Partner Program rules. Also gives a setup checklist and ready-to-paste channel keywords.

Demand, competition and RPM are **estimates** from public YouTube data. Paid tools like vidIQ use their own private data, so their numbers will differ. Web research needs web search enabled for your Anthropic API account; if it isn't, the script is written without it and the output says so. Edit `ytrend/prompts.py` to change the idea and script prompts.

The master prompt copies the reference channel's structure and packaging only. It is written to produce original videos and does not reuse scripts, branding or titles.

## Quota and caching

The YouTube API gives 10,000 units a day by default. The sidebar shows how much you've used today.

| Action | Cost |
|---|---|
| Trending fetch | ~1 unit per 50 videos |
| Channel analysis | ~3–6 units |
| Breakout search | 100 units per page |
| Niche comparison / keyword score | ~102 units each |
| Keyword suggestions | free (no quota) |
| Trending keywords | ~100 units per topic per page |

Responses are cached locally (trending for 1 hour, most other data for 6 hours), so repeat lookups cost nothing. Transcripts come from `youtube-transcript-api` and use no quota.

## Project layout

```
app.py                   Streamlit UI (7 tabs)
run.bat                  Windows one-click launcher
ytrend/youtube.py        YouTube Data API client (cache + quota tracking)
ytrend/trending.py       trending, breakout finder, trends over time
ytrend/ai_finder.py      AI-generated video discovery, ranked by views/hour
ytrend/channel.py        channel analysis, comments, multi-channel blend
ytrend/frames.py         local video shot/keyframe analysis (OpenCV)
ytrend/research.py       niche comparison, keyword suggestions/scores, RPM, goal, consistency
ytrend/ideas.py          keyword -> video ideas -> script (Claude + web search)
ytrend/prompts.py        the idea and script prompt templates (edit freely)
ytrend/ai.py             Claude: style labels, language, comment insights, web research
ytrend/master_prompt.py  master prompt, tool packs, refinement, offline template
ytrend/storage.py        SQLite cache, quota log, snapshots, history
ytrend/utils.py          durations, language detection, time zones
tests/                   offline tests with a fake YouTube API (pytest)
```
