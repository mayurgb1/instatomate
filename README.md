# Instatomate – serverless Instagram Reels poster with Telegram approval

Free, runs entirely on **GitHub Actions**. Reels come from **Google Drive**, you approve them on
**Telegram**, and they're published with the official **Instagram Graph API** (resumable Reels upload).
It doesn't use any scraping, yt-dlp, instaloader or browser automation.

> **Full Flowcharts & System Guide:** See [ARCHITECTURE.md](ARCHITECTURE.md) for detailed Yes/No flowcharts of every job, the state machine, and a "How to Change Anything" cheat sheet.  
> **Live Dashboard:** https://mayurgb1.github.io/instatomate/

```
Drive (page1/, page2/) ──queue──▶ Telegram  [✅ Post] [❌ Skip]
                                        │ tap
                         poll (every 5 min, getUpdates)
                                        ▼
        download ▶ validate (ffprobe) ▶ quota check ▶ resumable upload ▶ publish
                                        ▼
                  move to posted/ (or skipped/) ▶ "Posted ✅ <permalink>"
```

## Layout

| Path | Purpose |
|---|---|
| `config.yaml` | Posting times (Asia/Kolkata), dry-run, video limits, retry settings |
| `state.json` | Bot state (committed back by the workflows) |
| `src/queue_job.py` | Workflow **queue**: sends due reels for approval |
| `src/poll_job.py` | Workflow **poll**: handles Post/Skip taps and publishes |
| `src/refresh_token.py` | Workflow **refresh-token**: refreshes the IG tokens each month |
| `src/state.py` | State machine, idempotency, schedule slots |
| `src/drive.py`, `src/instagram.py`, `src/telegram.py`, `src/video.py` | API clients and validation |
| `scripts/commit_state.sh` | Commits `state.json` safely (rebase and retry) |
| `tests/` | Unit tests for state logic and Telegram handlers (`python -m pytest`) |

## How it works

* **queue** runs every 30 min. For each page, it checks the `times` in `config.yaml` (IST). When a slot is
  due (within `slot_grace_minutes`), it sends you the **oldest** `.mp4` in that page's folder that isn't
  already tracked, along with its caption (from the same-named `.txt` file) and a Drive link. It then records
  the reel in `state.json` as `awaiting_approval`. Each slot is used once per day.
* **poll** runs every 5 min. It reads `getUpdates` starting from the stored offset and ignores anyone who
  isn't `TELEGRAM_USER_ID`.
  * **Post**: download, validate, check `content_publishing_limit`, create a `REELS` container
    (`upload_type=resumable`), upload the bytes to `rupload.facebook.com/ig-api-upload`, poll
    `status_code` until `FINISHED`, `media_publish`, move the files to `posted/`, then send you "Posted ✅" with the permalink.
  * **Skip**: move the video and `.txt` to `skipped/`.
  * Each network step is retried 3 times with exponential backoff. If it still fails, you get the error on
    Telegram, and tapping ✅ Post again retries it.
* **Idempotency**
  * Items are keyed by Drive file ID, so a file is never queued twice.
  * A Post is only accepted from `awaiting_approval`/`failed`, so duplicate taps get "Already posted".
  * Duplicate taps in the same batch are dropped.
  * The container ID is saved *before* upload. After a crash, the bot checks the container: if it's
    `PUBLISHED`, it's finalized without re-posting. Files already in `posted/` are never published again.
  * `state.json` is saved after every update and committed even when a step fails (`if: always()`).
