"""Location, eligibility, compensation, matching and identity rules."""
import json
from functools import lru_cache
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import sources

COUNTRIES = json.loads(Path(__file__).with_name("countries.json").read_text(encoding="utf-8"))
PRIORITY = "IN US GB CA AU DE NL CH IE SG AE SA QA SE NO DK FI IS NZ LU FR JP AT BE PL PT ES MY".split()
ALIASES = {
    "united states of america": "US", "usa": "US", "u.s.": "US", "u.s.a.": "US",
    "uk": "GB", "u.k.": "GB", "great britain": "GB", "england": "GB",
    "scotland": "GB", "wales": "GB", "uae": "AE", "u.a.e.": "AE",
    "deutschland": "DE", "nederland": "NL", "holland": "NL", "schweiz": "CH",
    "suisse": "CH", "osterreich": "AT", "espana": "ES", "ksa": "SA",
    "eire": "IE", "bharat": "IN", "south korea": "KR",
}
CITIES = {
    "IN": "Chennai|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Delhi|New Delhi|Noida|Gurugram|Gurgaon|Kolkata|Kochi|Coimbatore|Jaipur|Ahmedabad|Indore|Chandigarh|Surat|Thiruvananthapuram",
    "DE": "Berlin|Munich|München|Hamburg|Frankfurt|Stuttgart|Cologne|Köln|Düsseldorf",
    "SG": "Singapore", "AE": "Dubai|Abu Dhabi|Sharjah", "CH": "Zurich|Zürich|Geneva|Basel|Bern|Lausanne",
    "GB": "London|Manchester|Edinburgh|Bristol|Glasgow|Leeds|Birmingham",
    "CA": "Toronto|Vancouver|Montréal|Montreal|Ottawa|Calgary|Waterloo|Edmonton",
    "AU": "Sydney|Melbourne|Brisbane|Perth|Canberra|Adelaide",
    "US": "San Francisco|New York|Seattle|Boston|Austin|Chicago|Los Angeles|Denver|Atlanta",
    "NL": "Amsterdam|Rotterdam|Utrecht|Eindhoven|The Hague", "IE": "Dublin|Cork",
    "FR": "Paris|Lyon", "SA": "Riyadh|Jeddah", "QA": "Doha", "JP": "Tokyo|Osaka",
    "SE": "Stockholm|Gothenburg", "DK": "Copenhagen|Aarhus", "NO": "Oslo|Bergen",
    "FI": "Helsinki|Espoo", "IS": "Reykjavík", "NZ": "Auckland|Wellington",
    "LU": "Luxembourg", "AT": "Vienna|Wien", "BE": "Brussels|Bruxelles|Antwerp",
    "PL": "Warsaw|Kraków|Wrocław", "PT": "Lisbon|Lisboa|Porto",
    "ES": "Madrid|Barcelona|Valencia", "MY": "Kuala Lumpur|Penang|Johor Bahru",
}
REGIONS = {
    "north america": {"CA", "US", "MX"},
    "dach": {"DE", "AT", "CH"},
    "benelux": {"BE", "NL", "LU"},
    "nordics": {"DK", "FI", "IS", "NO", "SE"},
    "gcc": {"AE", "SA", "QA", "BH", "KW", "OM"},
    "eu": set("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split()),
    "europe": set("AL AD AT BE BA BG HR CY CZ DK EE FI FR DE GI GR HU IS IE IT XK LV LI LT LU MT MD MC ME NL MK NO PL PT RO SM RS SK SI ES SE CH UA GB VA".split()),
    "latam": set("AR BO BR CL CO CR CU DO EC GT HN MX NI PA PE PR PY SV UY VE".split()),
    "latin america": set("AR BO BR CL CO CR CU DO EC GT HN MX NI PA PE PR PY SV UY VE".split()),
    "africa": set("DZ AO BJ BW BF BI CM CV CF TD KM CG CD DJ EG GQ ER SZ ET GA GM GH GN GW CI KE LS LR LY MG MW ML MR MU MA MZ NA NE NG RW ST SN SC SL SO ZA SS SD TZ TG TN UG ZM ZW".split()),
    "asia": set("BD BT BN KH CN HK IN ID JP KZ KR KG LA MO MY MV MN MM NP PK PH SG LK TW TJ TH TL TM UZ VN".split()),
    "apac": set("AU BN KH CN HK IN ID JP KR LA MY MM NZ PH SG TW TH TL VN".split()),
}
REGIONS["emea"] = REGIONS["europe"] | REGIONS["africa"] | REGIONS["gcc"] | set("IL JO LB TR".split())
REGIONS["eea"] = REGIONS["eu"] | {"IS","LI","NO"}
US_STATES = set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())

