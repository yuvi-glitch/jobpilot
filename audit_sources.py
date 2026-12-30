"""Audit built-in sources without touching Jobpilot's database or credentials."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape
import json
import re
import time
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from job_connectors import FeedError, retrieve, USER_AGENT
from search_rules import decorate, safe_link
from source_registry import AUDIT_PATH, inventory, read_audit

EXAMPLE_SEARCHES = {
    "indeed-india":"https://in.indeed.com/jobs?"+urlencode({"q":"Data Engineer","l":"Chennai"}),
    "indeed":"https://www.indeed.com/jobs?"+urlencode({"q":"Data Engineer","l":"Canada"}),
    "linkedin-india":"https://www.linkedin.com/jobs/search/?"+urlencode({"keywords":"Data Engineer","location":"Chennai, India"}),
    "linkedin":"https://www.linkedin.com/jobs/search/?"+urlencode({"keywords":"Data Engineer","location":"Germany"}),
    "naukri":"https://www.naukri.com/data-engineer-jobs-in-chennai",
    "google-jobs":"https://www.google.com/search?"+urlencode({"q":"Data Engineer jobs Chennai","udm":"8"}),
}

def check_link(row, client):
    url = row["url"]
    host = urlsplit(url).hostname.removeprefix("www.")
    for _ in range(3):
        try:
            with client.stream("GET", url, timeout=5, follow_redirects=False) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("Location", ""))
                    new_host = (urlsplit(url).hostname or "").removeprefix("www.")
                    if not safe_link(url) or (new_host != host and not new_host.endswith("."+host)
                                             and not host.endswith("."+new_host)):
                        return "redirect requires review"
                    continue
                if response.status_code != 200:
                    return "HTTP "+str(response.status_code)
                contents = bytearray()
                for data in response.iter_bytes():
                    contents.extend(data)
                    if len(contents) >= 48_000:
                        break
                title = re.search(rb"<title[^>]*>(.*?)</title>", contents, re.I | re.S)
                label = unescape(title[1].decode("utf-8", errors="replace")) if title else ""
                label = " ".join(label.split())[:150]
                if re.search(r"access denied|just a moment|verify you|captcha|domain for sale|page not found|404", label, re.I):
                    return "interstitial: "+label
                return "reachable: "+label if label else "HTTP 200; identity unconfirmed"
        except httpx.HTTPError as exc:
            return type(exc).__name__
    return "redirect limit"

def audit(include_links, selected=()):
    rows = inventory()
    previous = read_audit()
    if selected:
        rows = {k:v for k,v in rows.items() if k in selected}
    state = {}
    now = int(time.time())

    def check(row, client):
        evidence = dict(previous.get(row["id"], {}))
        if include_links and row.get("url") and (row["method"] in {"link", "link + import", "platform"} or row.get("employer")):
            evidence.update(link_tested=now, link_status=check_link(row, client))
            if link := EXAMPLE_SEARCHES.get(row["id"]):
                evidence.update(example_search=link, example_status=check_link(dict(url=link),client))
        if row.get("connector") and row["connector"] != "adzuna":
            evidence["last_tested"] = now
            try:
                jobs, notes = retrieve(row, dict(role="", scope="worldwide"), client,
                                       lambda key, default: state.get(key, default), state.__setitem__, {})
                jobs = [decorate(j, now) for j in jobs if not j.get("expiry") or j["expiry"] > now]
                evidence.update(last_success=now, audit_error="; ".join(notes))
                if jobs:
                    evidence.update(sample_url=jobs[0]["url"],
                                    observed_countries=sorted({c for j in jobs for c in j["countries"]}),
                                    observed_locations=sorted({loc for j in jobs for loc in j["locations"]}),
                                    sampled=len(jobs))
                else:
                    evidence["audit_error"] = "Valid response, no current readable listings"
            except FeedError as exc:
                evidence["audit_error"] = str(exc)
        if evidence:
            print(row["id"], evidence.get("sampled", 0), evidence.get("audit_error", ""), evidence.get("link_status", ""), flush=True)
        return row["id"], evidence

    with httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=False) as client:
        with ThreadPoolExecutor(max_workers=8) as pool:
            updated = dict(pool.map(lambda row: check(row, client), rows.values()))
    data = {**previous, **{k:v for k,v in updated.items() if v}}
    AUDIT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print(datetime.now(timezone.utc).date(), len(data), "source records audited")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--links", action="store_true", help="Also check built-in interactive links.")
    parser.add_argument("--only", nargs="+", default=[], help="Limit the audit to these source IDs.")
    args=parser.parse_args()
    audit(args.links,args.only)
