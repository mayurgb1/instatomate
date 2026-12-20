# Instatomate – Complete System Guide & Flowcharts

Anyone can read this document to understand **every job, schedule, Yes/No decision, file, and setting** in Instatomate — and safely change anything.

---

## 1. All Jobs & Schedules (GitHub Actions)

| Workflow | File | Runs When (IST) | Concurrency Group | Commits Back | What It Does |
|---|---|---|---|---|---|
| **trends** | `.github/workflows/trends.yml` | Daily **08:00 AM** (`30 2 * * *` UTC) | `instatomate-state` | `trends.json` | Scans 20+ animation accounts, scores viral breakouts, builds AI Viral Playbook, sends Telegram report |
| **queue** | `.github/workflows/queue.yml` | Every **30 min** (`0,30 * * * *`) | `instatomate-state` | `state.json` | Checks if a `config.yaml` slot is due, picks oldest unposted Drive video, generates AI caption, sends Telegram approval card |
| **poll** | `.github/workflows/poll.yml` | Every **5 min** (`*/5 * * * *`) | `instatomate-state` | `state.json`, `posted.txt` | Listens ~4 min for Telegram button taps (`Post` / `Skip` / `Rewrite`) and slash commands; validates, transcodes, publishes |
| **refresh-token** | `.github/workflows/refresh-token.yml` | 1st of month **09:00 AM** (`30 3 1 * *` UTC) | `instatomate-refresh` | *(updates GitHub secrets)* | Refreshes 60-day IG Login tokens (not needed if using never-expiring System User tokens) |
| **tests** | `.github/workflows/tests.yml` | On push / PR | *(none)* | *(none)* | Runs all 42 `pytest` unit tests |

> **Why `instatomate-state` concurrency group?**
> `trends`, `queue`, and `poll` share one lock (`cancel-in-progress: false`), so two runs **never** overwrite `state.json` at the same time or double-post a video.

---

## 2. High-Level System Map

```mermaid
flowchart LR
    GDrive["Google Drive\n(StickMan Reels folder)"]
    IG["Instagram Graph API\ngraph.facebook.com + rupload"]
    Gem["Gemini 3.5 Flash-Lite\n(Free Tier AI)"]
    TG["Telegram Bot\n(@griffinstabot)"]
    GHA["GitHub Actions\n(Cloud Runner - 24/7)"]
    Repo["GitHub Repo Files\nconfig.yaml, state.json,\nposted.txt, trends.json"]
    Dash["GitHub Pages Dashboard\nmayurgb1.github.io/instatomate"]

    GDrive <-->|"Read, download, move/delete"| GHA
    IG <-->|"Publish Reels, quota, trends"| GHA
    Gem <-->|"Captions, viral playbook"| GHA
    GHA <-->|"Approval cards, taps, reports"| TG
    GHA <-->|"Commit state & logs"| Repo
    Repo -->|"Live JSON + Actions API"| Dash
    Dash -->|"Optional PAT: edit times / trigger"| Repo
```

---

## 3. Flowchart 1: `trends.yml` (Daily 08:00 AM IST)

```mermaid
flowchart TD
    TStart["Start: trends.yml\n(08:00 AM IST or /trends)"] --> TLoad["Load config.yaml + trends.json"]
    TLoad --> THash{"Hashtag search\npaused?"}
    THash -->|"No"| THCall["Query seed + discovered hashtags\n(max 30 unique per 7 days)"]
    THCall --> THApp{"Meta App Review\nrequired error?"}
    THApp -->|"Yes"| TPause["Pause hashtags for 7 days\n(keep running competitor radar)"]
    THApp -->|"No"| TComp
    THash -->|"Yes"| TComp

    TPause --> TComp["Check weekly AI account discovery"]
    TComp --> TAiDue{"GEMINI_API_KEY set AND\n>7 days since last scan?"}
    TAiDue -->|"Yes"| TAiFind["Ask Gemini for 25 rising\nanimation usernames"]
    TAiDue -->|"No"| TScan
    TAiFind --> TScan["Scan up to 24 accounts via\nInstagram business_discovery"]

    TScan --> TValid{"Valid Business or\nCreator account?"}
    TValid -->|"No (code 110)"| TBad["Add to bad_competitors\n(never check again)"]
    TValid -->|"Yes"| TScore["Score Reels: velocity +\n4x comment weight +\nbreakout multiplier"]
    TBad --> TNext
    TScore --> TNext["Collect @mentions as new\ndiscovered_competitors"]

    TNext --> TClean["Strip spam tags (#fyp, #viral, #reels)\nKeep cross-account clean tags"]
    TClean --> TPb{"GEMINI_API_KEY set\nand reels found?"}
    TPb -->|"Yes"| TGenPb["Build AI Viral Playbook:\nWhy #1 wins, 3 hook formulas,\nSEO keywords, top 5 tags"]
    TPb -->|"No"| TSave
    TGenPb --> TSave["Save trends.json\nCommit back to GitHub"]
    TSave --> TSend["Send Telegram Trend Radar report"]
```

