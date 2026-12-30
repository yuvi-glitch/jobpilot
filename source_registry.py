"""Static directory, original source mappings and user configuration."""
import csv
import io
import json
from pathlib import Path
import re
import ipaddress
import socket
from urllib.parse import parse_qs, urlsplit

import india
import sources
from search_rules import country_code, safe_link

ROOT = Path(__file__).resolve().parent
PLATFORMS = {
    "gh": ("greenhouse", "Greenhouse", "https://docs.greenhouse.io/job-board.html"),
    "lever": ("lever", "Lever", "https://github.com/lever/postings-api"),
    "ash": ("ashby", "Ashby", "https://developers.ashbyhq.com/docs/public-job-posting-api"),
    "sr": ("smartrecruiters", "SmartRecruiters", "https://developers.smartrecruiters.com/docs/endpoints"),
}
BOARD_LINK = {
    "gh": "https://job-boards.greenhouse.io/{}",
    "lever": "https://jobs.lever.co/{}",
    "ash": "https://jobs.ashbyhq.com/{}",
    "sr": "https://jobs.smartrecruiters.com/{}",
}
FEEDS = {
    "remote-ok": ("remote", ["*"], "https://remoteok.com/api", 21600),
    "remotive": ("remotive", ["*"], "https://remotive.com/remote-jobs/api", 21600),
    "jobicy": ("jobicy", ["*"], "https://jobicy.com/jobs-rss-feed", 21600),
    "arbeitnow": ("arbeit", ["DE"], "https://www.arbeitnow.com/api/job-board-api", 1800),
    "himalayas": ("himalayas", ["*"], "https://himalayas.app/api", 3600),
    "adzuna": ("adzuna", "AT AU BE BR CA DE ES FR GB IN IT MX NL NZ PL SG US ZA".split(),
               "https://developer.adzuna.com/docs/search", 3600),
}
PORTAL_IDS = dict(Indeed="indeed-india", Naukri="naukri", **{"Job Hai":"job-hai"}, Cutshort="cutshort",
                  Foundit="foundit-india", Shine="shine", Internshala="internshala", Apna="apna")
OTHER_ORIGINAL = {"google-jobs", "linkedin", "glassdoor", "wellfound", "instahyre", "workday", "hirist",
                  "timesjobs", "workindia", "freshersworld", "iimjobs", "placementindia", "local-import"}
DATA = json.loads((ROOT / "candidate_sources.json").read_text(encoding="utf-8"))
EMPLOYERS = json.loads((ROOT / "employer_sources.json").read_text(encoding="utf-8"))
AUDIT_PATH = ROOT / "source_audit.json"

def read_audit():
    if AUDIT_PATH.exists():
        return json.loads(AUDIT_PATH.read_text(encoding="utf-8"))
    return {}

def board_source(platform, slug, **metadata):
    base = dict(id=f"board:{platform}:{slug.lower()}", name=slug, group="Employers", countries=["*"],
                url=BOARD_LINK[platform].format(slug), method="api", connector=platform,
                board=slug, platform=PLATFORMS[platform][0], ttl=1800)
    base.update(metadata)
    return base

def inventory():
    """Candidate IDs remain stable. Regional editions share their parent's brand."""
    rows = {r["id"]: {**r, "enabled": False, "brand": r.get("parent", r["id"])} for r in DATA}
    for source_id, (connector, countries, docs, ttl) in FEEDS.items():
        rows[source_id].update(method="credentials" if connector == "adzuna" else "api",
                               connector=connector, countries=countries, docs=docs, ttl=ttl,
                               enabled=True)
    for _, (key, _, docs) in PLATFORMS.items():
        rows[key].update(docs=docs)
    for name, key in PORTAL_IDS.items():
        rows[key].update(original_portal=name,
                         reason="Use the external portal. Automated page retrieval is disabled pending provider authorization.")
    for entry in EMPLOYERS:
        data = dict(entry)
        platform = data.pop("platform", "")
        board = data.pop("board", "")
        if platform:
            data.pop("id")
            data.pop("method")
            row = board_source(platform, board, **data)
            row.update(employer=True)
        else:
            row = dict(data, enabled=False, employer=True,
                       reason="Open the employer's careers site. No supported board has been verified.")
        rows[row["id"]] = row
    for p, b in sources.boards():
        if p not in PLATFORMS:
            continue
        row = board_source(p, b, original_board=f"{p}:{b}", employer=True)
        rows.setdefault(row["id"], row)
        rows[row["id"]]["original_board"] = f"{p}:{b}"
    return rows

