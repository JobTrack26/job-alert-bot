from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from ddgs import DDGS
import requests

BOARDS_FILE = Path("boards_3.json")
HEADERS = {"User-Agent": "JobAlertBot3Discovery/1.0"}

TECH_CHECK_KEYWORDS = [
    "ai", "llm", "machine learning", "python", "typescript",
    "full stack", "full-stack", "fullstack", "backend", "software engineer",
    "founding engineer", "agent", "mlops",
]

PATTERNS = {
    "recruitee": re.compile(r"https?://([a-z0-9-]+)\.recruitee\.com", re.I),
    "personio": re.compile(r"https?://([a-z0-9-]+)\.jobs\.personio\.de", re.I),
    "bamboohr": re.compile(r"https?://([a-z0-9-]+)\.bamboohr\.com/careers", re.I),
    "gem": re.compile(r"https?://jobs\.gem\.com/([a-z0-9-]+)", re.I),
    "dover": re.compile(r"https?://app\.dover\.com/(?:jobs|apply)/([a-z0-9-]+)", re.I),
}

SKIP_SLUGS = {"www", "app", "api", "help", "support", "blog", "docs", "status", "jobs", "apply"}

DDG_QUERIES = [
    'site:recruitee.com ("AI engineer" OR "applied AI" OR "LLM" OR "full stack") ("remote" OR "europe" OR "dubai")',
    'site:recruitee.com ("founding engineer" OR "python" OR "typescript") ("remote" OR "visa" OR "relocation")',
    'site:jobs.personio.de ("AI engineer" OR "machine learning" OR "LLM" OR "full stack") ("remote" OR "visa" OR "english")',
    'site:jobs.personio.de ("python" OR "backend engineer") ("remote" OR "relocation")',
    'site:bamboohr.com/careers ("AI engineer" OR "full stack" OR "python" OR "LLM") ("remote" OR "dubai" OR "uae" OR "india")',
    'site:bamboohr.com/careers ("software engineer" OR "machine learning") ("remote" OR "europe" OR "emea")',
    'site:jobs.gem.com ("AI engineer" OR "founding engineer" OR "full stack") ("remote" OR "india" OR "europe")',
    'site:app.dover.com/jobs ("AI engineer" OR "founding engineer" OR "full stack") ("remote" OR "india" OR "europe")',
]


def load_boards():
    if BOARDS_FILE.exists():
        return json.loads(BOARDS_FILE.read_text(encoding="utf-8"))
    return {
        "recruitee": [], "personio": [], "bamboohr": [],
        "gem": [], "dover": [], "workday": [], "custom_urls": [],
    }


def extract_slugs(text, found):
    for ats, pattern in PATTERNS.items():
        for match in pattern.findall(text or ""):
            slug = match.lower().strip()
            if slug and slug not in SKIP_SLUGS and len(slug) > 1:
                found[ats].add(slug)


def harvest_ddg(found):
    try:
        with DDGS() as ddgs:
            for q in DDG_QUERIES:
                try:
                    for res in ddgs.text(q, max_results=30):
                        extract_slugs(f"{res.get('href', '')} {res.get('body', '')}", found)
                except Exception:
                    continue
    except Exception as e:
        print(f"[WARN] DDG search failed: {e}")


def harvest_hn(found):
    for domain in ["recruitee.com", "jobs.personio.de", "bamboohr.com/careers", "jobs.gem.com", "app.dover.com"]:
        try:
            r = requests.get(
                "https://hn.algolia.com/api/v1/search_by_date",
                params={"query": domain, "hitsPerPage": 50},
                headers=HEADERS,
                timeout=15,
            )
            if r.status_code == 200:
                for hit in r.json().get("hits", []):
                    blob = f"{hit.get('url', '')} {hit.get('comment_text', '')} {hit.get('story_text', '')}"
                    extract_slugs(blob, found)
        except Exception:
            continue


def verify_slug(task):
    ats, slug = task
    try:
        if ats == "recruitee":
            r = requests.get(f"https://{slug}.recruitee.com/api/offers/", headers=HEADERS, timeout=10)
            if r.status_code == 200:
                titles = " ".join(j.get("title", "") for j in r.json().get("offers", [])).lower()
                if any(k in titles for k in TECH_CHECK_KEYWORDS):
                    return ats, slug
        elif ats == "personio":
            r = requests.get(f"https://{slug}.jobs.personio.de/xml", headers=HEADERS, timeout=10)
            if r.status_code == 200 and r.text.strip().startswith("<"):
                root = ET.fromstring(r.content)
                titles = " ".join((p.findtext("name") or "") for p in root.findall(".//position")).lower()
                if any(k in titles for k in TECH_CHECK_KEYWORDS):
                    return ats, slug
        elif ats == "bamboohr":
            r = requests.get(f"https://{slug}.bamboohr.com/careers/list", headers=HEADERS, timeout=10)
            if r.status_code == 200:
                titles = " ".join(j.get("jobOpeningName", "") for j in r.json().get("result", [])).lower()
                if any(k in titles for k in TECH_CHECK_KEYWORDS):
                    return ats, slug
        elif ats == "gem":
            r = requests.get(f"https://api.gem.com/job_board/v0/{slug}/job_posts", headers=HEADERS, timeout=10)
            if r.status_code == 200:
                titles = " ".join(j.get("title", "") for j in r.json()).lower()
                if any(k in titles for k in TECH_CHECK_KEYWORDS):
                    return ats, slug
        elif ats == "dover":
            r = requests.get(f"https://app.dover.com/api/v1/careers-page/{slug}/jobs", headers=HEADERS, timeout=10)
            if r.status_code == 200:
                titles = " ".join(j.get("title", "") for j in r.json().get("results", [])).lower()
                if any(k in titles for k in TECH_CHECK_KEYWORDS):
                    return ats, slug
    except Exception:
        pass
    return None


def main():
    boards = load_boards()
    existing = {ats: set(boards.get(ats, [])) for ats in PATTERNS}
    candidates = {ats: set() for ats in PATTERNS}

    harvest_ddg(candidates)
    harvest_hn(candidates)

    to_verify = [
        (ats, slug)
        for ats, slugs in candidates.items()
        for slug in slugs
        if slug not in existing[ats]
    ]
    print(f"Found {len(to_verify)} new candidate direct career boards to verify...")

    added = 0
    with ThreadPoolExecutor(max_workers=15) as pool:
        for res in pool.map(verify_slug, to_verify):
            if res:
                ats, slug = res
                existing[ats].add(slug)
                added += 1
                print(f"[+] Verified {ats}: {slug}")

    for ats in PATTERNS:
        boards[ats] = sorted(existing[ats])
    boards.setdefault("workday", [])
    boards.setdefault("custom_urls", [])

    BOARDS_FILE.write_text(json.dumps(boards, indent=2), encoding="utf-8")
    print(f"Done. Added {added} new verified direct company boards.")


if __name__ == "__main__":
    main()
