"""Read-only, rate-limited connectors to fixed public provider endpoints."""
from collections import OrderedDict
import email.utils
import hashlib
from itertools import zip_longest
import json
import os
from pathlib import Path
import re
import sys
import time
from threading import Lock
from urllib.parse import urlencode, urlsplit

import httpx

import search_rules as rules
import sources

MAX_PAGES = 3
MAX_BODY = 20_000_000
USER_AGENT = "Jobpilot/2.0 (local personal job reader)"
MIN_PAUSE = {"himalayas.app": 2, "api.adzuna.com": 1, "remotive.com": 3, "jobicy.com": 3,
             "api.smartrecruiters.com": .5}
HOST_SLOTS = {}
HOST_LOCK = Lock()
_TLS_LOCK = Lock()
_TLS_CONTEXT = None
REMOTIVE_CACHE_LOCK = Lock()
SMART = "https://api.smartrecruiters.com/v1/companies/{}/postings"
HIMALAYAS = "https://himalayas.app/jobs/api/search"
ADZUNA = "https://api.adzuna.com/v1/api/jobs/{}/search/{}"
CREDENTIAL_KEYS = {"ADZUNA_APP_ID", "ADZUNA_APP_KEY", "HIMALAYAS_API_KEY"}

class FeedError(Exception):
    pass

def tls_context():
    """Reuse HTTPX's verified trust store. This does not open a connection."""
    global _TLS_CONTEXT
    with _TLS_LOCK:
        if _TLS_CONTEXT is None:
            _TLS_CONTEXT = httpx.create_ssl_context()
        return _TLS_CONTEXT

class SearchClient:
    """Build the shared, certificate-verifying HTTP client only on a cache miss."""

    def __init__(self):
        self._client = None
        self._lock = Lock()

    def __enter__(self):
        return self

    def ready(self):
        with self._lock:
            if self._client is None:
                self._client = httpx.Client(headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                                            verify=tls_context(), follow_redirects=False)
        return self._client

    def __exit__(self, *exc):
        if self._client is not None:
            self._client.close()


class PublicListing(dict):
    """One immutable feed row with reusable, local-only analysis.

    Attributes never go into the JSON payload. Replacing a stale feed also
    replaces its analysis, even for a posting whose ID stayed the same.
    """
    __slots__ = ("_role_match", "_facts", "_skills")

    def __init__(self, row):
        super().__init__(row)
        self._role_match = None
        self._facts = None
        self._skills = None

    def evidence(self, role):
        previous = self._role_match
        if previous is None or previous[0] != role:
            self._role_match = previous = role, sources.evidence(self, role)
        return previous[1]

    def facts(self):
        if self._facts is None:
            self._facts = rules.job_facts(self)
        return self._facts

    def matched_skills(self, key, names, positions, evaluate):
        # Retain a fingerprint and hit positions only. The selected keywords
        # and resume text never become part of a cached provider record.
        previous = self._skills
        if previous is None or previous[0] != key:
            hits = evaluate(self)
            self._skills = key, tuple(positions[hit] for hit in hits)
            return hits
        return [names[i] for i in previous[1]]


class FeedCache:
    """Bound the decoded feed working set. Each store retains its own TTL checks."""

    def __init__(self, max_bytes=192*1024*1024):
        self.max_bytes = max_bytes
        self._size = 0
        self._entries = OrderedDict()
        self._lock = Lock()

    def get(self, read, key, now, ttl):
        with self._lock:
            entry = self._entries.get((read, key))
            if entry is None:
                return None
            record, size = entry
            if not 0 <= now-record["stamp"] < ttl:
                del self._entries[read, key]
                self._size -= size
                return None
            self._entries.move_to_end((read, key))
            return record

    def put(self, read, key, record):
        # The strings dominate memory. Include an allowance for dictionaries,
        # list containers, numeric fields and keyword indexes for each posting.
        size = 1024 + sum(4096 + sum(sys.getsizeof(v) for v in job.values())
                          for job in record["jobs"])
        with self._lock:
            if previous := self._entries.pop((read, key), None):
                self._size -= previous[1]
            if size > self.max_bytes:
                return
            record["jobs"] = [PublicListing(job) for job in record["jobs"]]
            self._entries[read, key] = record, size
            self._size += size
            while self._size > self.max_bytes or len(self._entries) > 256:
                _, (_, removed) = self._entries.popitem(last=False)
                self._size -= removed


