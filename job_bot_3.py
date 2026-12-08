from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
import html
import json
import os
from pathlib import Path
import smtplib
import time
import xml.etree.ElementTree as ET
import requests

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
    "europe", "eu", "emea", "uk", "germany", "netherlands", "spain",
    "france", "poland", "ireland", "estonia", "sweden", "visa", "relocation",
]

BOARDS_FILE = Path("boards_3.json")
STATE_FILE = Path("seen_jobs_3.json")
HEADERS = {"User-Agent": "JobAlertBot3/1.0"}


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
        "recruitee": [
            "deepset", "rasa", "photoroom", "n8n", "langdock",
            "tactiq", "voiceflow", "supernormal", "leapsome",
        ],
        "personio": [
            "aleph-alpha", "parloa", "merantix", "celonis",
            "helsing", "deepl", "neura-robotics", "taktile",
        ],
        "bamboohr": [
            "careem", "tabby", "g42", "kitopi", "propertyfinder",
        ],
    }


def matches_filters(title, location="", extra_text="", require_location=True):
    low_title = title.lower()
    if any(bad in low_title for bad in EXCLUDE_TITLE_KEYWORDS):
        return False
    combined = f"{title} {location} {extra_text}".lower()
    role_ok = any(k in low_title or k in combined for k in ROLE_KEYWORDS)
    loc_ok = (not require_location) or any(k in combined for k in LOCATION_KEYWORDS)
    return role_ok and loc_ok


# ---------- 1. Direct Company ATS Portals (Recruitee, Personio, BambooHR) ----------

def _poll_company_board(task):
    ats, slug = task
    jobs_out = []
    try:
        if ats == "recruitee":
            r = requests.get(f"https://{slug}.recruitee.com/api/offers/", headers=HEADERS, timeout=12)
            if r.status_code == 200:
                for j in r.json().get("offers", []):
                    loc = j.get("location") or ("Remote" if j.get("remote") else "")
                    url = j.get("careers_url") or f"https://{slug}.recruitee.com/o/{j.get('slug', '')}"
                    jobs_out.append((f"recruitee:{slug}:{j.get('id')}", f"Recruitee · {slug}", j.get("title", ""), loc, url, ""))
        elif ats == "personio":
            r = requests.get(f"https://{slug}.jobs.personio.de/xml", headers=HEADERS, timeout=12)
            if r.status_code == 200 and r.text.strip().startswith("<"):
                root = ET.fromstring(r.content)
                for pos in root.findall(".//position"):
                    jid = (pos.findtext("id") or "").strip()
                    title = (pos.findtext("name") or "").strip()
                    office = (pos.findtext("office") or "").strip()
                    url = f"https://{slug}.jobs.personio.de/job/{jid}"
                    jobs_out.append((f"personio:{slug}:{jid}", f"Personio · {slug}", title, office, url, ""))
        elif ats == "bamboohr":
            r = requests.get(f"https://{slug}.bamboohr.com/careers/list", headers=HEADERS, timeout=12)
            if r.status_code == 200:
                for j in r.json().get("result", []):
                    jid = j.get("id")
                    loc_obj = j.get("location") or {}
                    loc = ", ".join(filter(None, [loc_obj.get("city"), loc_obj.get("country")]))
                    if j.get("isRemote"):
                        loc = f"Remote ({loc})" if loc else "Remote"
                    url = f"https://{slug}.bamboohr.com/careers/{jid}"
                    jobs_out.append((f"bamboohr:{slug}:{jid}", f"BambooHR · {slug}", j.get("jobOpeningName", ""), loc, url, ""))
    except Exception:
        pass
    return jobs_out


def fetch_company_ats_jobs(seen):
    boards = load_boards()
    tasks = [(ats, slug) for ats, slugs in boards.items() for slug in slugs]
    found = []
    with ThreadPoolExecutor(max_workers=15) as pool:
        for batch in pool.map(_poll_company_board, tasks):
            for job_id, source, title, loc, url, extra in batch:
                if not title or job_id in seen:
                    continue
                if matches_filters(title, loc, extra):
                    seen.add(job_id)
                    found.append((source, f"{title} ({loc})" if loc else title, url))
    return found


# ---------- 2. Global, EU & Visa-Sponsoring Public Job APIs / RSS ----------