def folded(s):
    return "".join(c for c in unicodedata.normalize("NFKD", str(s).casefold())
                   if not unicodedata.combining(c))

NAMES = {**{folded(name): code for code, (_, name) in COUNTRIES.items()}, **ALIASES}
CODES = {code.lower(): code for code in COUNTRIES}
CODES.update({alpha3.lower(): code for code, (alpha3, _) in COUNTRIES.items()})
CITY_INDEX = {folded(city): code for code, items in CITIES.items() for city in items.split("|")}
LOCATIONS = re.compile(r"\s*(?:[;|/\n•·]|\s[–—]\s)\s*")
COUNTRY_PATTERNS = [(name, re.compile(rf"(?<!\w){re.escape(name)}(?!\w)"), code)
                    for name, code in sorted(NAMES.items(), key=lambda pair: -len(pair[0]))
                    if name not in {"in", "us", "chad", "jersey", "georgia", "turkey", "oman"}]
CITY_PATTERNS = [(name, re.compile(rf"(?<!\w){re.escape(name)}(?!\w)"), code) for name,code in CITY_INDEX.items()]
WORLD = re.compile(r"\b(?:worldwide|world-wide|work from anywhere|any country|anywhere in the world|globally)\b", re.I)
LIMITED = re.compile(r"\b(?:only|must be based|must reside|restricted to|eligible countries|within)\b", re.I)

def country_code(value):
    text = folded(value).strip()
    return NAMES.get(text) or CODES.get(text)

def region_codes(value):
    return REGIONS.get(folded(value).strip(), set())

@lru_cache(maxsize=8192)
def location_countries(value):
    """Parse structured locations conservatively, preferring explicit countries."""
    found = set()
    for item in LOCATIONS.split(str(value or "")):
        parts = [re.sub(r"\(.*?\)", "", part).strip() for part in item.split(",")]
        exact = {NAMES[folded(part)] for part in parts if folded(part) in NAMES}
        if exact:
            found.update(exact)
            continue
        if len(parts) > 1 and parts[-1] in US_STATES and (
                parts[0] in CITIES["US"].split("|") or parts[-1] not in {"CA", "DE", "IN", "ID"}):
            found.add("US")
            continue
        if parts and (c := country_code(parts[-1])):
            found.add(c)
            continue
        region = folded(item)
        detected = {code for name,pattern,code in COUNTRY_PATTERNS if name in region and pattern.search(region)}
        if not detected:
            detected = {code for name,pattern,code in CITY_PATTERNS if name in region and pattern.search(region)}
        if not detected and sources.in_india(item):
            detected.add("IN")
        found.update(detected)
    return frozenset(found)

def location_options(job):
    return list(dict.fromkeys(x for x in [*(job.get("locations") or []), job.get("location")] if x))