DECODED_FEEDS = FeedCache()

def credentials(root):
    data = {}
    path = Path(root) / ".env"
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() in CREDENTIAL_KEYS:
                data[name.strip()] = value.strip().strip("\"'")
    data.update({k: os.environ[k] for k in CREDENTIAL_KEYS if k in os.environ})
    return data

def retry_delay(value, now):
    if value and value.strip().isdigit():
        return max(1, int(value))
    try:
        return max(1, email.utils.parsedate_to_datetime(value).timestamp()-now)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return 900

def acquire_slot(host, deadline, read):
    while True:
        with HOST_LOCK:
            now = time.time()
            backoff = float(read("retry/"+host, 0))
            if backoff > now:
                raise FeedError("Provider backoff until "+time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(backoff)))
            wait = HOST_SLOTS.get(host, 0) - time.monotonic()
            if wait <= 0:
                HOST_SLOTS[host] = time.monotonic() + MIN_PAUSE.get(host, .2)
                return
        if time.monotonic()+wait >= deadline:
            raise FeedError("Source time limit reached while waiting for provider")
        time.sleep(wait)

def fetch_json(client, url, params, deadline, read, write, headers=None):
    host = urlsplit(url).hostname
    # Initialise TLS before reserving a provider slot, otherwise the first
    # requests may all leave together after waiting for the same HTTP client.
    if isinstance(client, SearchClient):
        client = client.ready()
    acquire_slot(host, deadline, read)
    left = deadline-time.monotonic()
    if left <= 0:
        raise FeedError("Source time limit reached")
    try:
        with client.stream("GET", url, params=params, headers=headers,
                           timeout=min(6, left), follow_redirects=False) as response:
            status = response.status_code
            if status == 429 or response.headers.get("Retry-After") and status in (403, 503):
                now = time.time()
                write("retry/"+host, now+retry_delay(response.headers.get("Retry-After"), now))
                raise FeedError(f"HTTP {status}; Retry-After/backoff recorded")
            if status >= 400:
                if status >= 500:
                    write("retry/"+host, time.time()+60)
                raise FeedError(f"HTTP {status}")
            if not 200 <= status < 300:
                raise FeedError(f"HTTP {status}; redirects blocked")
            content = bytearray()
            for chunk in response.iter_bytes():
                if time.monotonic() >= deadline:
                    raise FeedError("Source time limit reached")
                if len(content)+len(chunk) > MAX_BODY:
                    raise FeedError("Response exceeds size limit")
                content.extend(chunk)
            return json.loads(content, parse_constant=lambda token: None)
    except httpx.TimeoutException as exc:
        raise FeedError("Network timeout") from exc
    except httpx.RequestError as exc:
        reason = type(exc).__name__
        # Exclude the URL and credential-bearing query string from diagnostics.
        context = str(exc).lower()
        if "certificate_verify_failed" in context:
            reason = "TLS certificate verification failed"
        elif "actively refused" in context or "10061" in context:
            reason = "Connection refused"
        elif "getaddrinfo failed" in context:
            reason = "DNS lookup failed"
        raise FeedError(reason) from exc
    except (ValueError, UnicodeError) as exc:
        raise FeedError("Invalid JSON response") from exc

def numeric_amounts(*values):
    return [v for v in values if type(v) in (int, float) and 0 < v < 1e12]

def compensation(currency, period, *values):
    amounts = numeric_amounts(*values)
    period = str(period or "").casefold()
    if amounts and re.fullmatch(r"[A-Z]{3}", str(currency)) and period in rules.PERIODS:
        return dict(currency=currency, amounts=sorted(set(amounts)), period=period)
    return None

