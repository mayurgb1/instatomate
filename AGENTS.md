# Workspace Agent Rules — Instatomate

## Mandatory Skill for Every `@jersey_unfolded` (`page2`) Script & Reel Package
- Whenever writing, editing, scoring, or generating **any** script, voiceover, top strips, image prompts, caption, or first comment for `@jersey_unfolded` (`page2`), you **MUST** load and follow [`.agents/skills/jersey-reel/SKILL.md`](.agents/skills/jersey-reel/SKILL.md) (`jersey-reel` skill) strictly as written:
  1. **Fact-verify first** via web search (every date, number, place, score, and family detail — never invent hardship or quotes).
  2. **1. SCRIPT (Roman Hinglish):** Strictly `75–88` words (`~24–28s`), natural spoken Hindi storytelling sentences (`6–12` words each — NEVER robotic 2–3 word telegram bullets and NEVER dry Wikipedia scoreboard stats). Open with a concrete childhood wound or tangible family/personal sacrifice object, build through one visceral unseen human struggle/refusal-to-quit moment, hide name/nickname/jersey number until `~80%` (`"Naam — [Full Name]!"`), and end on a specific **opening-callback payoff line** that directly echoes the object/wound from line 1 (never generic motivational quotes or like/share/follow in audio).
  3. **2. VOICEOVER:** Exact same lines in clean Devanagari only — ZERO `[acting tags]` and ZERO English instructions.
  4. **3. TOP STRIPS:** 10 scenes, UPPERCASE, `<= 32` chars, concrete documentary stamps, zero name spoiler before reveal, final strip = relational share nudge (e.g. `"HAAR NA MAANNE WALE KO BHEJO"`).
  5. **4. IMAGE PROMPTS:** Scenes 1–4 as Grid 1 (`2x2`), Scenes 5–8 as Grid 2 (`2x2`), Scenes 9–10 as solo hero reveal prompts — embedding the exact `jersey-reel` style block verbatim in every prompt.
  6. **5. CAPTION:** Two short human lines (no SEO filler, max 1 emoji), blank line + `"Yeh us [dost/papa/maa/behen] ko bhejo jo... ❤️"` + `"Kal [Next Hero] ki asli kahani — follow kar lo 👇"`, blank line + **exactly 5 hashtags** (`#PlayerName #TeamIndia #CricketStory #OriginStory #1EmotionTag`).
  7. **6. FIRST COMMENT:** One personal question about the viewer's own parents, friends, or struggle.
- Never disturb `page1` (`@stickman.dimension`).

## Mandatory Solo-HD Visual & Render Standard for `@jersey_unfolded` (`page2`)
- **Artwork (NO blurry `2x2` grid quadrants in final videos!):** Generate all 10 panels (`p0–p9`) as **standalone native 9:16 images (`756×1344`, `4.5×` more pixels than a `348×636` grid slice)** sequentially (`1` call at a time to avoid `503` spikes, `mode="single"` in `tools/puppet_reel/gen_grids_wf.py`), saved as **lossless `1080×1920` PNGs (`p0.png..p9.png`)**.
  - Embed the exact `jersey-reel` watercolor cardstock style block in every prompt, keep the **top `24–26%` clean open sky/backdrop** above heads/props so top strips never overlap, avoid decorative theater curtains/arch frames on story panels (`p0–p7`), and **omit literal celebrity proper names** inside `image-generator` prompts (describe exact real facial features/age/hair/facial hair instead to avoid empty-response drops).
- **Motion & Sharpness (`tools/puppet_reel/slice_render_send.py`):** Keep the rock-steady cinema ease-out push-in (`~4.2%`, single `LANCZOS` pass, lossless PNG inputs, `cas=0.38`, `CRF 15` `10M` maxrate) — **OFF by default:** `_articulate_marionette_foreground` horizontal pixel warp, sub-beat jump-cuts/tilt/shake, automatic Scene 4 split-screen, and unrequested chalkboard scorecards.
- **Mandatory QA Gate:** Watch AND listen to the complete rendered MP4 end-to-end before delivering or uploading (confirming sharp linework, zero weird motion, zero TTS glitches, zero head overlap, and clean karaoke word sync).
- **Output Destination:** Only send to Telegram or upload to Google Drive when requested; honor user requests to keep previews in chat.
