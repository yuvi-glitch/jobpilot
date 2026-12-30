"""Public job feeds. Only configured board identifiers are interpolated into URLs."""
import datetime as dt
from functools import lru_cache
import hashlib
import html
import re
from urllib.parse import urlsplit

PROVIDERS = {'gh':'Greenhouse','ash':'Ashby','lever':'Lever','remote':'Remote OK',
             'remotive':'Remotive','jobicy':'Jobicy','arbeit':'Arbeitnow'}
BOARDS = {
    'gh': 'stripe databricks airbnb coinbase mongodb gitlab okta rubrik newrelic twilio zscaler groww coursera reddit cloudflare elastic figma asana grafanalabs commercetools thetradedesk canonical',
    'ash':'notion linear perplexity ramp openai replit zapier posthog elevenlabs',
    'lever':'fampay dnb cred'
}
URLS = {
 'gh':'https://boards-api.greenhouse.io/v1/boards/{}/jobs?content=true',
 'lever':'https://api.lever.co/v0/postings/{}?mode=json',
 'ash':'https://api.ashbyhq.com/posting-api/job-board/{}?includeCompensation=true',
 'remote':'https://remoteok.com/api',
 'remotive':'https://remotive.com/api/remote-jobs',
 'jobicy':'https://jobicy.com/api/jobs',
 'arbeit':'https://www.arbeitnow.com/api/job-board-api'
}
def boards():
    return [(p,b) for p,v in BOARDS.items() for b in v.split()] + [(p,'') for p in URLS if p not in BOARDS]

def clean(s):
    s=html.unescape(s or '')
    if '<' in s:
        s=re.sub(r'(?is)<(style|script)\b.*?</\1>', '',s)
        s=re.sub(r'(?i)<(?:/?(?:h[1-6]|p|div|ul|ol)|br)\b[^>]*>', '\n',s)
        s=re.sub(r'(?i)<li\b[^>]*>', '\n• ',s)
        s=re.sub(r'<[^>]{1,3500}>','',s)
    s=html.unescape(s)
    return '\n'.join(' '.join(t.split()) for t in s.splitlines() if t.strip())[:24000]

def timestamp(s):
    if type(s) in (int,float):return int(s/1000 if s>10**11 else s)
    try:return int(dt.datetime.fromisoformat(str(s).replace('Z','+00:00')).timestamp())
    except (ValueError,OverflowError):return 0

def experience(text):
    text=text.lower()
    if 'year' not in text and 'yr' not in text:return []
    match=re.search(r'\b(\d{1,2})(?:\s*(?:-|–|to)\s*(\d{1,2}))?\s*\+?\s*(?:years?|yrs?)\b(?:\s+of)?\s+(?!(?:ago|service|history|operation|growth|business|success|old)\b)(?:[\w /,-]{0,50}?(?:experience|working|building|designing|developing|in\b|programming|coding))',text)
    return list(map(int,filter(None,match.groups()))) if match else []

def money(s, *, location=""):
    # Only annual amounts with explicit currency. Never convert USD into INR.
    original=s
    s=s.replace(',','')
    lower=s.lower()
    lakhs = 'lpa' in lower or 'lakh' in lower
    if not lakhs and not any(unit in lower for unit in ('₹','inr','usd','$','€','£')):return []
    if location and in_india(location) and not re.search(r'₹|\b(?:INR|LPA)\b',original,re.I):return []
    if lakhs:
        m=re.search(r'(?i)\b(?:₹|INR\s*)?\s*(\d{1,3}(?:\.\d+)?)\s*(?:lpa|lakhs?)?\s*(?:[-–—]|to)\s*(?:₹|INR)?\s*(\d{1,3}(?:\.\d+)?)\s*(?:lpa|lakhs?)\b',s)
        if m:return ['INR',*[round(100000*float(x)) for x in m.groups()]]
        m=re.search(r'(?i)\b(\d{1,3}(?:\.\d+)?)\s*(?:lpa|lakhs?)\b',s)
        if m:return ['INR',round(float(m[1])*100000)]
    m=re.search(r'(?i)(₹|INR|USD|\$|€|£)\s*(\d{5,8}|\d{2,3}k)\s*(?:[-–—]|to)\s*(?:₹|INR|USD|\$|€|£)?\s*(\d{5,8}|\d{2,3}k)\b(?!\s*(?:/|per\s*)month)',s)
    if m:return [{'₹':'INR','$':'USD','€':'EUR','£':'GBP'}.get(m[1],m[1].upper()),*[int(x.lower().replace('k','000')) for x in m.groups()[1:]]]
    return []