def record(source, source_id, title, company, url, locations, *, description="", date=0, mode="", kind="", **details):
    if not rules.safe_link(url) or not sources.clean(title):
        return None
    locs = list(dict.fromkeys(sources.clean(x) for x in locations if x))
    body = sources.clean(description)
    key = hashlib.sha256((source["id"]+str(source_id or url)).encode()).hexdigest()[:18]
    pay = details.get("compensation")
    annual = rules.annual_amounts(pay, pay["currency"]) if pay else []
    return dict(id=key, source_id=str(source_id or url), role=sources.clean(title), company=sources.clean(company) or source["name"],
                source=source["name"], url=url, location=" · ".join(locs), locations=locs, body=body,
                date=sources.timestamp(date), mode=mode, kind=kind, exp=sources.experience(body),
                salary=[pay["currency"], *annual] if annual and pay["period"] in ("annual", "yearly") else [],
                pay="", apply="", brand="", **details)

def from_himalayas(r, s):
    locations = [str(x) for x in r.get("locationRestrictions") or []]
    zones = r.get("timezoneRestrictions") or []
    # The provider may represent unrestricted timezones as every UTC offset.
    tz_limited = 0 < len(set(map(str, zones))) < 24
    job = record(s, r["guid"], r["title"], r["companyName"], r["applicationLink"], locations,
                 description=r.get("description") or r.get("excerpt"), date=r.get("pubDate"), mode="Remote",
                 kind=r.get("employmentType") or "", remote_countries=[c for x in locations if (c := rules.country_code(x))],
                 remote_worldwide=not locations and not tz_limited, remote_timezone_limited=tz_limited,
                 remote_evidence="Himalayas locationRestrictions: "+(", ".join(locations) or "none")+
                                 ("; timezone restrictions: "+", ".join(map(str, zones)) if tz_limited else ""),
                 expiry=sources.timestamp(r.get("expiryDate")), date_kind="updated",
                 attribution_url=r.get("guid") if rules.safe_link(r.get("guid")) else s["url"],
                 compensation=compensation(r.get("currency"), r.get("salaryPeriod"), r.get("minSalary"), r.get("maxSalary")))
    return job

def from_smart(r, s):
    p = r["id"]
    if not re.fullmatch(r"[\w-]{1,90}", str(p), re.ASCII):
        raise ValueError("Invalid posting identifier")
    loc = r.get("location") or {}
    mode = "Remote" if loc.get("remote") else ""
    locations = [", ".join(str(loc[k]) for k in ("city", "region", "country") if loc.get(k))]
    posting_url = "https://jobs.smartrecruiters.com/"+s["board"]+"/"+str(p)
    short = record(s, p, r["name"], r["company"]["name"], posting_url, locations,
                   date=r.get("releasedDate"), mode=mode,
                   countries=[c] if (c := rules.country_code(loc.get("country"))) else [],
                   kind=(r.get("typeOfEmployment") or {}).get("label",""))
    if short:
        short.update(req_id=r.get("jobId"), summary="snippet")
    return short

def smart_detail(job, request, endpoint):
    detail = request(endpoint+"/"+job["source_id"], None)
    sections = (detail.get("jobAd") or {}).get("sections") or {}
    body = sources.clean("\n".join(section.get("text") or "" for section in sections.values() if isinstance(section, dict)))
    if body:
        job.update(body=body, exp=sources.experience(body), summary="")
    job["req_id"] = detail.get("jobId") or job.get("req_id")
    if rules.safe_link(detail.get("postingUrl")):
        job["url"] = detail["postingUrl"]
    return job

def from_adzuna(r, s, market):
    loc = (r.get("location") or {}).get("display_name") or ""
    currency = {"GB":"GBP", "US":"USD", "CA":"CAD", "AU":"AUD", "DE":"EUR", "NL":"EUR", "AT":"EUR",
                "BE":"EUR", "ES":"EUR", "FR":"EUR", "IT":"EUR", "IN":"INR", "SG":"SGD", "NZ":"NZD",
                "MX":"MXN", "BR":"BRL", "ZA":"ZAR", "PL":"PLN"}.get(market)
    pay = None if str(r.get("salary_is_predicted")) == "1" else compensation(
        currency, "annual", r.get("salary_min"), r.get("salary_max"))
    return record(s, r["id"], r["title"], (r.get("company") or {}).get("display_name"), r["redirect_url"], [loc],
                  description=r.get("description"), date=r.get("created"), compensation=pay, countries=[market],
                  attribution_url=s["url"], summary="snippet", kind=r.get("contract_time") or "")