---

## 4. Flowchart 2: `queue.yml` (Every 30 Minutes)

```mermaid
flowchart TD
    QStart["Start: queue.yml\n(Every 30 min or --force / /queue)"] --> QPage["For each page in config.yaml"]
    QPage --> QForce{"--force flag\nset?"}
    QForce -->|"Yes"| QList
    QForce -->|"No"| QDue{"Any time slot in config.yaml\ndue within 90-min grace?"}
    QDue -->|"Missed (>90m old)"| QDrop["Mark slot done (drop missed slot)"]
    QDrop --> QEnd
    QDue -->|"None due"| QEnd["Save state.json and exit"]
    QDue -->|"Yes"| QList["List .mp4 videos in Drive folder\n(oldest upload first)"]

    QList --> QFilter["Filter out videos whose ID or filename\nis already in state.json OR posted.txt"]
    QFilter --> QEmpty{"Any pending\nvideo left?"}
    QEmpty -->|"No"| QNoVid["Send Telegram:\nNo pending reels left in Drive"]
    QNoVid --> QMarkSlot
    QEmpty -->|"Yes"| QPick["Pick oldest pending .mp4"]

    QPick --> QTxt{"Same-named .txt\ncaption in Drive?"}
    QTxt -->|"Yes"| QUseTxt["Read caption from .txt file"]
    QTxt -->|"No"| QGem{"GEMINI_API_KEY\nset?"}
    QGem -->|"Yes"| QAiCap["Download video -> Gemini watches it\n+ injects trends.json hooks & SEO tags\n-> writes 2026 SEO caption (max 5 tags)"]
    QGem -->|"No"| QNoCap["Caption = (no caption file)"]

    QUseTxt --> QSend
    QAiCap --> QSend
    QNoCap --> QSend["Send Telegram approval card\nButtons: Post | Skip | Rewrite Caption"]
    QSend --> QState["Save item in state.json as\nawaiting_approval"]
    QState --> QMarkSlot["Mark time slot done for today\nCommit state.json to GitHub"]
```

---

## 5. Flowchart 3: `poll.yml` (Every 5 Min, Listens ~4 Min)

### 5A. Incoming Telegram Router

```mermaid
flowchart TD
    PStart["Start: poll.yml\n(Runs every 5m, long-polls 240s)"] --> PGet["Telegram getUpdates\nfrom stored offset"]
    PGet --> PAdv["Advance telegram_offset immediately\n(bad update never blocks queue)"]
    PAdv --> PAuth{"Sender ID ==\nTELEGRAM_USER_ID?"}
    PAuth -->|"No"| PIgn["Ignore stranger (log warning)"]
    PAuth -->|"Yes"| PType{"Message or\nButton Tap?"}

    PType -->|"Message"| PCmd{"Which slash\ncommand?"}
    PCmd -->|"/status"| RStat["Reply counts per status"]
    PCmd -->|"/pending"| RPend["Reply list of awaiting/failed reels"]
    PCmd -->|"/queue"| RQueue["Run queue_one for all pages now"]
    PCmd -->|"/trends"| RTrends["Run Trend Radar now"]
    PCmd -->|"/help or /start"| RHelp["Reply command list"]

    PType -->|"Button Tap"| PDup{"Duplicate tap or\nalready terminal?"}
    PDup -->|"Yes"| PAlready["Answer toast: Already handled/posted"]
    PDup -->|"No"| PAct{"Which button?"}

    PAct -->|"Skip"| BSkip["Go to 5B: Skip Flow"]
    PAct -->|"Rewrite Caption"| BRew["Go to 5C: Rewrite Flow"]
    PAct -->|"Post"| BPost["Go to 5D: Publish Flow"]
```