def normalize(p,b,i):
    name={'openai':'OpenAI','posthog':'PostHog','elevenlabs':'ElevenLabs','fampay':'Fam','dnb':'Dun & Bradstreet','cred':'CRED'}.get(b,b.title())
    source=PROVIDERS[p]
    mode=kind=pay=apply=''
    loc=''
    if p=='gh':
        url=i['absolute_url']
        name=i.get('company_name','').removesuffix(' Job Board') or name
        loc=i['location']['name']
        title=i['title']
        date=i.get('first_published') or i['updated_at']
        body=i.get('content')
        if str(i['id']).isdigit():
            apply=f"https://job-boards.greenhouse.io/embed/job_app?for={b}&token={i['id']}"
    elif p=='ash':
        if not i.get('isListed',True):return
        url,title,date,body,loc=i['jobUrl'],i['title'],i['publishedAt'],i['descriptionPlain'],i['location']
        mode=i.get('workplaceType') or ''
        kind=i.get('employmentType') or ''
        apply=i['applyUrl']
        pay=(i.get('compensation') or {}).get('scrapeableCompensationSalarySummary') or ''
    elif p=='lever':
        url,title,date=i['hostedUrl'],i['text'],i['createdAt']
        body=(i.get('description') or '')+''.join('<h3>'+a['text']+'</h3>'+a['content'] for a in i.get('lists',[]))
        loc=i['categories'].get('location','')
        mode=i.get('workplaceType','')
        kind=i['categories'].get('commitment','')
        apply=i['applyUrl']
    elif p=='arbeit':
        name,url,title,date,body,loc=i['company_name'],i['url'],i['title'],i['created_at'],i['description'],i['location']
        if i.get('remote'):mode='Remote'
    elif p=='jobicy':
        name,url,title,date,body,loc=i['companyName'],i['url'],i['jobTitle'],i['pubDate'],i['jobDescription'],i['jobGeo']
        kind=', '.join(i.get('jobType',[]))
        mode='Remote'
        if i.get('salaryPeriod')=='yearly' and i.get('salaryMin') and i.get('salaryMax'):
            pay=f"{i['salaryCurrency']} {i['salaryMin']} – {i['salaryMax']}"
    elif p=='remotive':
        name,url,title,date,body,loc=i['company_name'],i['url'],i['title'],i['publication_date'],i['description'],i['candidate_required_location']
        kind=i.get('job_type','')
        mode='Remote'
        pay=i.get('salary','')
    else:
        if 'legal' in i:return
        name,url,title,date,body,loc=i['company'],i['url'],i['position'],i['date'],i['description'],i['location'] or ''
        mode='Remote'
        if i.get('salary_min') and i.get('salary_max'):pay=f"USD {i['salary_min']} – {i['salary_max']}"
    if not url.startswith('https://') or not title.strip():return
    if apply and urlsplit(apply).netloc!={'gh':'job-boards.greenhouse.io','ash':'jobs.ashbyhq.com','lever':'jobs.lever.co'}[p]:apply=''
    text=clean(body)
    if not mode:
        m=re.search(r'\b(hybrid|on-?site|remote)\b',(loc or '')+' '+title,re.I)
        if m:mode=m[0]
    kind=re.sub(r'(?i)full[-_ ]?time','Full-time',kind or '')
    if not kind:
        m=re.search(r'\b(full[- ]time|part[- ]time|internship)\b',title,re.I)
        if m:kind=m[0].lower().replace(' ','-').capitalize()
    key=hashlib.sha256((p+b+str(i.get('id') or url)).encode()).hexdigest()[:18]
    salary=money(pay) if pay else money(text,location=loc)
    return dict(id=key,company=clean(name),role=clean(title),location=clean(loc),mode=(mode or '').capitalize(),
                kind=kind,source=source,url=url,apply=apply,body=text,exp=experience(text),salary=salary,
                pay=pay[:100],date=timestamp(date),brand=b,
                date_kind='updated' if p=='gh' and not i.get('first_published') else 'posted')
