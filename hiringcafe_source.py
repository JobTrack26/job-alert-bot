import time
import requests

ENDPOINTS = [
    "https://hiring.cafe/api/search-jobs",
    "https://hiringcafe.com/api/search-jobs",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "Origin": "https://hiring.cafe",
    "Referer": "https://hiring.cafe/",
}

SEARCH_QUERIES = [
    '"AI Engineer" OR "Applied AI" OR "Generative AI"',
    '"Full-Stack AI" OR "AI Product Engineer" OR "AI Platform" OR "Agentic"',
    '"Voice AI" OR "Conversational AI" OR "ML Engineer"',
    '"Founding Engineer"',
    '"Full Stack Engineer" TypeScript React',
    '"Backend Engineer" Python FastAPI',
    '"React Native" OR "Mobile Engineer"',
    '"Forward Deployed Engineer" OR "Solutions Engineer" OR "Solution Engineer"',
    '"AI Analyst" OR "Product Analyst" OR "Data Analyst"',
]

EXCLUDE_TITLE_WORDS = (
    "senior", "sr.", "sr ", "staff", "principal", "lead",
    "manager", "director", "vp ", "head of", "chief", "architect",
)

INDIA_CITIES = (
    "bengaluru", "bangalore", "hyderabad", "pune",
    "mumbai", "chennai", "gurugram", "gurgaon", "noida", "new delhi", "delhi",
)

SPONSORED_REGIONS = (
    "united kingdom", "uk", "ireland", "germany", "netherlands", "france",
    "spain", "sweden", "switzerland", "poland", "portugal", "austria",
    "belgium", "denmark", "finland", "norway", "italy", "europe", "eu",
    "united arab emirates", "uae", "dubai", "abu dhabi",
)


def _is_eligible(job: dict) -> bool:
    v5 = job.get("v5_processed_job_data") or {}
    info = job.get("job_information") or {}

    title = (v5.get("core_job_title") or info.get("title") or "").lower()
    if any(w in title for w in EXCLUDE_TITLE_WORDS):
        return False

    # Experience cutoff: allow unspecified or <= 3 years
    min_yoe = v5.get("min_industry_and_role_yoe")
    if min_yoe is None:
        min_yoe = v5.get("min_years_experience")
    if isinstance(min_yoe, (int, float)) and min_yoe >= 4:
        return False

    # Location & visa eligibility
    loc_text = " ".join([
        str(v5.get("formatted_workplace_location") or ""),
        " ".join(v5.get("workplace_countries") or []),
        " ".join(v5.get("workplace_cities") or []),
    ]).lower()

    workplace_type = str(v5.get("workplace_type") or "").lower()
    worldwide = bool(
        v5.get("is_workplace_worldwide_ok")
        or v5.get("remote_worldwide")
        or "worldwide" in loc_text
        or "anywhere" in loc_text
    )
    if worldwide:
        return True

    if "india" in loc_text:
        if "remote" in workplace_type or "remote" in loc_text:
            return True
        if any(city in loc_text for city in INDIA_CITIES):
            return True

    # EU / UK / Dubai only when visa sponsorship or relocation is explicitly offered
    has_sponsorship = bool(
        v5.get("visa_sponsorship") or v5.get("relocation_assistance")
    )
    if has_sponsorship and any(r in loc_text for r in SPONSORED_REGIONS):
        return True

    return False


def _query_hiringcafe(search_query: str, days: int = 3, size: int = 100) -> list[dict]:
    
    payload = {
        "size": size,
        "page": 0,
        "searchState": {
            "searchQuery": search_query,
            "workplaceTypes": ["Remote", "Hybrid", "Onsite"],
            "commitmentTypes": ["Full Time", "Contract", "Internship"],
            "seniorityLevel": [
                "No Prior Experience Required",
                "Entry Level",
                "Mid Level",
            ],
            "roleYoeRange": [0, 3],
            "excludeIfRoleYoeIsNotSpecified": False,
            "dateFetchedPastNDays": days,
            "sortBy": "date",
        },
    }
    print(f"[HiringCafe] {url} -> {resp.status_code}")

    for url in ENDPOINTS:
        try:
            resp = requests.post(url, json=payload, headers=HEADERS, timeout=25)
            if resp.status_code == 200:
                data = resp.json()
                return data.get("results") or data.get("jobs") or []
        except requests.RequestException:
            continue
    return []


def fetch_hiringcafe_jobs(days: int = 3) -> list[dict]:
    seen_ids = set()
    matched = []

    for query in SEARCH_QUERIES:
        for raw in _query_hiringcafe(query, days=days):
            job_id = raw.get("objectID") or raw.get("id")
            if not job_id or job_id in seen_ids:
                continue
            if not _is_eligible(raw):
                continue

            v5 = raw.get("v5_processed_job_data") or {}
            info = raw.get("job_information") or {}
            apply_url = raw.get("apply_url") or f"https://hiring.cafe/job/{job_id}"
            company = v5.get("company_name") or info.get("company_name") or raw.get("board_token") or "Unknown"
            title = v5.get("core_job_title") or info.get("title") or "Untitled Role"
            location = v5.get("formatted_workplace_location") or "Remote / Unspecified"
            ats = raw.get("source") or "direct"

            seen_ids.add(job_id)
            matched.append({
                "id": f"hiringcafe:{job_id}",
                "source": f"HiringCafe · {ats}",
                "company": company,
                "title": title,
                "location": location,
                "url": apply_url,
            })

        time.sleep(1.5)  # polite delay between queries

    return matched