def from_original(p, board, value):
    job = sources.normalize(p, board, value)
    if not job or not rules.safe_link(job["url"]):
        return None
    job["source_id"] = str(value.get("id") or job["url"])
    if p == "gh":
        job["req_id"] = value.get("requisition_id") or value.get("internal_job_id")
        job["location"] = re.sub(r"\s+·\s+", " | ", job["location"])
    elif p == "ash":
        job["locations"] = [item["location"] for item in value.get("secondaryLocations", []) if item.get("location")]
        addr = value.get("address") or {}
        addr = addr.get("postalAddress") or addr
        if c := rules.country_code(addr.get("addressCountry")):
            job["countries"] = [c]
    elif p == "lever":
        job["locations"] = value.get("categories", {}).get("allLocations", [])
        data = value.get("salaryRange") or {}
        pay = compensation(data.get("currency"), data.get("interval"), data.get("min"), data.get("max"))
        if pay:
            job["compensation"] = pay
    elif p == "jobicy":
        job["compensation"] = compensation(value.get("salaryCurrency"), value.get("salaryPeriod"),
                                           value.get("salaryMin"), value.get("salaryMax"))
    elif p == "remotive":
        job["category"] = value.get("category") or ""
    elif p == "remote":
        job["attribution_url"] = job["url"]
    return job

def unpack(raw, key):
    data = raw if key is None else raw[key]
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise FeedError("Unexpected provider response shape")
    return data

def valid_listing(job):
    """Check the fields used by the matcher before sharing a row across searches."""
    if not isinstance(job, dict) or not all(isinstance(job.get(k), str)
            for k in ("id","url","source","role","company","location","mode","kind","body")):
        return False
    if not isinstance(job.get("date"), int) or not isinstance(job.get("expiry") or 0, int):
        return False
    for name in ("locations","countries","remote_countries"):
        values = job.get(name) or []
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            return False
    years = job.get("exp")
    if not isinstance(years, list) or any(not isinstance(year, int) for year in years):
        return False
    pay = job.get("compensation")
    if pay and not (isinstance(pay, dict) and isinstance(pay.get("currency"), str)
                    and isinstance(pay.get("period"), str) and isinstance(pay.get("amounts"), list)
                    and all(type(v) in (float, int) and 0 < v < 1e12 for v in pay["amounts"])):
        return False
    return True

def normalize(rows, transform):
    result = []
    invalid = 0
    for row in rows:
        try:
            item = transform(row)
            if item:
                if valid_listing(item):
                    result.append(item)
                else:
                    invalid += 1
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
            invalid += 1
    if invalid and not result:
        raise FeedError("Provider returned records, but none could be read")
    return result, invalid

def supported_markets(source, q):
    target = rules.target_countries(q)
    provider = set(source["countries"])
    if q.get("scope") == "international":
        provider.discard("IN")
    return sorted(provider & target if target else provider)

def request_shape(source, q):
    p = source["connector"]
    target = rules.target_countries(q)
    roles = [part for part,_,_,_ in sources.plan(q.get("role",""))]
    query = roles[0] if roles else ""
    place = q.get("location", "")
    city = "" if rules.country_code(place) or rules.region_codes(place) else place.split(",")[0]
    if p == "himalayas":
        search = {"q": query, "roles": roles}
        if len(target) == 1:
            search["country"] = next(iter(target))
        if q.get("scope") == "remote_worldwide":
            search["worldwide"] = "true"
        return search
    if p == "sr":
        search = {"q": query if len(roles) == 1 else "", "limit": 50}
        if len(target) == 1:
            search["country"] = next(iter(target))
        return search
    if p == "adzuna":
        return dict(what=query, where=city, markets=supported_markets(source, q), role_count=len(roles))
    return {}

