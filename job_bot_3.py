from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
import html
import json
import os
from pathlib import Path
import re
import smtplib
import time
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
import requests
from hiringcafe_source import fetch_hiringcafe_jobs


TG_TOKEN = os.environ["TG_BOT_TOKEN_3"]
TG_CHAT_ID = os.environ["TG_CHAT_ID"]

ROLE_KEYWORDS = [
    "ai engineer", "applied ai", "ai platform", "founding engineer",
    "full stack", "full-stack", "fullstack", "llm", "genai", "gen ai",
    "agentic", "ai agent", "voice ai", "rag", "mlops", "llmops",
    "machine learning", "python", "fastapi", "typescript", "software engineer",
    "backend engineer", "ai developer", "product engineer",
]

EXCLUDE_TITLE_KEYWORDS = [
    "senior", "sr.", "sr ", "staff", "principal", "lead", "manager",
    "director", "vp ", "vice president", "head of", "chief", "architect",
    "sales", "account executive", "marketing", "recruiter", "hr ",
    "customer support", "qa ", "test automation", "ios", "android",
    "java ", ".net", "php", "laravel", "salesforce", "sap ", "sitecore",
]

LOCATION_KEYWORDS = [
    "remote", "anywhere", "worldwide", "global", "international",
    "india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai",
    "chennai", "delhi", "gurugram", "noida", "apac",
    "dubai", "uae", "abu dhabi", "mena",
    "europe", "eu", "emea", "uk", "london", "germany", "berlin", "munich",
    "netherlands", "amsterdam", "spain", "france", "paris", "poland",
    "ireland", "estonia", "sweden", "visa", "relocation",
]