### 5B. Skip Flow & 5C. Rewrite Caption Flow

```mermaid
flowchart TD
    subgraph SkipFlow["5B. Skip Flow"]
        S1["Delete file in Drive"] --> S2{"Delete allowed?\n(403 on personal Drive)"}
        S2 -->|"Yes"| S4
        S2 -->|"No (403)"| S3["Move file + .txt to skipped/ folder"]
        S3 --> S4["Mark skipped in state.json\nAppend line ending with (skipped) to posted.txt"]
        S4 --> S5["Edit Telegram card: Skipped"]
    end

    subgraph RewriteFlow["5C. Rewrite Caption Flow"]
        R1{"GEMINI_API_KEY\nset?"} -->|"No"| RNo["Toast: Add GEMINI_API_KEY first"]
        R1 -->|"Yes"| R2["Pick next viral angle:\ndebate -> dm_share -> curiosity -> pov"]
        R2 --> R3["Download video -> Gemini writes\nnew caption (keeps any creator credit)"]
        R3 --> R4["Save new caption to state.json\nEdit Telegram card in place (keep buttons)"]
    end
```

### 5D. Publish Flow (When You Tap `✅ Post`)

```mermaid
flowchart TD
    A0["Mark item status = publishing\nSave state.json"] --> A1{"Saved container_id\nalready PUBLISHED?"}
    A1 -->|"Yes (crash recovery)"| Finalize
    A1 -->|"No"| A2{"File already inside\nDrive posted/ folder?"}
    A2 -->|"Yes (idempotency guard)"| Finalize
    A2 -->|"No"| A3["Download video from Drive\nValidate caption (<=2200 chars, <=30 tags)"]

    A3 --> A4["Run ffprobe validation:\nMP4/MOV, H.264/HEVC, AAC, 9:16,\n3s-15min, <=300 MB"]
    A4 --> A5{"Video valid?"}
    A5 -->|"No"| A6{"auto_transcode\ntrue in config?"}
    A6 -->|"Yes"| A7["Run ffmpeg superfast:\nconvert to H.264/AAC 9:16 +faststart\nRe-run ffprobe"]
    A6 -->|"No"| AInv
    A7 --> A8{"Valid now?"}
    A8 -->|"No"| AInv["Mark invalid in state.json\nNotify error on Telegram"]
    A8 -->|"Yes"| ADry
    A5 -->|"Yes"| ADry

    ADry{"dry_run\nenabled?"} -->|"Yes"| ADryDone["Mark dry_run_ok\nNotify Telegram (nothing posted)"]
    ADry -->|"No"| AQuota["GET content_publishing_limit\n(check 24h IG quota)"]
    AQuota --> AQOk{"Quota used < total?"}
    AQOk -->|"No"| AQWait["Reset to awaiting_approval\nNotify Telegram: try again later"]
    AQOk -->|"Yes"| AUp["Retry up to 3x with backoff:\n1. POST /media (resumable)\n2. Save container_id + wait 5s\n3. Upload bytes to rupload.facebook.com\n4. Poll status_code until FINISHED"]

    AUp --> AUpOk{"Succeeded within\n3 attempts?"}
    AUpOk -->|"No"| AFail["Mark failed in state.json\nNotify error on Telegram\n(tap Post again to retry)"]
    AUpOk -->|"Yes"| APub["POST /media_publish (up to 3x)\nChecks PUBLISHED on network error"]

    APub --> Finalize["Mark posted in state.json\nFetch Instagram permalink"]
    Finalize --> Clean["Try Drive delete -> if 403,\nmove video + .txt to posted/"]
    Clean --> Log["Append line ending with (posted)\nto posted.txt"]
    Log --> Done["Edit card + send Telegram:\nPosted + permalink\nCommit state.json & posted.txt"]
```