def retrieve(source, q, client, read, write, secrets):
    p, board = source["connector"], source.get("board", "")
    shape = request_shape(source, q)
    deadline = time.monotonic()+23
    records, notes = [], []
    pages = 0

    def request(url, params, headers=None):
        return fetch_json(client, url, params, deadline, read, write, headers)

    def add(rows, transform):
        nonlocal pages
        batch, invalid = normalize(rows, transform)
        records.extend(batch)
        if invalid:
            notes.append(f"{invalid} malformed listings")
        pages += 1

    def paged(url, key, params, transform, advance, headers=None, limit=MAX_PAGES):
        for index in range(limit):
            raw = request(url, params, headers)
            rows = unpack(raw, key)
            add(rows, transform)
            params = advance(raw, rows, params)
            if not params:
                return
        notes.append(f"Pagination capped after {limit} pages")

    try:
        if p == "himalayas":
            headers = {"Authorization":"Bearer "+secrets["HIMALAYAS_API_KEY"]} if secrets.get("HIMALAYAS_API_KEY") else None
            roles = shape.pop("roles")
            if len(roles) > 3:
                notes.append(f"Provider search limited to 3 of {len(roles)} role queries")
            for keyword in roles[:3] or [""]:
                paged(HIMALAYAS, "jobs", {**shape, "q":keyword, "page":1}, lambda r: from_himalayas(r, source),
                      lambda raw, rows, params: dict(params, page=params["page"]+1) if rows else None,
                      headers, limit=1 if len(roles)>1 else MAX_PAGES)
        elif p == "sr":
            endpoint = SMART.format(board)
            paged(endpoint, "content", {**shape, "offset":0}, lambda r: from_smart(r, source),
                  lambda raw, rows, params: dict(params, offset=params["offset"]+len(rows))
                  if rows and params["offset"]+len(rows) < raw["totalFound"] else None)
            matches = [j for j in records if sources.evidence(j, q["role"])[0]]
            if len(matches) > 5:
                notes.append(f"Descriptions checked for 5 of {len(matches)} title matches")
            for job in matches[:5]:
                try:
                    smart_detail(job, request, endpoint)
                except FeedError as exc:
                    notes.append("Description retrieval stopped: "+str(exc))
                    break
        elif p == "adzuna":
            # Country-specific queues share the same time and provider budgets.
            if shape["role_count"] > 1:
                notes.append("Provider limited to the first role query")
            for market in shape["markets"]:
                params = {k:v for k,v in shape.items() if v and k not in {"markets","role_count"}}
                params.update(app_id=secrets["ADZUNA_APP_ID"], app_key=secrets["ADZUNA_APP_KEY"], results_per_page=30)
                for number in range(1, MAX_PAGES+1):
                    try:
                        raw = request(ADZUNA.format(market.lower(), number), params)
                        rows = unpack(raw, "results")
                        add(rows, lambda r: from_adzuna(r, source, market))
                        if not rows or number*30 >= raw["count"]:
                            break
                    except FeedError as exc:
                        notes.append(market+": "+str(exc))
                        if "backoff" in str(exc).lower() or time.monotonic() >= deadline:
                            raise
                        break
                else:
                    notes.append(market+": pagination capped")
        else:
            url = sources.URLS[p].format(board)
            transform = lambda r: from_original(p, board, r)
            if p == "lever":
                paged(url, None, {"mode":"json", "limit":100, "skip":0}, transform,
                      lambda raw, rows, params: dict(params, skip=params["skip"]+len(rows)) if len(rows) >= 100 else None)
            elif p == "jobicy":
                paged("https://jobicy.com/api/jobs", "jobs", {"count":100}, transform,
                      lambda raw, rows, params: dict(params, cursor=raw["nextCursor"]) if raw.get("nextCursor") else None)
            elif p == "arbeit":
                paged(url, "data", {"page":1}, transform,
                      lambda raw, rows, params: dict(page=params["page"]+1) if (raw.get("links") or {}).get("next") else None)
            else:
                key = None if p == "remote" else "jobs"
                data = unpack(request(url, None), key)
                if p == "remote":
                    data = [r for r in data if "legal" not in r]
                add(data, transform)
    except (FeedError, KeyError, ValueError, TypeError, AttributeError) as exc:
        error = str(exc) if isinstance(exc, FeedError) else "Unexpected provider response shape"
        if not pages:
            raise FeedError(error) from exc
        notes.append(error)
    if not pages:
        raise FeedError("; ".join(notes) or "No provider request succeeded")
    records = list({(j["source_id"],j["url"]):j for j in records}.values())
    for job in records:
        job["source_key"] = source["id"]
    return records, list(dict.fromkeys(notes))