BOARDS_FILE = Path("boards_3.json")
STATE_FILE = Path("seen_jobs_3.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; JobAlertBot3/1.0)"}
LINK_RE = re.compile(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
TAG_RE = re.compile(r"<[^>]+>")


def load_seen():
    if STATE_FILE.exists():
        return set(json.loads(STATE_FILE.read_text(encoding="utf-8")))
    return set()


def save_seen(seen):
    STATE_FILE.write_text(json.dumps(sorted(seen), indent=2), encoding="utf-8")


def load_boards():
    if BOARDS_FILE.exists():
        return json.loads(BOARDS_FILE.read_text(encoding="utf-8"))
    return {
        "recruitee": ["deepset", "rasa", "photoroom", "n8n", "langdock", "voiceflow", "leapsome"],
        "personio": ["aleph-alpha", "parloa", "merantix", "helsing", "deepl", "taktile"],
        "bamboohr": ["careem", "tabby", "g42", "kitopi", "propertyfinder"],
        "gem": [],
        "dover": [],
        "workday": [],
        "custom_urls": [],
    }


def matches_filters(title, location="", require_location=True):
    low_title = title.lower()
    if any(bad in low_title for bad in EXCLUDE_TITLE_KEYWORDS):
        return False
    combined = f"{title} {location}".lower()
    role_ok = any(k in low_title for k in ROLE_KEYWORDS)
    loc_ok = (not require_location) or any(k in combined for k in LOCATION_KEYWORDS)
    return role_ok and loc_ok


def _poll_board(task):
    ats, item = task
    jobs_out = []
    try:
        if ats == "recruitee":
            r = requests.get(f"https://{item}.recruitee.com/api/offers/", headers=HEADERS, timeout=12)
            if r.status_code == 200:
                for j in r.json().get("offers", []):
                    loc = j.get("location") or ("Remote" if j.get("remote") else "")
                    url = j.get("careers_url") or f"https://{item}.recruitee.com/o/{j.get('slug', '')}"
                    jobs_out.append((f"recruitee:{item}:{j.get('id')}", f"Recruitee · {item}", j.get("title", ""), loc, url))

        elif ats == "personio":
            r = requests.get(f"https://{item}.jobs.personio.de/xml", headers=HEADERS, timeout=12)
            if r.status_code == 200 and r.text.strip().startswith("<"):
                root = ET.fromstring(r.content)
                for pos in root.findall(".//position"):
                    jid = (pos.findtext("id") or "").strip()
                    title = (pos.findtext("name") or "").strip()
                    office = (pos.findtext("office") or "").strip()
                    url = f"https://{item}.jobs.personio.de/job/{jid}"
                    jobs_out.append((f"personio:{item}:{jid}", f"Personio · {item}", title, office, url))

        elif ats == "bamboohr":
            r = requests.get(f"https://{item}.bamboohr.com/careers/list", headers=HEADERS, timeout=12)
            if r.status_code == 200:
                for j in r.json().get("result", []):
                    jid = j.get("id")
                    loc_obj = j.get("location") or {}
                    loc = ", ".join(filter(None, [loc_obj.get("city"), loc_obj.get("country")]))
                    if j.get("isRemote"):
                        loc = f"Remote ({loc})" if loc else "Remote"
                    url = f"https://{item}.bamboohr.com/careers/{jid}"
                    jobs_out.append((f"bamboohr:{item}:{jid}", f"BambooHR · {item}", j.get("jobOpeningName", ""), loc, url))

        elif ats == "gem":
            r = requests.get(f"https://api.gem.com/job_board/v0/{item}/job_posts", headers=HEADERS, timeout=12)
            if r.status_code == 200:
                for j in r.json():
                    loc = (j.get("location") or {}).get("name", "") if isinstance(j.get("location"), dict) else str(j.get("location") or "")
                    url = j.get("absolute_url") or f"https://jobs.gem.com/{item}/{j.get('id')}"
                    jobs_out.append((f"gem:{item}:{j.get('id')}", f"Gem · {item}", j.get("title", ""), loc, url))

        elif ats == "dover":
            r = requests.get(f"https://app.dover.com/api/v1/careers-page/{item}/jobs", headers=HEADERS, timeout=12)
            if r.status_code == 200:
                for j in r.json().get("results", []):
                    locs = ", ".join(
                        l.get("name", "") for l in (j.get("locations") or []) if isinstance(l, dict)
                    )
                    url = f"https://app.dover.com/apply/{item}/{j.get('id')}"
                    jobs_out.append((f"dover:{item}:{j.get('id')}", f"Dover · {item}", j.get("title", ""), locs, url))

        elif ats == "workday":
            # item format: {"name": "Company", "host": "tenant.wd3.myworkdayjobs.com", "tenant": "tenant", "site": "External"}
            api_url = f"https://{item['host']}/wday/cxs/{item['tenant']}/{item['site']}/jobs"
            r = requests.post(
                api_url,
                json={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "AI"},
                headers={**HEADERS, "Content-Type": "application/json"},
                timeout=12,
            )
            if r.status_code == 200:
                for j in r.json().get("jobPostings", []):
                    ext_path = j.get("externalPath", "")
                    url = f"https://{item['host']}/en-US/{item['site']}{ext_path}"
                    jobs_out.append((f"workday:{item['tenant']}:{ext_path}", f"Workday · {item['name']}", j.get("title", ""), j.get("locationsText", ""), url))

        elif ats == "custom_urls":
            # item format: {"name": "Company", "url": "https://company.com/careers"}
            r = requests.get(item["url"], headers=HEADERS, timeout=12)
            if r.status_code == 200:
                for href, raw_text in LINK_RE.findall(r.text):
                    title = " ".join(TAG_RE.sub(" ", html.unescape(raw_text)).split())
                    if len(title) < 6 or len(title) > 120:
                        continue
                    full_url = urljoin(item["url"], href)
                    jobs_out.append((f"custom:{full_url}", f"Careers · {item['name']}", title, "", full_url))
    except Exception:
        pass
    return jobs_out


def fetch_all_direct_jobs(seen):
    boards = load_boards()
    tasks = []
    for ats in ["recruitee", "personio", "bamboohr", "gem", "dover", "workday", "custom_urls"]:
        for item in boards.get(ats, []):
            tasks.append((ats, item))

    found = []
    with ThreadPoolExecutor(max_workers=20) as pool:
        for batch in pool.map(_poll_board, tasks):
            for job_id, source, title, loc, url in batch:
                if not title or job_id in seen:
                    continue
                require_loc = not source.startswith("Careers ·")
                if matches_filters(title, loc, require_location=require_loc):
                    seen.add(job_id)
                    found.append((source, f"{title} ({loc})" if loc else title, url))
    return found


def send_telegram(text, retries=3):
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    payload = {
        "chat_id": TG_CHAT_ID,
        "text": text[:4096],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    for attempt in range(retries):
        try:
            resp = requests.post(url, json=payload, timeout=15)
            resp.raise_for_status()
            return True
        except requests.RequestException as e:
            if attempt < retries - 1:
                time.sleep(2 ** (attempt + 1))
            else:
                print(f"[WARN] Telegram send failed after {retries} attempts: {e}")
                return False


def send_jobs_email(alerts):
    app_password = os.environ.get("GMAIL_APP_PASSWORD")
    if not app_password or not alerts:
        return

    sender = "nimeshchandhra2005@gmail.com"
    recipients = ["nimeshchandhra2005+jobs@gmail.com"]

    lines = [
        f"{i}. [{src}] {title}\n   {url}"
        for i, (src, title, url) in enumerate(alerts, 1)
    ]

    msg = EmailMessage()
    msg["Subject"] = f"[Job Alert Bot 3] {len(alerts)} New Listings"
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.set_content("\n\n".join(lines))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(sender, app_password)
        smtp.send_message(msg)


def main():
    seen = load_seen()
    alerts = fetch_all_direct_jobs(seen)
    direct_count = len(alerts)

    try:
        hc_jobs = fetch_hiringcafe_jobs(days=3)
        hc_new = 0
        for job in hc_jobs:
            job_id = job["id"]
            if job_id in seen or job["url"] in seen:
                continue
            if isinstance(seen, dict):
                seen[job_id] = job["url"]
            else:
                seen.add(job_id)

            src = f'{job["source"]} · {job["company"]}'
            title = f'{job["title"]} ({job["location"]})'
            alerts.append((src, title, job["url"]))
            hc_new += 1
        print(
            f"[Bot 3] direct_new={direct_count} | hiringcafe_eligible={len(hc_jobs)} | hiringcafe_new={hc_new}",
            flush=True,
        )
    except Exception as e:
        print(f"[WARN] HiringCafe fetch failed: {e}", flush=True)

    if alerts:
        try:
            send_jobs_email(alerts)
        except Exception as e:
            print(f"[WARN] Email send failed: {e}", flush=True)

        for i in range(0, len(alerts), 10):
            chunk = alerts[i : i + 10]
            lines = [
                f'<b>[{html.escape(src)}]</b>\n• <a href="{html.escape(url)}">{html.escape(title)}</a>'
                for src, title, url in chunk
            ]
            try:
                send_telegram("<b>New Direct-Career Alerts (Bot 3)</b>\n\n" + "\n\n".join(lines))
            except Exception as e:
                print(f"[WARN] Telegram chunk {i // 10 + 1} failed: {e}", flush=True)
            time.sleep(1)

        save_seen(seen)


if __name__ == "__main__":
    main()