def parse(p,b,raw):
    rows=raw if isinstance(raw,list) else raw['data' if p=='arbeit' else 'jobs']
    out=[]
    for i in rows:
        try:
            j=normalize(p,b,i)
            if j:out.append(j)
        except (TypeError,ValueError,KeyError,AttributeError):continue
    if len(rows)>1 and not out:raise ValueError('Feed changed format')
    return out

def in_india(location):
    return bool(re.search(r'\b(india|ind|bengaluru|bangalore|chennai|pune|mumbai|noida|delhi|gurgaon|gurugram|hyderabad|kolkata|ahmedabad|karnataka|kerala|kochi|jaipur|telangana|maharashtra|tamil nadu|coimbatore|indore|chandigarh|surat|goa)\b',location,re.I))

WORD_ALIASES = {
    "sde":"software engineer", "swe":"software engineer", "engineering":"engineer",
    "engineers":"engineer", "developer":"engineer", "developers":"engineer",
    "marketer":"marketing", "marketers":"marketing", "sr":"senior", "snr":"senior", "jr":"junior",
}
ALIAS_WORD = re.compile(r"\b(?:"+"|".join(WORD_ALIASES)+r")\b")
ALIAS_EXPANSIONS = {word:value.split() for word,value in WORD_ALIASES.items()}
COMPOUND = re.compile(r"\b(front|back|full)[ -](end|stack)\b")
WORD = re.compile(r"[\w+#]+")
ASCII_SEPARATORS = str.maketrans({chr(i):' ' for i in range(128) if not WORD.fullmatch(chr(i))})

def terms(s):
    s=s.casefold().replace('bangalore','bengaluru').replace('gurgaon','gurugram')
    if any(prefix in s for prefix in ('front ', 'back ', 'full ', 'front-', 'back-', 'full-')):
        s=COMPOUND.sub(r'\1\2',s)
    # The ASCII table matches WORD, with the Unicode regex retained for
    # multilingual listings. Scanning long plain text this way is much faster.
    tokens=set(s.translate(ASCII_SEPARATORS).split() if len(s)>128 and s.isascii() else WORD.findall(s))
    for token in ALIAS_EXPANSIONS.keys() & tokens:
        tokens.remove(token)
        tokens.update(ALIAS_EXPANSIONS[token])
    # Preserve word-boundary handling in compound tokens such as C++ and C#.
    if '+' in s or '#' in s:
        for token in tuple(tokens):
            if ('+' in token or '#' in token) and ALIAS_WORD.search(token):
                tokens.remove(token)
                tokens.update(ALIAS_WORD.sub(lambda m: WORD_ALIASES[m[0]],token).split())
    return tokens