def saved_response(source, q, client, read, write, secrets):
    if source["connector"] != "remotive":
        return _saved_response(source,q,client,read,write,secrets)
    with REMOTIVE_CACHE_LOCK:
        # All views share the same public feed and provider refresh window.
        base = dict(source,id="remotive",name="Remotive")
        records,notes,status,stamp,error = _saved_response(base,q,client,read,write,secrets)
    if source.get("feed_category"):
        category = source["feed_category"].casefold().replace(" ","-")
        aliases = {"software-dev":"software-development","data":"data-and-analytics","business":"business-development"}
        category = aliases.get(category,category)
        records = [dict(j,source_key=source["id"]) for j in records
                   if j.get("category","").casefold().replace("&","and").replace(" ","-") == category]
    return records,notes,status,stamp,error

def cache_key(source, q):
    shape = request_shape(source, q)
    # SmartRecruiters details are selected using the local roles even when the
    # provider query is empty for multiple roles. Distinguish those cache entries.
    if source["connector"] == "sr" and not shape["q"]:
        shape["detail_roles"] = q["role"].casefold()
    cache_id = hashlib.sha256(json.dumps(shape, sort_keys=True).encode()).hexdigest()[:20]
    source_id = "remotive" if source["connector"] == "remotive" else source["id"]
    return "global-feed/"+source_id+"/"+cache_id

def search_order(queue, q, read, now):
    """Serve memory hits first, then overlap the different providers' waits."""
    ready = []
    groups = {}
    for source in queue:
        if source.get("ttl") and DECODED_FEEDS.get(read, cache_key(source, q), now, cache_window(source, q)) is not None:
            ready.append(source)
        else:
            groups.setdefault(source["connector"], []).append(source)
    yield from ready
    # Start large board collections early without filling every thread with
    # workers sleeping on the same host. Final source rank is independent.
    for wave in zip_longest(*sorted(groups.values(), key=len, reverse=True)):
        yield from (source for source in wave if source is not None)

def cache_window(source, q):
    ttl = source["ttl"]
    return max(ttl, min(86400, 4*ttl)) if q.get("cached_only") else ttl

def _saved_response(source, q, client, read, write, secrets):
    now = int(time.time())
    key = cache_key(source, q)
    window = cache_window(source, q)
    cached = DECODED_FEEDS.get(read, key, now, window)
    if cached is None:
        try:
            cached = read(key, {})
        except (ValueError, TypeError):
            cached = {}
        if not (isinstance(cached, dict) and isinstance(cached.get("stamp"), int)
                and 0 < cached["stamp"] <= now and isinstance(cached.get("jobs"), list)
                and isinstance(cached.get("notes"), list) and all(isinstance(n, str) for n in cached["notes"])
                and all(valid_listing(j) and rules.safe_link(j["url"]) for j in cached["jobs"])):
            cached = {}
        if cached and now - cached["stamp"] < window:
            DECODED_FEEDS.put(read, key, cached)
    if cached and now - cached["stamp"] < source["ttl"]:
        return cached["jobs"], cached["notes"], "cached", cached["stamp"], None
    usable_stale = cached and now-cached["stamp"] < min(86400, 4*source["ttl"])
    if q.get("cached_only"):
        if usable_stale:
            return cached["jobs"], cached["notes"], "stale cache", cached["stamp"], "Refresh for current listings"
        return [], [], "skipped", 0, "No recent cached listings for this search"
    try:
        jobs, notes = retrieve(source, q, client, read, write, secrets)
    except FeedError as exc:
        if usable_stale:
            return cached["jobs"], cached["notes"], "stale cache", cached["stamp"], str(exc)
        return [], [], "failed", 0, str(exc)
    record = dict(stamp=now, jobs=jobs, notes=notes)
    write(key, record)
    DECODED_FEEDS.put(read, key, record)
    return record["jobs"], notes, "live", now, None
