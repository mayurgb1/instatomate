"""Generic 1-command channel onboarding tool for Instatomate.

Adds or enables any new Instagram channel (`page2`, `page3`, ...) without editing code or
creating 3 new GitHub Secrets every time — all credentials pack cleanly into CHANNELS_SECRETS_JSON.

Usage (flags or interactive prompts):
    python scripts/add_channel.py --key page2 --name "Jersey Unfolded" \
      --folder "https://drive.google.com/drive/folders/..." \
      --token "<META_SYSTEM_USER_TOKEN>" --ig-id "<OPTIONAL_AUTO_DETECTED>" \
      --quota 2 --times "13:00,21:00" --language Hinglish \
      --niche "Hindi paper-cutout cricket origin stories" \
      --hashtags "indiancricket,cricketstories,teamindia"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import requests
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def extract_drive_folder_id(raw: str) -> str:
    """Extract Google Drive folder ID from either a full Drive URL or a raw ID string."""
    s = (raw or "").strip()
    m = re.search(r"/folders/([A-Za-z0-9_-]{10,})", s)
    if m:
        return m.group(1)
    m2 = re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", s)
    if m2:
        return m2.group(1)
    return s.split("?")[0].rstrip("/")


def merge_channel_secret(existing_json: str, key: str, ig_id: str, token: str, folder_id: str) -> str:
    """Merge a page's credentials into the CHANNELS_SECRETS_JSON object (returns compact JSON)."""
    data: dict = {}
    if (existing_json or "").strip():
        parsed = json.loads(existing_json)
        if not isinstance(parsed, dict):
            raise ValueError("CHANNELS_SECRETS_JSON must be a JSON object")
        data = parsed
    entry = dict(data.get(key) or {})
    if ig_id:
        entry["ig_id"] = ig_id.strip()
    if token:
        entry["token"] = token.strip()
    if folder_id:
        entry["folder_id"] = folder_id.strip()
    data[key] = entry
    return json.dumps(data, separators=(",", ":"))


def discover_ig_accounts(token: str, graph_host: str = "https://graph.facebook.com",
                         graph_version: str = "v21.0") -> list[dict]:
    """Auto-discover linked Instagram Business accounts accessible with a System User token."""
    url = f"{graph_host.rstrip('/')}/{graph_version}/me/accounts"
    r = requests.get(
        url,
        params={"fields": "name,instagram_business_account{id,username}", "access_token": token, "limit": 50},
        timeout=20,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"Meta /me/accounts failed (HTTP {r.status_code}): {r.text[:200]}")
    out: list[dict] = []
    for pg in r.json().get("data") or []:
        iba = pg.get("instagram_business_account")
        if iba and iba.get("id"):
            out.append({
                "ig_id": str(iba["id"]),
                "username": iba.get("username", ""),
                "fb_page": pg.get("name", ""),
            })
    return out


def _read_env_file(path: Path) -> dict[str, str]:
    vals: dict[str, str] = {}
    if not path.exists():
        return vals
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip().lstrip("\ufeff")
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals


def _upsert_env_var(path: Path, var_name: str, value: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    replaced = False
    new_lines = []
    for line in lines:
        if re.match(rf"^\s*{re.escape(var_name)}\s*=", line):
            new_lines.append(f"{var_name}={value}")
            replaced = True
        else:
            new_lines.append(line)
    if not replaced:
        new_lines.append(f"{var_name}={value}")
    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def _update_config_yaml(cfg_path: Path, key: str, page_spec: dict) -> None:
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    pages = raw.setdefault("pages", {})
    existing = dict(pages.get(key) or {})
    existing.update(page_spec)
    pages[key] = existing
    cfg_path.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")


def _verify_drive(sa_info: dict, folder_id: str) -> str:
    from src.drive import DriveClient
    drive = DriveClient(sa_info)
    meta = drive.svc.files().get(fileId=folder_id, fields="id,name,mimeType", supportsAllDrives=True).execute()
    return meta.get("name", folder_id)


def _verify_ig(ig_id: str, token: str, graph_host: str, graph_version: str) -> tuple[str, int]:
    url = f"{graph_host.rstrip('/')}/{graph_version}/{ig_id}"
    r = requests.get(
        url,
        params={"fields": "username,followers_count", "access_token": token},
        timeout=20,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"Meta IG check failed (HTTP {r.status_code}): {r.text[:200]}")
    d = r.json()
    return d.get("username", ig_id), int(d.get("followers_count") or 0)


def _load_sa_info(env_vals: dict[str, str]) -> dict | None:
    raw = env_vals.get("GOOGLE_SERVICE_ACCOUNT_JSON") or os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    if raw.strip():
        return json.loads(raw)
    sa_file = env_vals.get("GOOGLE_SERVICE_ACCOUNT_FILE") or "service_account.json"
    p = REPO_ROOT / sa_file
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Add or enable a channel in Instatomate.")
    ap.add_argument("--key", default="", help="Page key (e.g. page2, page3)")
    ap.add_argument("--name", default="", help="Display name (e.g. 'Jersey Unfolded')")
    ap.add_argument("--folder", default="", help="Google Drive folder URL or ID")
    ap.add_argument("--token", default="", help="Meta System User / IG long-lived access token")
    ap.add_argument("--ig-id", default="", help="Instagram Business ID (auto-detected if omitted)")
    ap.add_argument("--quota", type=int, default=2, help="Daily post quota (default 2 for Week 1 warm-up)")
    ap.add_argument("--times", default="13:00,21:00", help="Comma-separated HH:MM IST slots")
    ap.add_argument("--niche", default="", help="Channel niche description for AI captions")
    ap.add_argument("--language", default="Hinglish", help="Caption language (e.g. English, Hinglish, Hindi)")
    ap.add_argument("--cta", default="", help="Preferred CTA style for captions")
    ap.add_argument("--hashtags", default="", help="Comma-separated seed hashtags")
    ap.add_argument("--voice", default="Charon", help="Gemini TTS voice name for Puppet Reel Factory")
    ap.add_argument("--use-trends", action="store_true", help="Opt this page into Trend Radar context")
    ap.add_argument("--repo", default="mayurgb1/instatomate", help="GitHub repo for gh secret set")
    ap.add_argument("--config", default=str(REPO_ROOT / "config.yaml"))
    ap.add_argument("--env-file", default=str(REPO_ROOT / ".env"))
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--no-gh", action="store_true")
    args = ap.parse_args(argv)

    key = (args.key or input("Page key (e.g. page2): ")).strip().lower()
    if not re.fullmatch(r"[a-z0-9_]+", key):
        raise SystemExit(f"Invalid page key {key!r} (use lowercase letters/digits/underscore)")
    name = (args.name or input("Display name (e.g. Jersey Unfolded): ")).strip()
    folder_id = extract_drive_folder_id(args.folder or input("Drive folder URL or ID: "))
    token = (args.token or input("Meta System User / IG token: ")).strip()
    ig_id = args.ig_id.strip()

    cfg_path = Path(args.config)
    env_path = Path(args.env_file)
    raw_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    graph_host = raw_cfg.get("graph_api_host", "https://graph.facebook.com")
    graph_version = raw_cfg.get("graph_api_version", "v21.0")
    env_vals = _read_env_file(env_path)

    if not ig_id and token and not args.no_verify:
        accts = discover_ig_accounts(token, graph_host, graph_version)
        if not accts:
            raise SystemExit("Could not auto-discover any Instagram Business account for this token. Pass --ig-id explicitly.")
        if len(accts) == 1:
            ig_id = accts[0]["ig_id"]
            print(f"Auto-detected IG account: @{accts[0]['username']} (id={ig_id})")
        else:
            print("Multiple IG accounts found:")
            for i, a in enumerate(accts, 1):
                print(f"  {i}. @{a['username']} (id={a['ig_id']}, page={a['fb_page']})")
            pick = int(input("Choose number: ").strip()) - 1
            ig_id = accts[pick]["ig_id"]

    if not ig_id:
        ig_id = input("Instagram Business ID: ").strip()

    times = [t.strip() for t in args.times.split(",") if t.strip()]
    for t in times:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise SystemExit(f"Invalid time {t!r}; use HH:MM (24h)")

    if not args.no_verify:
        sa_info = _load_sa_info(env_vals)
        if sa_info:
            fname = _verify_drive(sa_info, folder_id)
            print(f"Drive OK: folder '{fname}' ({folder_id})")
        else:
            print("WARN: no service account found locally — skipped Drive check")
        uname, fols = _verify_ig(ig_id, token, graph_host, graph_version)
        print(f"Instagram OK: @{uname} ({fols:,} followers)")

    merged_cs = merge_channel_secret(env_vals.get("CHANNELS_SECRETS_JSON", ""), key, ig_id, token, folder_id)
    _upsert_env_var(env_path, "CHANNELS_SECRETS_JSON", merged_cs)
    print(f"Updated {env_path.name} CHANNELS_SECRETS_JSON for '{key}' (token masked)")

    spec: dict = {
        "enabled": True,
        "name": name,
        "ig_id_env": f"IG_{key.upper()}_ID",
        "token_env": f"IG_{key.upper()}_TOKEN",
        "folder_env": f"DRIVE_{key.upper()}_FOLDER_ID",
        "daily_post_quota": args.quota,
        "times": times,
        "language": args.language,
        "voice": args.voice,
        "use_trends": bool(args.use_trends),
    }
    if args.niche:
        spec["niche"] = args.niche
    if args.cta:
        spec["cta_style"] = args.cta
    if args.hashtags:
        spec["seed_hashtags"] = [h.strip().lstrip("#").lower() for h in args.hashtags.split(",") if h.strip()]
    _update_config_yaml(cfg_path, key, spec)
    print(f"Updated {cfg_path.name}: enabled '{key}' ({name}, quota={args.quota}/day, times={times})")

    if not args.no_gh:
        res = subprocess.run(
            ["gh", "secret", "set", "CHANNELS_SECRETS_JSON", "--repo", args.repo],
            input=merged_cs, text=True, capture_output=True,
        )
        if res.returncode != 0:
            print(f"WARN: gh secret set failed: {res.stderr.strip()}")
            return 1
        print(f"Synced CHANNELS_SECRETS_JSON to GitHub repo {args.repo}")

    print("\n--- Ready-to-paste cron-job.org setup ---")
    print(f"URL:    https://api.github.com/repos/{args.repo}/actions/workflows/queue.yml/dispatches")
    print("Method: POST")
    print(f'Body:   {{"ref":"main","inputs":{{"page":"{key}"}}}}')
    print("Times (Asia/Kolkata): " + ", ".join(times))
    print("\nCommit & push config.yaml when ready: git add config.yaml && git commit -m \"Enable " + key + "\" && git push")
    return 0


if __name__ == "__main__":
    sys.exit(main())