PATTERNS = {
    "sponsorship": r"(?:visa|immigration|employment|work (?:permit|visa)) sponsor(?:ship|ing)?|sponsor(?:ship|ing)? (?:a |an |your )?(?:visa|work permit)",
    "relocation": r"relocation (?:support|assistance|package|allowance|expenses|benefits|costs)|relocation (?:is |will be )?(?:available|provided|offered|supported)|(?:offer|provide|support|cover)\w* relocation",
    "permit": r"work permit (?:support|assistance|processing|help)|(?:assist|help|support)\w* (?:with )?(?:a |your )?work permit",
    "authorization": r"(?:already |currently )?(?:be )?(?:legally )?authori[sz]ed to work|(?:existing|valid|current) (?:work (?:authorization|permit)|right to work)|(?:must|required to) have (?:the )?right to work",
    "international": r"international (?:applicants|candidates|applications)|(?:applicants|candidates|applications) (?:from )?abroad|applications? from overseas",
}
ELIGIBILITY_PATTERNS = {key: re.compile(pattern, re.I) for key, pattern in PATTERNS.items()}
# Every supported statement must include at least one of these short stems.
# Most descriptions contain none, so avoid running five full regexes over them.
ELIGIBILITY_HINTS = {
    "sponsorship": ("sponsor",),
    "relocation": ("relocation",),
    "permit": ("work permit",),
    "authorization": ("authori", "work permit", "right to work"),
    "international": ("international", "abroad", "overseas"),
}
REMOTE_TERMS = re.compile(r"\b(remote(?:ly)?|work from|based|reside|timezone|time zone)\b", re.I)
REMOTE_HINTS = ("remote", "work from", "based", "reside", "timezone", "time zone")
NEGATIVE = re.compile(r"\b(?:no|not|never|cannot|can't|unable|without|unavailable|ineligible|won't|will not|do(?:es)? not|neither|unfortunately)\b", re.I)
CONDITIONAL = re.compile(r"\b(?:may|might|subject to|case.by.case|depending|eligible for|where applicable|considered for)\b", re.I)
AFFIRM = re.compile(r"\b(?:provide[sd]?|offer(?:ed|s)?|available|eligible|assist(?:ance)?|welcome[sd]?|accepted?|support(?:ed|s)?|cover(?:ed|s)?|must|required|necessary|sponsor(?:ed|s)?)\b", re.I)
CLAUSE = re.compile(r"[.!?;\n]+(?:\s|$)|\s+(?:but|however|whereas)\s+", re.I)

def eligibility(job):
    body = job.get("body", "")
    remote = job.get("mode", "").casefold() == "remote"
    text = body.casefold()
    active = [key for key, hints in ELIGIBILITY_HINTS.items() if any(hint in text for hint in hints)]
    out = {key: {"value":"unknown", "evidence":""} for key in PATTERNS}
    remote_body = remote and any(hint in text for hint in REMOTE_HINTS)
    if active or remote_body:
        clauses = [s.strip(" •") for s in CLAUSE.split(body) if s.strip()]
    if active:
        searchable = [(clause,clause.casefold()) for clause in clauses]
    for key in active:
        votes = []
        for clause, lower in searchable:
            if not any(hint in lower for hint in ELIGIBILITY_HINTS[key]):
                continue
            for match in ELIGIBILITY_PATTERNS[key].finditer(clause):
                vicinity = clause[max(0, match.start()-45):match.end()+65]
                if NEGATIVE.search(vicinity):
                    value = "no"
                elif CONDITIONAL.search(vicinity):
                    value = "conditional"
                elif AFFIRM.search(vicinity):
                    value = "yes"
                else:
                    continue
                votes.append((value, clause[:350]))
        states = {value for value, _ in votes}
        out[key] = {"value": "conditional" if len(states) > 1 else votes[0][0] if votes else "unknown",
                    "evidence": " / ".join(dict.fromkeys(text for _, text in votes))[:500]}
    if not remote:
        out["remote_worldwide"] = {"value":"unknown", "evidence":""}
        out["remote_india"] = {"value":"unknown", "evidence":""}
        return out
    loc = " | ".join(location_options(job))
    rule_clauses = [c for c in clauses if REMOTE_TERMS.search(c)] if remote_body else []
    remote_text = loc + "\n" + "\n".join(rule_clauses)
    restricted = set(job.get("remote_countries") or [])
    restricted.update(location_countries(loc))
    restricted.update(CODES[code.casefold()] for code in re.findall(r"\(([A-Z]{2,3})\)", loc)
                      if code.casefold() in CODES)
    folded_loc = folded(loc)
    for label, codes in REGIONS.items():
        if re.search(rf"\b{re.escape(label)}\b", folded_loc):
            restricted.update(codes)
    text_limits = [c for c in [loc, *rule_clauses] if LIMITED.search(c) or
                   re.search(r"\b(?:excluding|except|not (?:available|open) in)\b", c, re.I)]
    for clause in text_limits:
        restricted.update(location_countries(clause))
        folded_clause = folded(clause)
        for label,codes in REGIONS.items():
            if re.search(rf"\b{re.escape(label)}\b", folded_clause):
                restricted.update(codes)
        restricted.update(CODES[code.casefold()] for code in re.findall(r"\b[A-Z]{2,3}\b", clause)
                          if code.casefold() in CODES and code not in {"UTC", "EST", "PST", "CET", "CEO"})
    excluded_india = any(re.search(r"\b(?:excluding|except|not (?:available|open) in)\s+India\b", c, re.I)
                         for c in text_limits)
    timezone_limited = bool(job.get("remote_timezone_limited"))
    geo_limited = bool(job.get("remote_countries") or
                       (restricted and (not WORLD.search(loc) or text_limits)))
    text_world = any(WORLD.search(c) and not NEGATIVE.search(c) for c in [loc, *rule_clauses])
    worldwide = remote and not geo_limited and not timezone_limited and not text_limits and (
        job.get("remote_worldwide") is True or text_world)
    india = remote and not excluded_india and (worldwide or ("IN" in restricted and not timezone_limited))
    evidence = job.get("remote_evidence") or remote_text.strip()[:350]
    out["remote_worldwide"] = {"value": "yes" if worldwide else "no" if remote and (geo_limited or timezone_limited)
                               else "unknown", "evidence": evidence if remote else ""}
    out["remote_india"] = {"value": "yes" if india else "no" if remote and (excluded_india or geo_limited and "IN" not in restricted)
                           else "conditional" if remote and timezone_limited and "IN" in restricted else "unknown",
                           "evidence": evidence if remote else ""}
    return out

