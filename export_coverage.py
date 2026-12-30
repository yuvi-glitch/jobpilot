"""Generate the checked-in source directory and public coverage CSV."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.parse import urlsplit

from search_rules import COUNTRIES, PRIORITY
from source_registry import coverage_csv, read_audit, registry

def access(row):
    if row["method"] == "retired":
        return "retired platform"
    if row["method"] == "platform":
        return "platform reference"
    if row["method"] == "credentials":
        return "credential required"
    if row.get("verified"):
        return "verified employer" if row.get("board") else "verified feed"
    if row.get("connector"):
        return "API unavailable or unverified"
    if row["method"] == "import":
        return "local import"
    status = row.get("link_status", "")
    if status.startswith("HTTP 404") or status.startswith("HTTP 410"):
        return "unavailable endpoint"
    if row.get("url") and status.startswith("reachable:") and "Radware" not in status:
        return "reachable manual"
    return "untested or unresolved"

def short_url(url, title="Official site"):
    if url.startswith("https://") and urlsplit(url).hostname:
        return f"[{title}]({url.replace('(', '%28').replace(')', '%29')})"
    return "—"

def cell(text):
    return str(text or "—").replace("|","/").replace("\n"," ")

def generate():
    audit = read_audit()
    rows = registry()
    live_path = Path("LIVE_CHECKS.json")
    live = json.loads(live_path.read_text(encoding="utf-8")) if live_path.exists() else []
    checked = max((entry.get("last_tested",0) or entry.get("link_tested",0) for entry in audit.values()),default=0)
    when = datetime.fromtimestamp(checked,timezone.utc).strftime("%Y-%m-%d UTC") if checked else "Pending"
    counts = Counter(access(r) for r in rows)
    heading = ["# Global sources","",f"Public endpoint audit through {when}.",
               f"The registry maps {sum('original' in r for r in rows)} appendix candidates across {len(rows)} records.",
               "Countries in the directory are intended markets. The employer table uses only locations observed in returned postings.",
               "Global entries may return jobs in a subset of markets. Link checks record reachability and access restrictions.",
               "","| Access | Records |","| --- | ---: |"]
    heading.extend(f"| {label} | {count} |" for label,count in sorted(counts.items()))
    aliases=[r for r in rows if r.get("parent") or r.get("aliases")]
    heading.extend(["",f"{len(aliases)} aliases or regional/related editions are explicitly mapped. Editions retain their own links and original name.",
                    "Employers and source platforms have separate counts.",
                    "","## Priority markets","","The links column counts country-specific directory records. Global and regional sources are excluded from that column.",
                    "","| Country | Country-specific links | Employer boards with observed postings | Live-check matches |","| --- | ---: | ---: | ---: |"])
    for code in PRIORITY:
        local = sum(code in r["countries"] and access(r)=="reachable manual" for r in rows)
        employers = sum(r.get("board") is not None and code in r.get("observed_countries",[]) for r in rows)
        live_matches = sum(r.get("countries",{}).get(code,0) for r in live)
        heading.append(f"| {COUNTRIES[code][1]} ({code}) | {local} | {employers} | {live_matches} |")
    heading.extend(["","Live-check matches are summed across queries, so the same vacancy can contribute to multiple queries.",
                    "","## Verified employer boards","","| Employer | Board | Countries observed | Location samples | Posting |",
                    "| --- | --- | --- | --- | --- |"])
    for row in sorted((r for r in rows if r.get("board") and r.get("verified")),key=lambda r:r["name"].casefold()):
        locs=row.get("observed_locations",[])
        countries=", ".join(row.get("observed_countries",[]))
        listing=short_url(row.get("sample_url",""),"Example")
        sample="; ".join(locs[:8])
        if len(locs)>8:
            sample+=f" (+{len(locs)-8} in CSV)"
        heading.append(f'| {cell(row["name"])} | {cell(row["id"])} | {cell(countries)} | {cell(sample)} | {listing} |')
    heading.extend(["","## Requested live searches","",
                    "| Role | Scope / location | Live attempts | Live successes | Cached | Matches | Timing |",
                    "| --- | --- | ---: | ---: | ---: | ---: | ---: |"])
    for run in live:
        q=run["query"]
        target=q.get("location") or "/".join(q.get("countries",[])) or q["scope"]
        if q.get("sponsorship"):
            target+=" / sponsorship "+q["sponsorship"]
        summary=run.get("summary",{})
        heading.append(f'| {q["role"]} | {target} | {summary.get("attempted","—")} | {summary.get("succeeded","—")} | '
                       f'{summary.get("cached","—")} | {run.get("matches","—")} | {run["seconds"]} s |')
    heading.extend(["","Per-source counts and example posting URLs are in [LIVE_CHECKS.json](LIVE_CHECKS.json).",
                    "The cases share a cache in an isolated test database. Expired listings are removed when the provider supplies an expiry.",
                    "","## Directory","","| Source | Access | Configured markets | Official site / audit outcome |",
                    "| --- | --- | --- | --- |"])
    for row in rows:
        market=", ".join(row["countries"])
        link=short_url(row.get("url",""))
        detail=row.get("link_status","") or row.get("audit_error","") or row.get("reason","")
        name=row.get("original",row["name"])
        if row.get("parent"):
            name+=f' ({row["parent"]} edition or related brand)'
        heading.append(f"| {cell(name)} | {access(row)} | {cell(market)} | {link} · {cell(detail)} |")
    heading.extend(["","## Access and gaps","",
                    "- Greenhouse, Lever, Ashby and SmartRecruiters run against individual employer boards. Board counts do not count their platforms again.",
                    "- Adzuna is optional and requires a server-side ID and key. No live Adzuna results were verified.",
                    "- Results from restricted Indian portals use your browser or explicit local imports. An HTTP 403, a CAPTCHA or a redirect requiring review is kept in the audit.",
                    "- Sources with unknown or ambiguous coverage stay in the directory for follow-up. Locations and applicant eligibility come from listings, never from headquarters.",
                    "- SmartRecruiters and paginated feeds expose caps in search coverage. No jobs found can mean a valid zero, a local filter removed all results, or a provider failed.",
                    "- Markets outside the priority list can be selected. Dedicated local-language, city, national service and sector coverage for every country is still incomplete.",
                    "","Regenerate with `python export_coverage.py`. The live Sources tab can export a CSV of your latest local search."])
    Path("GLOBAL_SOURCES.md").write_text("\n".join(heading)+"\n",encoding="utf-8")
    Path("GLOBAL_SOURCES.csv").write_text(coverage_csv(rows),encoding="utf-8-sig",newline="")

if __name__ == "__main__":
    generate()