def fetch_arbeitnow(seen):
    found = []
    try:
        r = requests.get("https://www.arbeitnow.com/api/job-board-api", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for j in r.json().get("data", []):
                key = f"arbeitnow:{j.get('slug')}"
                if key in seen:
                    continue
                title = j.get("title", "")
                company = j.get("company_name", "")
                loc = j.get("location", "")
                tags = " ".join(j.get("tags", []))
                extra = f"{'remote' if j.get('remote') else ''} {'visa sponsorship' if j.get('visa_sponsorship') else ''} {tags}"
                if (j.get("remote") or j.get("visa_sponsorship")) and matches_filters(title, loc, extra, require_location=False):
                    seen.add(key)
                    label = f"{company} — {title} ({loc})"
                    if j.get("visa_sponsorship"):
                        label += " [Visa Sponsorship]"
                    found.append(("Arbeitnow EU", label, j.get("url", "")))
    except Exception:
        pass
    return found


def fetch_remotive(seen):
    found = []
    try:
        r = requests.get("https://remotive.com/api/remote-jobs?category=software-dev&limit=60", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for j in r.json().get("jobs", []):
                key = f"remotive:{j.get('id')}"
                if key in seen:
                    continue
                title = j.get("title", "")
                company = j.get("company_name", "")
                loc = j.get("candidate_required_location", "")
                if matches_filters(title, loc, "remote"):
                    seen.add(key)
                    found.append(("Remotive", f"{company} — {title} ({loc})", j.get("url", "")))
    except Exception:
        pass
    return found


def fetch_himalayas(seen):
    found = []
    try:
        r = requests.get("https://himalayas.app/jobs/api?limit=60", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for j in r.json().get("jobs", []):
                key = f"himalayas:{j.get('guid') or j.get('applicationLink')}"
                if key in seen:
                    continue
                title = j.get("title", "")
                company = j.get("companyName", "")
                locs = ", ".join(j.get("locationRestrictions") or []) or "Worldwide"
                if matches_filters(title, locs, "remote"):
                    seen.add(key)
                    found.append(("Himalayas", f"{company} — {title} ({locs})", j.get("applicationLink", "")))
    except Exception:
        pass
    return found


def fetch_jobicy(seen):
    found = []
    try:
        r = requests.get("https://jobicy.com/api/v2/remote-jobs?count=50&industry=engineering", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for j in r.json().get("jobs", []):
                key = f"jobicy:{j.get('id')}"
                if key in seen:
                    continue
                title = html.unescape(j.get("jobTitle", ""))
                company = html.unescape(j.get("companyName", ""))
                loc = j.get("jobGeo", "Anywhere")
                if matches_filters(title, loc, "remote"):
                    seen.add(key)
                    found.append(("Jobicy", f"{company} — {title} ({loc})", j.get("url", "")))
    except Exception:
        pass
    return found


def fetch_remoteok(seen):
    found = []
    try:
        r = requests.get("https://remoteok.com/api", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for j in r.json()[1:60]:
                key = f"remoteok:{j.get('id')}"
                if key in seen:
                    continue
                title = j.get("position", "")
                company = j.get("company", "")
                loc = j.get("location", "Worldwide")
                tags = " ".join(j.get("tags") or [])
                if matches_filters(title, loc, f"remote {tags}"):
                    seen.add(key)
                    found.append(("RemoteOK", f"{company} — {title} ({loc})", j.get("url", "")))
    except Exception:
        pass
    return found


def fetch_weworkremotely(seen):
    found = []
    try:
        r = requests.get("https://weworkremotely.com/categories/remote-programming-jobs.rss", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            root = ET.fromstring(r.content)
            for item in root.findall(".//item")[:50]:
                link = (item.findtext("link") or "").strip()
                key = f"wwr:{link}"
                if not link or key in seen:
                    continue
                title = (item.findtext("title") or "").strip()
                region = (item.findtext("region") or "Anywhere").strip()
                if matches_filters(title, region, "remote"):
                    seen.add(key)
                    found.append(("WeWorkRemotely", f"{title} ({region})", link))
    except Exception:
        pass
    return found


def fetch_working_nomads(seen):
    found = []
    try:
        r = requests.get("https://www.workingnomads.com/api/exposed_jobs/", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            for j in r.json()[:80]:
                url = j.get("url", "")
                key = f"wn:{url}"
                if not url or key in seen:
                    continue
                title = j.get("title", "")
                company = j.get("company_name", "")
                loc = j.get("location", "Remote")
                tags = j.get("tags", "")
                if matches_filters(title, loc, f"remote {tags}"):
                    seen.add(key)
                    found.append(("WorkingNomads", f"{company} — {title} ({loc})", url))
    except Exception:
        pass
    return found


# ---------- 3. Delivery (Email First, Then Telegram) ----------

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
    alerts = []
    alerts.extend(fetch_company_ats_jobs(seen))
    alerts.extend(fetch_arbeitnow(seen))
    alerts.extend(fetch_remotive(seen))
    alerts.extend(fetch_himalayas(seen))
    alerts.extend(fetch_jobicy(seen))
    alerts.extend(fetch_remoteok(seen))
    alerts.extend(fetch_weworkremotely(seen))
    alerts.extend(fetch_working_nomads(seen))

    if alerts:
        try:
            send_jobs_email(alerts)
        except Exception as e:
            print(f"[WARN] Email send failed: {e}")

        for i in range(0, len(alerts), 10):
            chunk = alerts[i : i + 10]
            lines = [
                f'<b>[{html.escape(src)}]</b>\n• <a href="{html.escape(url)}">{html.escape(title)}</a>'
                for src, title, url in chunk
            ]
            try:
                send_telegram("<b>New Job Alerts (Bot 3)</b>\n\n" + "\n\n".join(lines))
            except Exception as e:
                print(f"[WARN] Telegram chunk {i // 10 + 1} failed: {e}")
            time.sleep(1)

        save_seen(seen)


if __name__ == "__main__":
    main()