# A performance role requires a paid acquisition signal. Broad digital
# marketing titles are candidates for inspection, never sufficient by themselves.
SIGNAL=re.compile(r'\b(?:performance[- ](?:market(?:er|ing)|media|ads?)|paid[- ](?:advertising|acquisition|media|marketing|search|social|campaigns?|ads?)|ppc|pay[- ]per[- ]click|sem|search engine marketing|(?:google|bing|meta|facebook|instagram|amazon|microsoft|linkedin|youtube) (?:adwords|ads?|advertising)|adwords|media buy(?:ing|er)|user acquisition|programmatic advertising|roas)\b',re.I)
RELATED=re.compile(r'\b(?:marketing|marketers?|growth|advertising|media|campaigns?|ads?|acquisition|digital|e-?commerce|demand generation|user growth|sem|ppc)\b',re.I)
UNRELATED=re.compile(r'\b(?:writers?|copywriters?|recruiters?|designers?|video editors?|software engineers?|sales representatives?|manufacturing|production|planners? material|inventory control|sheet metal|machining|trainers?|lecturers?|instructors?|talent acquisition)\b',re.I)
ALIASES=(
 ('digital marketing','digital marketer','online marketing','internet marketing'),
 ('seo','search engine optimization','search engine optimisation'),
 ('social media marketing','social media executive','social media specialist','social media manager','smm'),
 ('software engineer','software developer','sde','swe'),
 ('frontend developer','front end developer','frontend engineer','ui developer'),
 ('backend developer','back end developer','backend engineer','server side developer'),
 ('data analyst','data analytics','business intelligence analyst','bi analyst'),
 ('data scientist','data science'),
 ('database administrator','dba'),
 ('product management','product manager'),
 ('financial analyst','finance analyst','fp&a analyst'),
 ('devops engineer','site reliability engineer','sre','platform engineer'),
 ('business analyst','business systems analyst'),
 ('supply chain','logistics','supply chain management'),
 ('technical support','it support','help desk'),
 ('email marketing','email marketer','lifecycle marketing'),
 ('growth marketing','growth marketer','growth manager'),
 ('video editor','video editing'),
 ('sales executive','sales representative','sales associate'),
 ('operations analyst','operations executive'),
 ('customer success manager','customer success','client success manager'),
 ('machine learning engineer','ml engineer','ai engineer'),
 ('product designer','ux designer','ui ux designer','user experience designer'),
 ('human resources','hr executive','hr generalist'),
 ('recruiter','talent acquisition','recruitment'),
 ('customer service','customer support','customer care'),
 ('business development executive','sales development representative','bde','sdr'),
 ('quality assurance','qa engineer','software tester','test engineer'),
 ('graphic designer','graphic design','visual designer'),
 ('content writer','content writing','copywriter'),
 ('accountant','accounting','accounts executive'),
 ('project manager','project management','project lead'),
)
DATA_TITLE = re.compile(
    r"\b(?:data(?:\s+(?:platform|pipeline|warehouse|infrastructure|integration|analytics|& analytics))?"
    r"[\s/-]+(?:engineer(?:ing)?|developer|architect)|(?:engineer(?:ing)?|developer)\s*[,/–-]\s*data\b"
    r"|dateningenieur(?:in)?|daten[- ]engineer|ingénieur(?:e)? (?:de )?(?:données|data)"
    r"|ingenier[oa] de datos|engenheir[oa] de dados|data[- ]ingenieur)\b",
    re.I,
)
DATA_CONTEXT = re.compile(r"\b(?:data pipelines?|data warehous(?:e|ing)|data engineer(?:ing)?|etl|elt|dimensional model)\b", re.I)
DATA_EXPLICIT = {"data engineer", "snowflake developer", "snowflake data engineer", "dbt developer"}

PAID=('performance marketing','ppc','paid media','paid search','paid social','google ads','meta ads','search engine marketing','digital marketing')
ALIAS_TERMS = {alias:terms(alias) for aliases in ALIASES for alias in aliases}

@lru_cache(maxsize=128)
def plan(role):
    result=[]
    for part in re.split('[,;|]',role.lower()):
        part=' '.join(part.split())
        tokens=terms(part)
        if not tokens:continue
        paid=bool(SIGNAL.search(part))
        aliases=next((a for a in ALIASES if any(ALIAS_TERMS[x]==tokens for x in a)),())
        if paid:aliases=PAID
        result.append((part,tokens,paid,aliases))
    return result

def expanded(role):
    entries=plan(role)
    queries=[a[0] for a in entries]
    for _,_,_,aliases in entries:queries.extend(aliases)
    return list(dict.fromkeys(queries))