def registry(custom=(), legacy=(), enabled=None, runtime=None):
    enabled = enabled or {}
    runtime = runtime or {}
    audit = read_audit()
    rows = inventory()
    for value in legacy:
        if re.fullmatch(r"(gh|lever|ash|sr):[a-zA-Z0-9_-]{1,80}", value):
            p, b = value.split(":", 1)
            row = board_source(p, b, custom=True, employer=True, enabled=True)
            rows.setdefault(row["id"], row)
    for row in custom:
        if row.get("connector") and row["id"] in rows:
            continue
        rows[row["id"]] = row.copy()
    out = []
    for key, row in rows.items():
        checked = audit.get(key, {})
        current = runtime.get(key, {})
        verified = bool(checked.get("sample_url") or current.get("sample_url"))
        record = dict(row, **{k:v for k,v in checked.items() if k in {"sample_url", "observed_countries",
                      "observed_locations", "audit_error", "link_status", "last_tested", "last_success",
                      "link_tested", "example_search", "example_status"}})
        record.update(current, verified=verified)
        default_enabled = row.get("enabled", verified)
        record["enabled"] = bool(row.get("connector") and enabled.get(key, default_enabled))
        if row.get("connector") in PLATFORMS and not verified and not row.get("custom"):
            record["enabled"] = False
            record.setdefault("reason", "No real listing verified for this board.")
        if row["method"] in {"link", "link + import"} and not row.get("reason"):
            record["reason"] = "Open the provider's site and enter your role and location."
        if not row.get("url") and not row.get("reason") and row["method"] != "import":
            record["reason"] = "No verified route found."
        out.append(record)
    return out

def validate_public_link(url):
    if not safe_link(url):
        raise ValueError("Use an HTTPS URL with no credentials and port 443.")
    host = urlsplit(url).hostname
    if "." not in host or host.endswith((".localhost", ".local", ".internal", ".home.arpa")):
        raise ValueError("Use a public internet host.")
    try:
        addresses = {item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise ValueError("The hostname could not be resolved.") from exc
    if not addresses or any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast
                             for ip in addresses):
        raise ValueError("Private and reserved network destinations are blocked.")
    return url

def custom_source(name, url, markets):
    """Custom links are displayed only. Automated endpoints are built from fixed templates."""
    if not name.strip():
        raise ValueError("Enter a source name.")
    countries = [country_code(item) for item in markets] if markets else ["*"]
    if not all(countries):
        raise ValueError("Use ISO country codes or country names.")
    if not safe_link(url):
        raise ValueError("Use a public HTTPS URL.")
    p = urlsplit(url)
    if p.hostname == "remotive.com" and p.path == "/api/remote-jobs":
        params = parse_qs(p.query, strict_parsing=True)
        categories = params.get("category",[])
        if p.fragment or set(params) != {"category"} or len(categories) != 1 or not re.fullmatch(
                r"[a-z0-9 -]{1,50}",categories[0]):
            raise ValueError("Use Remotive's documented HTTPS category feed URL.")
        category = categories[0]
        return dict(id="remotive-category:"+category.casefold().replace(" ","-"), name=name,
                    group="Custom", countries=countries, url=url, method="api", custom=True, enabled=True,
                    connector="remotive", feed_category=category, brand="remotive",
                    docs="https://github.com/remotive-com/remote-jobs-api", ttl=21600)
    for platform, template in BOARD_LINK.items():
        if p.hostname == urlsplit(template).hostname or platform == "gh" and p.hostname == "boards.greenhouse.io":
            slug = p.path.strip("/")
            if p.query or p.fragment or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", slug):
                raise ValueError("Use the employer's board homepage URL, without a job ID or query string.")
            return board_source(platform, slug, name=name, countries=countries, custom=True,
                                employer=True, enabled=True)
    validate_public_link(url)
    from hashlib import sha256
    return dict(id="custom:"+sha256(url.encode()).hexdigest()[:16], name=name, url=url,
                countries=countries, method="link", group="Custom", enabled=False, custom=True)

CSV_FIELDS = ["id", "original", "name", "brand", "group", "countries", "method", "enabled", "url", "docs",
              "platform", "board", "original_portal", "original_board", "verified", "last_tested", "last_success",
              "sample_url", "observed_countries", "observed_locations", "link_status", "link_tested", "example_search", "example_status",
              "status", "retrieved", "matched", "unique", "error", "audit_error", "reason"]

def coverage_csv(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        values = {}
        for key in CSV_FIELDS:
            value = row.get(key, "")
            if isinstance(value, (list, tuple)):
                value = " | ".join(str(v) for v in value)
            if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
                value = "'" + value
            values[key] = value
        writer.writerow(values)
    return out.getvalue()