PERIODS = {"annual": 1, "yearly": 1, "monthly": 12, "fortnightly": 26,
           "weekly": 52, "daily": None, "hourly": None}

def annual_amounts(pay, currency, rates=None):
    if not pay or (factor := PERIODS.get(pay.get("period"))) is None:
        return []
    original = pay["currency"]
    values = [float(n) * factor for n in pay["amounts"]]
    if original == currency:
        return values
    if not rates or currency != "INR":
        return []
    rate = rates.get("rates", {}).get(original)
    return [n * rate for n in values] if rate else []

CURRENCY_CODES = ("AED AUD BGN BRL CAD CHF CNY CZK DKK EUR GBP HKD HUF IDR ILS INR ISK JPY KRW "
                  "MXN MYR NGN NOK NZD PHP PLN QAR RON SAR SEK SGD THB TRY TWD USD VND ZAR").split()
CURRENCY_TOKENS = {"₹":"INR", "€":"EUR", "£":"GBP", "US$":"USD", "CA$":"CAD", "C$":"CAD",
                   "AU$":"AUD", "A$":"AUD", "NZ$":"NZD", "S$":"SGD", "HK$":"HKD", "JP¥":"JPY"}
PAY_MARKS = "|".join(map(re.escape,[*CURRENCY_CODES,*CURRENCY_TOKENS]))
AMOUNT = r"(\d+(?:[,.]\d{3})*(?:\.\d+)?(?:\s*[kK])?)"
PAY_PATTERN = re.compile(rf"(?<!\w)({PAY_MARKS})\s*{AMOUNT}(?:\s*(?:–|—|-|\bto\b)\s*(?:{PAY_MARKS})?\s*{AMOUNT})?")
PAY_CONTEXT = re.compile(r"\b(salary|base pay|salary range|compensation|pay range|rémunération|gehalt|vergütung|salario)\b",re.I)
PAY_HINTS = ("salary", "base pay", "compensation", "pay range", "rémunération", "gehalt", "vergütung", "salario")
PERIOD_PATTERN = re.compile(r"(?:/|\bper\b|\ba\b)\s*(hour|hr|day|week|fortnight|month|year)\b|\b(hourly|daily|weekly|fortnightly|monthly|annually|annual|yearly)\b",re.I)
MATCH_PERIOD = {"hr":"hourly", "hour":"hourly", "day":"daily", "week":"weekly", "fortnight":"fortnightly",
                "month":"monthly", "year":"annual", "annually":"annual"}