def evidence(j,role):
    title=j['role']
    tokens=terms(title)
    if 'engineer' in tokens and 'manager' not in tokens and tokens.intersection({'frontend','backend','fullstack','ios','android'}):
        tokens.add('software')
    body=j.get('body','')
    description_terms=None

    def body_terms():
        nonlocal description_terms
        if description_terms is None:
            description_terms=terms(body)
        return description_terms

    best=(0,'')
    for part,required,paid,aliases in plan(role):
        if part in DATA_EXPLICIT:
            data_role=DATA_TITLE.search(title)
            tool="snowflake" if part.startswith("snowflake") else "dbt" if part.startswith("dbt") else ""
            if data_role and not tool:
                return 4,'Title · '+part
            if tool and tool in tokens and (data_role or "engineer" in tokens):
                return 4,'Title · '+part
            if tool and (data_role or {"analytics","engineer"} <= tokens) and re.search(rf"\b{tool}\b",body,re.I):
                best=max(best,(2,'Data role and description · '+tool))
            elif not tool and "engineer" in tokens and tokens.intersection({"etl","warehouse","pipeline","analytics"}) and DATA_CONTEXT.search(body):
                best=max(best,(3,'Related title · '+part))
            continue
        if paid and (UNRELATED.search(title) or (re.search(r'\bppc\b',title,re.I) and
                re.search('production planning|inventory control|material planning',body,re.I))):continue
        if required<=tokens:
            hit=SIGNAL.search(title) if paid else None
            return 4,'Title · '+(hit[0] if hit else part)
        if paid:
            signal=SIGNAL.search(title)
            if signal:
                best=max(best,(3,'Related title · '+signal[0]))
            elif RELATED.search(title):
                hit=SIGNAL.search(body)
                if hit:
                    where='Skills' if j.get('summary')=='skills' else 'Description'
                    best=max(best,(2,where+' · '+hit[0]))
        else:
            related=next((v for v in aliases if ALIAS_TERMS[v]<=tokens),None)
            if related:best=max(best,(3,'Related title · '+related))
            elif 'digital' in required and 'marketing' in required and SIGNAL.search(title):
                best=max(best,(3,'Related title · '+SIGNAL.search(title)[0]))
            elif (required.intersection({'seo','smm','cro','email','crm','analytics'}) and
                  not UNRELATED.search(title) and RELATED.search(title) and
                  required<=body_terms()):
                best=max(best,(2,'Description · '+part))
            elif required & tokens and required-tokens and not (required-tokens)&{'manager','engineer','analyst','executive','director','senior','junior','intern'}:
                # Match a technology or specialism in the description when the
                # principal occupation appears in the title, e.g. Python developer.
                common=required&tokens
                if common&{'engineer','marketing','designer','analyst','consultant','accountant','nurse','writer','manager','specialist','teacher','recruiter','technician'} and required-tokens<=body_terms():
                    if common<={'manager','specialist'} and len(required-tokens)==1:continue
                    best=max(best,(2,'Title and description · '+part))
    return best

def filter_reason(j,q):
    place=terms(q['location'])
    loc=terms(j['location']+' '+j['mode'])
    if in_india(j['location']):loc.add('india')
    if loc.intersection({'usa','us'}) or {'united','states'}<=loc:loc.update(['usa','us','united','states'])
    if not place<=loc:return 'location'
    years=q.get('years')
    if years is not None:
        if not j['exp']:
            if not q['unknown']:return 'unknown'
        elif years<j['exp'][0] or len(j['exp'])>1 and years>j['exp'][1]:return 'experience'
    if q.get('salary'):
        s=j['salary']
        if not s:
            if not q['unknown']:return 'unknown'
        elif s[0]!=q['currency'] or s[-1]<q['salary']:return 'salary'
    return ''

def match(j,q):
    return not filter_reason(j,q) and bool(evidence(j,q['role'])[0])