---

## 6. Reel Status Lifecycle (`state.json`)

```mermaid
stateDiagram-v2
    [*] --> awaiting_approval: queue sends Telegram card
    awaiting_approval --> awaiting_approval: tap Rewrite Caption
    awaiting_approval --> skipped: tap Skip
    awaiting_approval --> publishing: tap Post
    publishing --> posted: Instagram publish succeeded
    publishing --> dry_run_ok: dry_run is true
    publishing --> awaiting_approval: 24h IG quota reached
    publishing --> invalid: failed ffprobe & transcode
    publishing --> failed: failed after 3 retries
    failed --> publishing: tap Post again to retry
    failed --> skipped: tap Skip
    dry_run_ok --> publishing: tap Post when live
```

---

## 7. File Map (Where Everything Lives)

| File / Folder | Purpose | Committed to Git? |
|---|---|---|
| `config.yaml` | Posting times (IST), dry-run, auto-transcode, AI model, Trend Radar accounts | Yes (no secrets) |
| `state.json` | Live item states, Telegram update offset, completed daily slots | Yes (auto-updated) |
| `posted.txt` | Human-readable deduplication log ending in `(posted)` or `(skipped)` | Yes (auto-updated) |
| `trends.json` | Latest ranked reels, competitor scores, AI Viral Playbook, top hashtags | Yes (auto-updated) |
| `docs/index.html` | Free GitHub Pages web dashboard (`https://mayurgb1.github.io/instatomate/`) | Yes |
| `src/queue_job.py` | Selects next Drive reel, calls AI captioner, sends Telegram card | Yes |
| `src/poll_job.py` | Handles Telegram commands & button taps, validates, transcodes, publishes | Yes |
| `src/trends.py` | Trend Radar (competitors, hashtags, breakout scoring, AI playbook) | Yes |
| `src/caption.py` | 2026 Instagram SEO caption & hashtag writer + 4 rewrite angles | Yes |
| `src/drive.py`, `src/instagram.py`, `src/telegram.py`, `src/video.py` | Official API clients & `ffprobe`/`ffmpeg` wrapper | Yes |
| `.env`, `service_account.json` | Local secrets on your PC only | **NEVER** (`.gitignore`) |

---

## 8. "How to Change Anything" Cheat Sheet

| What You Want to Change | How to Do It |
|---|---|
| **Change posting times (IST)** | Use the [Web Dashboard](https://mayurgb1.github.io/instatomate/) → *Schedule & Settings* → **Save**, OR edit `pages.page1.times` in `config.yaml` (use quoted `:00` or `:30` times like `["09:00", "13:00", "18:00", "21:30"]`) and push |
| **Turn Dry Run on/off** | Dashboard checkbox OR `dry_run: true/false` in `config.yaml` |
| **Turn video auto-conversion on/off** | Dashboard checkbox OR `auto_transcode: true/false` in `config.yaml` |
| **Add Page 2** | 1) Uncomment `page2:` in `config.yaml` and push. 2) Add GitHub Secrets `DRIVE_PAGE2_FOLDER_ID`, `IG_PAGE2_ID`, `IG_PAGE2_TOKEN` |
| **Change Gemini AI model** | Edit `caption_model:` in `config.yaml` (currently `gemini-3.5-flash-lite`) |
| **Add or remove Trend Radar accounts** | Edit `trends.competitors:` in `config.yaml` |
| **Re-post a skipped video** | Move it out of `skipped/` back to the main Drive folder, delete its line from `posted.txt`, and delete its entry from `state.json` |
| **Trigger a job immediately** | Dashboard buttons (**Run Trends / Queue Now / Poll Now**), OR Telegram commands (`/trends`, `/queue`, `/status`, `/pending`), OR GitHub → Actions → Run workflow |
| **Rotate any secret key** | GitHub repo → **Settings → Secrets and variables → Actions** → click the secret → **Update** (or `.\scripts\push_secrets.ps1 -Repo mayurgb1/instatomate`) |
