"""Search orchestration, proof, deduplication and local notification state."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import hashlib
import time

import httpx

import job_connectors as feeds
import resume_search
import search_rules as rules
import source_registry as directory
import sources

SUGGESTED = {
    "location":"Chennai, India", "years":4, "target_min":3, "target_max":6,
    "relocation":True, "work_modes":["On-site","Hybrid","Remote"],
    "roles":["Data Engineer","Analytics Engineer","Snowflake Developer","Snowflake Data Engineer","dbt Developer",
             "Cloud Data Engineer","ETL Developer","SQL Developer","BI Engineer","Data Analyst","Business Intelligence Developer"],
    "skills":["SQL","Snowflake","dbt","Python","AWS","GCP","Tableau","Power BI","SAS","ETL","ELT",
              "data warehousing","dimensional modeling","Pandas","NumPy","Excel"],
    "certifications":["SnowPro Core","Google Cloud Associate Cloud Engineer"],
}

def local_profile(read):
    current = read("search-profile", None)
    if current is not None:
        return current
    existing = read("profile", {})
    if not any(existing.get(k) for k in ("first", "last", "email", "phone", "city", "country", "title", "years")):
        return SUGGESTED
    location = ", ".join(p for p in (existing.get("city"), existing.get("country")) if p)
    years = existing.get("years")
    return dict(location=location, years=float(years) if str(years).replace(".", "", 1).isdigit() else None,
                roles=[existing["title"]] if existing.get("title") else [], skills=[], certifications=[],
                relocation=None, work_modes=[], target_min=None, target_max=None)

def applicable(row, q, secrets):
    provider = set(row["countries"])
    target = rules.target_countries(q)
    if q["scope"].startswith("remote_") and row.get("connector") == "adzuna":
        return "skipped", "No explicit remote applicant-eligibility field"
    if target and provider and "*" not in provider and not any(
            country in target for market in provider for country in (rules.region_codes(market) or {market})):
        return "skipped", "Outside selected countries"
    if q["scope"] == "international" and provider == {"IN"}:
        return "skipped", "India excluded"
    if row.get("early_career") and not q["early_career"]:
        return "skipped", "Early-career sources require opt-in"
    if row.get("connector") == "adzuna" and not all(secrets.get(k) for k in ("ADZUNA_APP_ID", "ADZUNA_APP_KEY")):
        return "missing credentials", "Set ADZUNA_APP_ID and ADZUNA_APP_KEY in .env"
    if row.get("connector") and not row["enabled"]:
        return ("untested" if not row.get("verified") and not row.get("custom") else "skipped",
                row.get("audit_error") or row.get("reason") or "Disabled in Settings")
    method = row["method"]
    if method == "retired":
        return "retired", row.get("reason", "")
    if method == "platform":
        return "platform only", "Search runs against individual configured employer boards"
    if method == "private community":
        return "link only", row.get("reason", "")
    if method == "import":
        return "manual import", ""
    if not row.get("connector"):
        if method == "unverified" or not row.get("url"):
            return "unverified", row.get("reason") or "No verified automated route"
        if row.get("link_status", "").startswith(("HTTP 404", "HTTP 410")):
            return "unavailable", row["link_status"]
        return "link only", row.get("reason") or "Search on the provider's site"
    return "", ""

def merge_jobs(items):
    """Unify reliable identities, including records linking two existing groups."""
    groups = {}
    keys = {}
    for rank, job in items:
        identity = list(rules.identities(job))
        candidate_ids = sorted({keys[key] for key in identity if key in keys})
        index = candidate_ids[0] if candidate_ids else len(keys)
        if index not in groups:
            groups[index] = (rank, job, set())
        base_rank, base, aliases = groups[index]
        merging = [(rank, job)]
        for other in candidate_ids[1:]:
            other_rank, other_job, other_keys = groups.pop(other)
            identity.extend(other_keys)
            merging.append((other_rank, other_job))
        for _, extra in merging:
            if extra is base:
                continue
            # A merged posting may have different text, locations or pay. Only
            # these groups need to be evaluated again after partial results.
            base.pop("_decision", None)
            base["locations"] = list(dict.fromkeys(base["locations"] + extra["locations"]))
            base["countries"] = sorted(set(base["countries"] + extra["countries"]))
            base["provenance"] = list({(v["source_key"],v["url"]):v
                                       for v in base["provenance"]+extra["provenance"]}.values())
            base["first_seen"] = min(base["first_seen"], extra["first_seen"])
            base["last_checked"] = max(base["last_checked"], extra["last_checked"])
            # A provider refresh never resets a posting's age. For a
            # cross-posting, use the earliest known publication date.
            posted = [j["date"] for j in (base, extra)
                      if j.get("date") and j.get("date_kind") != "updated"]
            if posted:
                base.update(date=min(posted), date_kind="posted")
            elif extra["date"] > base["date"]:
                base.update(date=extra["date"], date_kind="updated")
            if len(extra.get("body", "")) > len(base.get("body", "")):
                base.update(body=extra["body"], exp=extra["exp"])
            if extra.get("apply") and not base.get("apply") and base["url"] == extra["url"]:
                base["apply"] = extra["apply"]
            if not base.get("mode"):
                base["mode"] = extra["mode"]
            if not base.get("compensation") and extra.get("compensation"):
                base.update({k:extra[k] for k in ("compensation", "salary", "pay", "inr_estimate") if k in extra})
            for name, state in extra["eligibility"].items():
                original = base["eligibility"][name]
                if original["value"] == "unknown":
                    base["eligibility"][name] = state
                elif state["value"] not in ("unknown", original["value"]):
                    base["eligibility"][name] = {"value":"conditional",
                                                 "evidence":original["evidence"]+" / "+state["evidence"]}
        aliases.update(identity)
        keys.update({key:index for key in identity})
    return [(rank, job) for rank, job, _ in groups.values()]

def search(q, *, read, write, imports, sheets, progress, profile, secrets, rates=None):
    started = time.perf_counter()
    first_match_ms = None

    def elapsed_ms():
        return round((time.perf_counter() - started) * 1000)

    now = int(time.time())
    history = read("source-history", {})
    first_seen = read("first-seen", {})
    scoped = directory.registry(read("custom-sources", []), read("boards", []), read("source-enabled", {}), history)
    reports = {}
    queue = []
    for row in scoped:
        key = row["id"]
        status, error = applicable(row, q, secrets)
        reports[key] = {**row, "status":status, "error":error, "retrieved":0, "matched":0, "unique":0, "attempted":False}
        if not status:
            queue.append(row)
    progress(total=len(queue), done=0, items=[])
    partial = {}
    items = []
    other_items = []
    match_identities = set()
    counts = Counter()
    matched_by_source = Counter()
    ranks = {row["id"]:i for i,row in enumerate(queue)}
    resume_only = q.get("resume_only", False)
    keywords = q.get("resume_keywords", [])
    minimum = max(1, q.get("resume_min", 1))
    skill_terms = {} if resume_only else {s:sources.terms(s) for s in profile.get("skills", [])}
    skill_names = tuple(keywords if resume_only else skill_terms)
    skill_key = hashlib.sha256(repr((bool(resume_only), skill_names)).encode()).digest()
    skill_index = {name:i for i,name in enumerate(skill_names)}
    provider_query = {k:q[k] for k in ("role","location","scope","countries","cached_only") if k in q}

    def find_skills(job):
        if resume_only:
            return resume_search.match_keywords(job, keywords)
        return rules.profile_hits(job, skill_terms)

    def prepare(key, raw, freshness, stamp, identity):
        j = rules.decorate(raw, stamp or now, rates)
        j["source_key"] = key
        identifiers = [repr(i) for i in identity]
        j["first_seen"] = min(j["first_seen"], *(first_seen.get(i, j["first_seen"]) for i in identifiers))
        for identity in identifiers:
            first_seen[identity] = j["first_seen"]
        j["freshness"] = freshness
        j["provenance"] = [dict(source=j["source"], source_key=key, source_id=j.get("source_id", j["id"]),
                                url=j["url"], locations=j["locations"], freshness=freshness,
                                last_checked=j["last_checked"])]
        return j

    def evaluate(j, title_points, why, raw=None):
        if not title_points:
            return "role"
        reason = rules.reject(j, q, rates)
        if reason:
            return reason
        # Always recompute merged jobs, which can have longer descriptions.
        if isinstance(raw, feeds.PublicListing):
            hits = raw.matched_skills(skill_key, skill_names, skill_index, find_skills)
        else:
            hits = find_skills(j)
        if resume_only:
            if len(hits) < minimum:
                return "resume"
            j["resume_hits"] = hits
        score, parts, matched, missing = rules.match_score(j, title_points, profile, q, rates, matched=hits)
        if score < q.get("min_match", 0):
            return "score"
        j.update(score=score, why=why, match_parts=parts, matched_skills=matched, missing_skills=missing)
        return ""

    def ingest(key, records, freshness, stamp, rank, done=0):
        nonlocal first_match_ms
        for raw in records:
            if raw.get("expiry") and raw["expiry"] <= now:
                counts["expired"] += 1
                continue
            if isinstance(raw, feeds.PublicListing):
                score, why = raw.evidence(q["role"])
            else:
                score, why = sources.evidence(raw, q["role"])
            identity = set(rules.identities(dict(raw, source_key=key)))
            if not score:
                other_items.append((rank, key, raw, freshness, stamp, identity))
                continue
            match_identities.update(identity)
            j = prepare(key, raw, freshness, stamp, identity)
            items.append((rank, j))
            decision = evaluate(j, score, why, raw)
            if not decision:
                matched_by_source[key] += 1
                if len(partial) < 40:
                    partial.setdefault(j["id"], dict(j))
                if first_match_ms is None:
                    first_match_ms = elapsed_ms()
                    progress(total=len(queue), done=done, items=list(partial.values()))
            j["_decision"] = decision

    for key, batch in imports.items():
        stamp = max((j["imported"] for j in batch), default=now)
        reports.setdefault(key, dict(id=key,name="Local job import",method="import",countries=["*"],url=""))
        reports[key].update(status="manual import", retrieved=len(batch), imported_at=stamp, attempted=False,
                            error="", matched=0, unique=0)
        ingest(key, [dict(j, source_key=key) for j in batch], "imported", stamp, len(queue))
    if partial:
        progress(total=len(queue), done=0, items=list(partial.values()))

    with feeds.SearchClient() as client:
        with ThreadPoolExecutor(max_workers=12) as pool:
            order = feeds.search_order(queue, provider_query, read, now)
            futures = {pool.submit(feeds.saved_response, row, provider_query, client, read, write, secrets):row for row in order}
            for done, task in enumerate(as_completed(futures), 1):
                row = futures[task]
                key = row["id"]
                try:
                    records, notes, freshness, stamp, error = task.result()
                except Exception as exc:
                    records, notes, freshness, stamp, error = [], [], "failed", 0, type(exc).__name__
                current = reports[key]
                blocked = bool(error and error.startswith("Provider backoff until"))
                attempted = not q.get("cached_only") and freshness != "cached" and not blocked
                current.update(retrieved=len(records), attempted=attempted, last_checked=stamp,
                               freshness=freshness, notes=notes, error=error or "; ".join(notes))
                if attempted:
                    remembered = history.setdefault(key, {})
                    remembered["last_tested"] = now
                    if freshness == "live":
                        remembered["last_success"] = stamp
                        valid = [j for j in records if not j.get("expiry") or j["expiry"] > now]
                        if valid:
                            remembered["sample_url"] = valid[0]["url"]
                            remembered["observed_locations"] = sorted({x for j in valid for x in rules.location_options(j)})
                            observed = {c for j in valid for c in j.get("countries", [])}
                            observed.update(c for loc in remembered["observed_locations"]
                                            for c in rules.location_countries(loc))
                            remembered["observed_countries"] = sorted(observed)
                    current.update(remembered)
                    current["verified"] = bool(current.get("sample_url"))
                if freshness == "failed":
                    current["status"] = ("skipped" if blocked else
                                         "unavailable" if error in ("HTTP 404","HTTP 410") else "failed")
                elif freshness in ("cached", "stale cache", "skipped"):
                    current["status"] = freshness
                elif notes:
                    current["status"] = "truncated"
                elif not records:
                    current["status"] = "valid zero results"
                else:
                    current["status"] = "live"
                ingest(key, records, freshness, stamp, ranks[key], done-1)
                progress(total=len(queue), done=done, items=list(partial.values()))

    for rank, key, raw, freshness, stamp, identity in other_items:
        if match_identities & identity:
            items.append((rank, prepare(key, raw, freshness, stamp, identity)))
        else:
            counts["role"] += 1
    found = []
    merged = merge_jobs(sorted(items, key=lambda item:item[0]))
    for rank, j in merged:
        reason = j.pop("_decision", None)
        if reason is None:
            reason = evaluate(j, *sources.evidence(j, q["role"]))
        if reason:
            counts[reason] += 1
            continue
        marker = j["source_key"]
        reports[marker]["unique"] += 1
        found.append(j)

    for key, report in reports.items():
        report["matched"] = matched_by_source[key]
        if report["status"] == "live" and not report["matched"]:
            report["status"] = "no matches after filtering"
    counts["duplicate"] = len(items)-len(merged)
    for key in ("location", "role", "experience", "salary", "unknown", "duplicate", "resume"):
        counts.setdefault(key, 0)
    write("first-seen", dict(sorted(first_seen.items(), key=lambda x:x[1], reverse=True)[:60_000]))
    if not q.get("cached_only"):
        write("source-history", history)
    live = [r for r in reports.values() if r["attempted"]]
    okay = [r for r in live if r.get("freshness") == "live"]
    attempted = len(live)
    cached = sum(r["status"] in ("cached","stale cache") for r in reports.values())
    summary = dict(eligible=len(queue), attempted=attempted, succeeded=len(okay), cached=cached,
                   employers=sum(bool(r.get("board") and r.get("enabled")) for r in reports.values()),
                   platforms=len({r["platform"] for r in reports.values() if r.get("platform") and r.get("board")
                                  and r.get("enabled")}))
    report = [[r["name"],r["status"],r["matched"],r["retrieved"],r.get("last_checked") or r.get("imported_at")]
              for r in reports.values() if r.get("attempted") or r.get("freshness") or r.get("retrieved")]
    breakdown = dashboard(found)
    summary.update(elapsed_ms=elapsed_ms(), first_match_ms=first_match_ms)
    return dict(query=q, jobs=found, stamp=now, report=report, coverage=list(reports.values()), summary=summary,
                sample=False, expanded=sources.expanded(q["role"]), rejected=dict(counts), portals=[],
                unreadable=sheets, localCount=sum(len(v) for v in imports.values()), dashboard=breakdown)

def dashboard(jobs):
    dims = {k:Counter() for k in ("country","source","sponsorship","relocation","remote_india","remote_worldwide","match")}
    for j in jobs:
        dims["country"].update(j["countries"] or ["Unknown"])
        dims["source"].update({p["source"] for p in j["provenance"]})
        for key in ("sponsorship","relocation","remote_india","remote_worldwide"):
            dims[key][j["eligibility"][key]["value"]] += 1
        dims["match"]["80–100" if j["score"] >= 80 else "60–79" if j["score"] >= 60 else "0–59"] += 1
    return {k:dict(c.most_common()) for k,c in dims.items()}

def new_matches(search_id, jobs, state, now, *, baseline=False, successful=None):
    known = set(state.get("seen", []))
    seeded = state.get("seeded", False)
    notices = []
    for job in jobs:
        identities = {repr(key) for key in rules.identities(job)}
        for item in job.get("provenance", ()):
            identities.update(repr(key) for key in rules.identities(dict(item, company=job["company"])))
        if seeded and not baseline and not (known & identities):
            notices.append(dict(search_id=search_id, id=job["id"], title=job["role"], company=job["company"],
                                url=job["url"], location=job["location"], stamp=now))
        known.update(identities)
    return dict(seen=sorted(known), seeded=seeded or (bool(jobs) if successful is None else successful),
                checked=now), notices

FX_URL = "https://api.frankfurter.dev/v2/rates"

def exchange_rates(read, write, enabled, *, cached_only=False):
    if not enabled:
        return None
    today = dt.date.today().isoformat()
    saved = read("fx-rates", {})
    def usable(entry):
        return entry if entry.get("rates") and (dt.date.today()-dt.date.fromisoformat(entry["date"])).days <= 14 else None

    if cached_only or saved.get("checked_on") == today:
        return usable(saved)
    try:
        with httpx.Client(headers={"User-Agent":feeds.USER_AGENT}, verify=feeds.tls_context(),
                          follow_redirects=False) as client:
            rows = feeds.fetch_json(client, FX_URL, {"base":"INR"}, time.monotonic()+8, read, write)
        observed = {r["date"] for r in rows if r["base"] == "INR" and r["rate"] > 0}
        newest = max(observed)
        saved = dict(date=newest, rates={r["quote"]:1/r["rate"] for r in rows
                     if r["base"] == "INR" and r["date"] == newest and r["rate"] > 0})
    except (feeds.FeedError, ValueError, TypeError, KeyError):
        pass
    saved["checked_on"] = today
    write("fx-rates", saved)
    return usable(saved)