def advertised_compensation(job, countries):
    label = job.get("pay","")
    if not label:
        body = job.get("body","").casefold()
        if not any(hint in body for hint in PAY_HINTS):
            return None
    lines = [label] if label else [line for line in job.get("body","").splitlines() if PAY_CONTEXT.search(line)]
    for line in lines:
        if countries == {"US"}:
            line = re.sub(r"(?<!\w)\$(?=\s*\d)", "US$", line)
        match = PAY_PATTERN.search(line)
        if not match:
            continue
        currency = CURRENCY_TOKENS.get(match[1],match[1])
        period = PERIOD_PATTERN.search(line[max(0,match.start()-45):match.end()+70])
        if period:
            field = (period[1] or period[2]).casefold()
            field = MATCH_PERIOD.get(field,field)
        else:
            field = "annual" if label and job.get("salary") and job["salary"][0] == currency else "unknown"
        amounts = []
        for value in match.groups()[1:]:
            if value:
                value = value.replace(",","").casefold().strip()
                amounts.append(float(value.rstrip("k")) * (1000 if value.endswith("k") else 1))
        if amounts and max(amounts) < 1e12:
            return dict(currency=currency,amounts=amounts,period=field,original=match[0])
    return None

def job_facts(job):
    """Extract location, compensation and eligibility from a single posting."""
    j = dict(job)
    j["locations"] = location_options(j)
    countries = set(j.get("countries") or [])
    for location in j["locations"]:
        countries.update(location_countries(location))
    j["countries"] = sorted(countries)
    if not j.get("compensation"):
        published = advertised_compensation(j,countries)
        if published:
            j["compensation"] = published
        elif j.get("salary"):
            currency, *amounts = j["salary"]
            evidence = j.get("pay","")+" "+j.get("body","")
            ambiguous_usd = currency == "USD" and "$" in evidence and "USD" not in evidence and countries != {"US"}
            if ambiguous_usd:
                j["salary"]=[]
            else:
                j["compensation"] = {"currency": currency, "amounts": amounts, "period": "annual"}
    j["eligibility"] = eligibility(j)
    return j

def decorate(job, now, rates=None):
    # Merging extra locations or qualifications must not modify feed caches.
    if hasattr(job, "facts"):
        j = dict(job.facts())
        j["eligibility"] = {key:value.copy() for key,value in j["eligibility"].items()}
    else:
        j = job_facts(job)
    converted = annual_amounts(j.get("compensation"), "INR", rates)
    if converted and j["compensation"]["currency"] != "INR":
        j["inr_estimate"] = dict(annual=converted, monthly=[n/12 for n in converted], date=rates["date"])
    j["first_seen"] = j.get("first_seen") or now
    j["last_checked"] = j.get("last_checked") or now
    return j

def target_countries(q):
    parsed = set(q.get("countries") or [])
    scope = q.get("scope", "worldwide")
    if scope in {"india", "remote_india"}:
        return {"IN"}
    if scope == "countries":
        return parsed
    place = q.get("location", "")
    return {code} if (code := country_code(place)) else region_codes(place) or location_countries(place)

def reject(j, q, rates=None):
    scope = q.get("scope", "worldwide")
    countries = set(j.get("countries", ()))
    target = target_countries(q)
    allow_unknown = q.get("unknown_location", False)
    eligibility = j["eligibility"]
    if scope.startswith("remote_"):
        if j["mode"].casefold() != "remote":
            return "location"
        flag = eligibility[scope]["value"]
        if flag != "yes" and not (q.get("unknown_eligibility") and flag == "unknown"):
            return "eligibility"
    elif scope == "international" and (countries == {"IN"} or not countries and not allow_unknown):
        # Verified worldwide remote postings reach countries outside India.
        if eligibility["remote_worldwide"]["value"] != "yes":
            return "location"
    if scope == "international" and target == {"IN"}:
        return "location"
    if target and not countries.intersection(target) and not scope.startswith("remote_"):
        if not (not countries and allow_unknown or eligibility["remote_worldwide"]["value"] == "yes"):
            return "location"
    place = q.get("location", "").strip()
    if place and not country_code(place) and not region_codes(place):
        city = place.split(",")[0]
        if not any(sources.terms(city) <= sources.terms(location + " " + j["mode"])
                   for location in j["locations"] or [""]):
            if not (not countries and allow_unknown):
                return "location"
    for param in ("sponsorship", "relocation", "remote_worldwide", "remote_india"):
        expected = q.get(param)
        if expected and eligibility[param]["value"] != expected:
            if not (q.get("unknown_eligibility") and eligibility[param]["value"] == "unknown"):
                return "eligibility"
    if not q.get("early_career") and re.search(r"\b(interns?|internship|apprentice(ship)?|hiring challenge)\b",
                                               j["role"]+" "+j.get("kind", ""), re.I):
        return "role"
    years = q.get("years")
    exp = j["exp"]
    if years is not None:
        if not exp and not q["unknown"]:
            return "unknown"
        if exp and (years < exp[0] or len(exp) > 1 and years > exp[-1]):
            return "experience"
    if q.get("salary"):
        values = annual_amounts(j.get("compensation"), q["currency"], rates)
        if not values and not q["unknown"]:
            return "unknown"
        if values and max(values) < q["salary"]:
            return "salary"
    if q.get("mode") and q["mode"].casefold() != j["mode"].casefold():
        return "mode"
    if q.get("source") and q["source"] not in {j.get("source"), j.get("source_key")}:
        return "source"
    if q.get("days"):
        now = time.time()
        if (j.get("date_kind") == "updated" or not j.get("date")
                or not now-q["days"]*86400 <= j["date"] <= now):
            return "date"
    return ""