* **No overlapping runs**: queue and poll share the concurrency group `instatomate-state` (refresh-token doesn't touch state).
* **Dry run**: set `dry_run: true` in `config.yaml`, set the `DRY_RUN` env, or tick the box when you run the
  workflow manually. Approval messages are still sent. Tapping Post downloads and validates the reel and
  tells you it *would* publish, but nothing is posted or moved.
* **Validation** (`config.yaml → video`):
  * MP4/MOV container, H.264 (or HEVC) video, AAC audio
  * 9:16 (±0.03), width ≤ 1920
  * 3 s – 15 min, ≤ 300 MB
  * Caption ≤ 2200 characters and ≤ 30 hashtags

  Invalid files are marked `invalid` and reported to you. They're never uploaded.
* Bot commands (only from your user ID, handled on the next poll run): `/status` gives counts per status,
  `/pending` lists reels waiting for your tap, `/queue` queues the next reel for every page now, and `/help` lists these.
* Telegram rate limits (HTTP 429) are handled by waiting for the time Telegram asks for and retrying.

---

## Setup guide

### 1. Telegram bot
1. In Telegram, open **@BotFather** and send `/newbot`. Pick a name and username, then copy the **bot token**.
   This is `TELEGRAM_BOT_TOKEN`.
2. Open your new bot and press **Start** (bots can't message you until you do).
3. Get your numeric user ID: message **@userinfobot**, or open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` after sending your bot a message and read `message.from.id`.
   This is `TELEGRAM_USER_ID`.
4. Don't set a webhook on this bot. `getUpdates` doesn't work while a webhook is active
   (`/deleteWebhook` removes one).

### 2. Google service account and Drive
1. Go to https://console.cloud.google.com, create a project, then **APIs & Services → Library → Google Drive API → Enable**.
2. **IAM & Admin → Service Accounts → Create**. No roles are needed.
3. Open the service account, go to **Keys → Add key → JSON**, and download it. Paste the **entire JSON
   content** into the secret `GOOGLE_SERVICE_ACCOUNT_JSON`.
4. In Google Drive, create two folders, for example `page1` and `page2`. **Share** each folder with the
   service account email (`…@….iam.gserviceaccount.com`) as **Editor**, because it has to move files.
5. Copy each folder's ID from its URL (`drive.google.com/drive/folders/<FOLDER_ID>`) into
   `DRIVE_PAGE1_FOLDER_ID` and `DRIVE_PAGE2_FOLDER_ID`.
6. Upload reels as `my_reel.mp4`, with an optional `my_reel.txt` holding the caption and hashtags (UTF-8).
   The bot creates the `posted/` and `skipped/` subfolders itself. The oldest upload goes first.
7. Trend Radar links also go to the Drive file `favourite reels.txt` (name set in `config.yaml` ? `trends.drive_links_file`).
   Put it inside the reels folder or share it with the service account as **Editor**. New links are appended, never overwritten.

### 3. Meta developer app (Instagram API with Instagram Login)
1. Each Instagram account must be a **Professional account** (Business or Creator):
   Instagram app → Settings → Account type.
2. Go to https://developers.facebook.com/apps, then **Create app → Other → Business** (or the "Instagram" use case).
3. Add the **Instagram** product, then choose **API setup with Instagram login**.
4. Under **Permissions**, make sure these are included: `instagram_business_basic` and
   **`instagram_business_content_publish`**.
5. Under **App roles → Roles**, add each Instagram account as an **Instagram Tester**. Accept the invite in
   Instagram (Settings → Website permissions → Apps and websites → Tester invites). While the app is in
   **Development mode**, it works for accounts that have a role on the app, which is all you need for your
   own pages. You don't need App Review.

### 4. Long-lived tokens and IG IDs
1. In **Instagram → API setup with Instagram login → Generate access tokens**, click **Add account**, log
   in to each Instagram account, and **Generate token**. The token shown is a **long-lived token
   (valid for 60 days)**.
   *If you only have a short-lived token* (from your own OAuth flow), exchange it:
   ```
   curl "https://graph.instagram.com/access_token?grant_type=ig_exchange_token&client_secret=APP_SECRET&access_token=SHORT_TOKEN"
   ```
2. Get the IG user ID for each token:
   ```
   curl "https://graph.instagram.com/v21.0/me?fields=user_id,username&access_token=LONG_TOKEN"
   ```
   Use `user_id` as `IG_PAGE1_ID` / `IG_PAGE2_ID`, and the tokens as `IG_PAGE1_TOKEN` / `IG_PAGE2_TOKEN`.
3. Optional check that publishing works:
   `curl "https://graph.instagram.com/v21.0/<IG_ID>/content_publishing_limit?fields=quota_usage,config&access_token=<TOKEN>"`

### 5. GitHub repository and secrets
1. Push this project to a GitHub repo (see **Cost** below on public vs private).
2. Go to **Settings → Actions → General → Workflow permissions** and select **Read and write permissions**,
   so the workflows can commit `state.json`.
3. Go to **Settings → Secrets and variables → Actions → New repository secret** and add:

| Secret | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | from BotFather |
| `TELEGRAM_USER_ID` | your numeric ID |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | full JSON key |
| `DRIVE_PAGE1_FOLDER_ID`, `DRIVE_PAGE2_FOLDER_ID` | Drive folder IDs |
| `LINKS_FILE_ID` | Optional: Drive file ID for Trend Radar links (otherwise found by name) |
| `IG_PAGE1_ID`, `IG_PAGE1_TOKEN` | page 1 IG user ID and long-lived token |
| `IG_PAGE2_ID`, `IG_PAGE2_TOKEN` | page 2 IG user ID and long-lived token |
| `GH_PAT` | PAT used by refresh-token (see step 6) |

   Or use the gh CLI: `gh secret set IG_PAGE1_TOKEN` (it prompts for the value), or
   `gh secret set GOOGLE_SERVICE_ACCOUNT_JSON < key.json`.

### 6. Token refresh (monthly)
Instagram long-lived tokens expire after 60 days. They can be refreshed once they're at least 24 h old and
still valid. The **refresh-token** workflow runs on the 1st of each month. It calls
`GET graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token` and **overwrites the secret** with
`gh secret set` (the gh CLI is preinstalled on runners). New tokens are masked in the logs, and you get a
Telegram report.

The default `GITHUB_TOKEN` **can't write secrets**, so create a PAT:
* **Fine-grained PAT** (recommended): GitHub → Settings → Developer settings → Fine-grained tokens. Allow
  only this repository, with **Repository permissions → Secrets: Read and write**. Save it as the `GH_PAT`
  secret and put a reminder in your calendar for when it expires.
* Or a classic PAT with the `repo` scope.

Run it once manually (**Actions → refresh-token → Run workflow**) to confirm it works.

### 7. Configure and test
1. Edit the `times` in `config.yaml`. Quote them, and use `:00`/`:30` because queue runs every 30 min.
2. First run: set `dry_run: true`, then go to **Actions → queue → Run workflow** and tick **force**.
   You should get one Telegram message per page. Tap ✅ Post, then wait for **poll** (or run it manually).
   You should get "DRY RUN … would be published".
3. Set `dry_run: false` and you're live.

Local run (PowerShell): set the env vars, then `python -m src.queue_job --force` / `python -m src.poll_job`.
`ffprobe` (ffmpeg) is needed for validation. Run the tests with `python -m pytest -q`.

---

## Trend Radar (workflow `trends`, daily 08:00 IST)

`src/trends.py` finds and ranks trending reels in your niche using **official, read-only** endpoints. It is
analysis only: it never downloads or reposts other creators' videos.

* **Hashtags:** `ig_hashtag_search` → `top_media` / `recent_media`. It starts from `trends.seed_hashtags`, then
  **auto-discovers** co-occurring hashtags and rotates them while staying within Instagram's
  30-unique-hashtags-per-7-days limit.
* **Competitors (optional):** `business_discovery` on the usernames in `trends.competitors`. Scores are
  normalised by follower count.
* **Ranking:** combines engagement velocity `(likes + 4×comments) / (age_hours + 2)^1.2`,
  **comment-debate rate** (`comments / likes %`), and **breakout outlier multiplier** (`score / account median`),
  so true viral hooks rise above baseline posts.
* **AI Viral Playbook (free Gemini 2.5 Flash + Google Search):** extracts why #1 is winning, 3 fill-in-the-blank
  hook formulas, Instagram Search SEO keywords, and the top 5 clean niche hashtags (generic spam tags like
  `#fyp`, `#viral`, `#reels` are stripped automatically).
* **Output:**
  * A Telegram report (also runnable on demand with `/trends`).
  * `trends.json`, committed to the repo.
  * Winning hooks, SEO keywords, and clean hashtags are fed directly into AI captions (`use_in_captions`),
    and every Telegram approval card has a **🔄 Rewrite Caption** button that cycles through 4 viral angles
    (`debate`, `dm_share`, `curiosity`, `pov`).
* **Permissions:**
  * Hashtag search needs the **Instagram Public Content Access** feature, which requires Meta **App Review**
    (Business Verification + screencast).
  * `business_discovery` needs a token that also has `instagram_manage_insights`, `pages_show_list` and
    `pages_read_engagement`.

## Cost and limits

> **Actions minutes:** a 5-minute poll is about 288 runs a day. GitHub bills each job rounded **up to 1 minute**,
> which comes to about 8,600 min/month. That's **free and unlimited in a public repo**, but well over the
> 2,000 free min/month of a private repo.
> * **Public repo** (recommended): secrets stay encrypted. Only `state.json` (file names and Drive IDs) is visible.
> * **Private repo:** change the poll cron to `*/30 * * * *` and queue to hourly (about 1,450 + 720 min), and accept slower reactions.

* GitHub cron is best-effort. Runs are often delayed 5–15 min, and pending runs in the same concurrency
  group can be replaced by newer ones. Due slots are kept for `slot_grace_minutes`, so a delayed queue
  run still picks them up.
* GitHub disables scheduled workflows after **60 days with no repo activity**. The state commits count as
  activity, but check the Actions tab now and then.
* Instagram allows up to the `quota_total` returned by `content_publishing_limit` (currently 100 API posts
  per 24 h). If the quota is hit, the item goes back to `awaiting_approval` and you're told to retry later.
* Telegram keeps unread updates for 24 h. Taps older than that, made while poll wasn't running, are lost,
  but the item stays `awaiting_approval`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `code=190` | Token expired or invalid. Regenerate it in the Meta dashboard and update the secret |
| `code=10` / `200` | Missing `instagram_business_content_publish`, or the account isn't a tester |
| Drive `404 File not found` | Folder isn't shared with the service account email |
| No Telegram messages | You didn't press Start on the bot, or `TELEGRAM_USER_ID` is wrong |
| `getUpdates` conflict | A webhook is set. Call `deleteWebhook` |
| Push of `state.json` fails | Enable **Read and write** workflow permissions |
| Video marked invalid | Re-encode: `ffmpeg -i in.mp4 -c:v libx264 -profile:v high -pix_fmt yuv420p -vf "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2" -c:a aac -b:a 128k -movflags +faststart out.mp4` |