def profile_hits(j, skill_terms):
    if not skill_terms:
        return []
    body_terms = sources.terms(j["role"] + " " + j.get("body", ""))
    return [skill for skill,terms in skill_terms.items() if terms and terms <= body_terms]

def match_score(j, role_points, profile, q, rates, *, matched=None):
    skills = q.get("resume_keywords", []) if q.get("resume_only") else profile.get("skills", [])
    if matched is None:
        matched = j["resume_hits"] if q.get("resume_only") else profile_hits(j,{s:sources.terms(s) for s in skills})
    years = q.get("years") if q.get("years") is not None else profile.get("years")
    exp = j["exp"]
    pay = annual_amounts(j.get("compensation"), q["currency"], rates)
    preferred = target_countries(q) or location_countries(profile.get("location", ""))
    eligible = j["eligibility"]
    required = q.get("sponsorship")
    sponsorship = 5 if not required else {"yes": 10, "conditional": 5, "unknown": 5, "no": 0}[eligible["sponsorship"]["value"]]
    location = 8 if not preferred or not j["countries"] else 3
    if preferred.intersection(j["countries"]) or eligible["remote_worldwide"]["value"] == "yes" or (
            "IN" in preferred and eligible["remote_india"]["value"] == "yes"):
        location = 15
    components = {
        "role": round(role_points * 40 / 4),
        "skills": round(20 * len(matched)/len(skills)) if skills else 10,
        "experience": 8 if years is None or not exp else 15 if years >= exp[0] and (len(exp) == 1 or years <= exp[-1]) else 0,
        "location": location,
        "sponsorship": sponsorship,
        "pay": 5 if not q.get("salary") or not pay else 10 if max(pay) >= q["salary"] else 0,
    }
    return sum(components.values()), components, matched, [s for s in skills if s not in matched]

def safe_link(url):
    try:
        p = urlsplit(url)
        host = (p.hostname or "").rstrip(".")
        return (p.scheme == "https" and "." in host and p.username is None and p.password is None
                and p.port in (None,443) and not re.search(r"[\x00-\x1f\\]",url)
                and not host.endswith((".localhost",".local",".internal",".home.arpa"))
                and not re.fullmatch(r"[0-9.]+",host) and not any(c in host for c in "%: "))
    except (ValueError, TypeError, AttributeError):
        return False

def identities(job):
    link = urlsplit(job["url"])
    params = [(k, v) for k, v in parse_qsl(link.query, keep_blank_values=True)
              if not k.startswith("utm_") and k.lower() not in {"trk", "source", "ref", "gh_src", "lever-source"}]
    yield ("url", urlunsplit((link.scheme, link.netloc.lower(), link.path.rstrip("/"), urlencode(sorted(params)), "")))
    if job.get("source_id"):
        yield ("source", job.get("source_key", job["source"]), str(job["source_id"]))
    if job.get("req_id") and job["company"] and job["company"] != "Undisclosed employer":
        yield ("req", folded(job["company"]), str(job["req_id"]).casefold())
