"""Local nearest-neighbour field classifier and visible Playwright worker."""
from collections import Counter
from math import log, sqrt
import mimetypes
import os
import re
import sys
import time
import codex_bridge

from urllib.parse import urlsplit
from playwright.sync_api import Error as BrowserError, sync_playwright

FIELDS={
 'first':'first name|first|given name|legal first name|your first name|forename',
 'last':'last name|last|family name|surname|your last name|legal last name',
 'full':'name|full name|your full name|your name|first and last name|legal name',
 'email':'email|email address|e mail|your email address|personal email|contact email',
 'phone':'phone|phone number|mobile|mobile phone|mobile number|telephone|contact number|your phone number|cell phone',
 'city':'candidate location|city|current city|city of residence|location city|which city are you based in',
 'country':'country of residence|current country of residence|what country do you live in',
 'linkedin':'linkedin|linkedin profile|linkedin url|linkedin profile url|linkedin link|link to linkedin profile',
 'github':'github|github url|github profile|github link|github profile url',
 'portfolio':'portfolio|portfolio website|personal website|website|portfolio url',
 'employer':'current company|current employer|who is your current or previous employer|current organization',
 'title':'current job title|job title|current role|what is your current or previous job title',
 'years':'total years of experience|years of experience|total professional experience in years|years of professional experience',
 'resume':'resume|cv|resume cv|resume upload|attach resume|upload your resume|upload cv|curriculum vitae'
}

def label(s):
    return re.sub(r'[\s_/*:?.-]+',' ',s.lower().replace('(required)','')).strip()

def features(s):
    s=' '+s+' '
    return Counter([s[i:i+3] for i in range(len(s)-2)]+['@'+w for w in s.split()])

class FieldModel:
    """TF-IDF over words and character trigrams with a confidence margin."""
    def __init__(self,fields):
        self.exact={label(x):k for k,xs in fields.items() for x in xs.split('|')}
        counts=Counter(t for x in self.exact for t in features(x))
        self.idf={t:1+log(len(self.exact)/v) for t,v in counts.items()}
        self.train=[(k,self.vector(x)) for x,k in self.exact.items()]
    def vector(self,s):
        v={t:n*self.idf.get(t,4) for t,n in features(s).items()}
        length=sqrt(sum(n*n for n in v.values())) or 1
        return {t:n/length for t,n in v.items()}
    def predict(self,s):
        x=label(s)
        if x in self.exact:return self.exact[x],True
        if not x or len(x)>80 or re.search(r'\b(other|previous|reference|manager|preferred|secondary|emergency|referral|referrer|supervisor|relative|friend|middle|company|work|business|alternate|consent|agree|legal|years|salary|notice)\b',x):
            return None,False
        v=self.vector(x)
        scores=Counter()
        for k,row in self.train:
            scores[k]=max(scores[k],sum(n*v.get(t,0) for t,n in row.items()))
        (best,a),(_,b)=scores.most_common(2)
        return (best if a>.82 and a-b>.14 else None),False
MODEL=FieldModel(FIELDS)

# Accept only the hosted application routes returned by supported board connectors.
# Keep the board and posting identifiers intact when validating older saved jobs.
APPLICATION_ROUTES = {
    "Greenhouse": ("gh", re.compile(
        r"https://job-boards\.greenhouse\.io/embed/job_app\?for=([a-zA-Z0-9_-]{1,80})&token=([0-9]{1,30})")),
    "Lever": ("lever", re.compile(
        r"https://jobs\.lever\.co/([a-zA-Z0-9_-]{1,80})/([a-zA-Z0-9_-]{1,100})/apply/?")),
    "Ashby": ("ash", re.compile(
        r"https://jobs\.ashbyhq\.com/([a-zA-Z0-9_-]{1,80})/([a-zA-Z0-9_-]{1,100})"
        r"(?:/(?:application|apply)/?|/?\?action=apply)")),
}

def application_target(job):
    """Resolve the original board's application destination or require manual review."""
    route = APPLICATION_ROUTES.get(job.get("source"))
    url = job.get("apply")
    if (not route or not isinstance(url, str) or job.get("sample") or job.get("imported")
            or job.get("freshness") == "imported"):
        return ""
    if job.get("expiry") and job["expiry"] <= time.time():
        return ""
    platform, pattern = route
    match = pattern.fullmatch(url)
    if not match:
        return ""
    board, posting = match.groups()
    if board.casefold() != (job.get("brand") or "").casefold():
        return ""
    if job.get("source_key") and job["source_key"].casefold() != f"board:{platform}:{board.casefold()}":
        return ""
    source_id = job.get("source_id")
    if source_id and str(source_id) not in (posting, job.get("url")):
        return ""
    if platform in ("ash","lever"):
        try:
            listing = urlsplit(job.get("url") or "")
        except ValueError:
            return ""
        if (listing.scheme != "https" or listing.netloc != urlsplit(url).netloc
                or listing.path.rstrip("/") != f"/{board}/{posting}"):
            return ""
    return url

FORM_FIELDS = "input:not([type=hidden]),textarea,select"
CHALLENGE = (
    'iframe[src*="captcha" i],iframe[src*="challenge" i],iframe[title*="captcha" i],'
    '[data-sitekey],.cf-turnstile,.g-recaptcha,.h-captcha,input[type=password]:visible,'
    'input[autocomplete="one-time-code"]:visible'
)
CHALLENGE_TEXT = re.compile(
    r"^(?:please )?(?:verify (?:that )?you(?:'re| are) (?:a )?human|"
    r"verify your (?:identity|email)|sign in to apply|complete (?:the )?captcha)\b",re.I)
MANUAL_FIELDS = re.compile(
    r"\b(?:agree|consent|certify|attest|signature|password|passcode|otp|security code|"
    r"verification code|social security|ssn|aadhaar|passport|bank|credit card|birth|"
    r"citizen\w*|visa|sponsor\w*|authori[sz]\w*|veteran|disability|ethnicity|gender|race)\b",re.I)
INSPECT="""e=>{
  const caption=e.getAttribute('aria-label')||[...(e.labels||[])].map(l=>l.innerText).join(' ').trim()
  return {
    type:e.type, key:e.id||e.name, name:e.name, text:caption||e.placeholder||e.name||e.id,
    blank:!e.value,required:e.required||e.getAttribute('aria-required')==='true',
    combo:e.getAttribute('role')==='combobox',disabled:e.matches(':disabled')||e.readOnly,
    hidden:!!e.closest('[hidden],[aria-hidden=true]')
  }
}"""

def trusted(url,target):
    return (isinstance(url, str) and isinstance(target, str)
            and url.rstrip("/") == target.rstrip("/")
            and any(pattern.fullmatch(target) and pattern.fullmatch(url)
                    for _, pattern in APPLICATION_ROUTES.values()))

def form_problem(page, target):
    if not trusted(page.url, target):
        return "The application destination changed. Check the listing before continuing."
    if page.locator(CHALLENGE).count() or page.get_by_text(CHALLENGE_TEXT).first.is_visible():
        return "Sign-in or verification requires your review."
    actions = page.locator("form,[formaction]").evaluate_all("""nodes=>nodes.map(e=>({
        url:e.hasAttribute('formaction') ? e.formAction : e.action,
        method:e.getAttribute('formmethod')||e.getAttribute('method')||'',
        target:e.getAttribute('formtarget')||e.getAttribute('target')||'_self'
    }))""")
    for action in actions:
        if (not trusted(action["url"], target) or action["method"].lower() not in ("","post")
                or action["target"].lower() != "_self"):
            return "The form has an unsupported submission destination. Check it manually."
    return ""

def deliver_once(route):
    # Browser redirects can skip subsequent route handlers. Never follow them implicitly
    # or replay a POST after a network error.
    try:
        response = route.fetch(max_redirects=0, max_retries=0, timeout=20000)
    except BrowserError:
        route.abort("failed")
        return
    try:
        if 300 <= response.status < 400:
            route.abort("blockedbyclient")
        else:
            route.fulfill(response=response)
    finally:
        response.dispose()

def guard_navigation(route, target):
    """Restrict the main document to the original application URL."""
    request = route.request
    if not trusted(request.url, target) or request.method not in ("GET", "POST"):
        route.abort("blockedbyclient")
        return
    deliver_once(route)

def form_unchanged(page, submit, fields, entries, original):
    """Require a single intact form and the exact values that were just filled."""
    if page.locator(FORM_FIELDS).count() != len(fields):
        return False
    return submit.evaluate("""(button, state) => {
        const inspect = """+INSPECT+"""
        const {fields, entries, original} = state
        const caption = button.getAttribute('aria-label')||button.innerText||button.value||''
        if (!button.isConnected || !/^(submit application|submit my application|apply now)$/i.test(caption.trim())) return false
        if (fields.some((el,i)=>{
            if (!el.isConnected) return true
            const now = inspect(el), was = original[i]
            if (['submit', 'reset', 'button'].includes(was.type)) return now.type !== was.type
            return Object.keys(was).some(k=>k!=='blank' && now[k]!==was[k])
        })) return false
        return entries.every(({element, type, value}) => {
            if (element.form !== button.form || element.type !== type ||
                element.disabled || element.readOnly) return false
            if (type === 'file') return element.files.length===1 && element.files[0].name===value
            if (type === 'select-one') return element.selectedOptions[0]?.label===value
            return element.value===value
        })
    }""", {"fields": fields, "entries": entries, "original":original})

def fill(page,job,profile,content,auto,stop,notify,use_codex=False):
    url=job['apply']
    def check():
        if stop.is_set() or not trusted(page.url,url):raise RuntimeError('Review the open page.')
    if stop.is_set():
        return "Stopped", "Stopped before filling the application."
    problem = form_problem(page,url)
    if problem:
        return "Review", problem
    values=dict(profile,full=profile['first']+' '+profile['last'])
    answers={label(k):v.strip() for line in profile.get('answers','').splitlines()
             if '=' in line for k,v in [line.split('=',1)] if k.strip() and v.strip()}
    # Element handles keep referring to the original fields even when a form reorders.
    fields=page.locator(FORM_FIELDS).element_handles()
    if len(fields)>150:
        return "Review", "Check the unusually long form manually."
    original=page.evaluate("fields => fields.map("+INSPECT+")",fields)
    filled=set()
    entries=[]
    review=[]
    pending=[]
    codex_note=''
    for el, initial in zip(fields,original):
        check()
        info=el.evaluate(INSPECT)
        if info != initial and not (info['type'] == initial['type'] and info['type'] in ('button','submit','reset')):
            return "Review", "A question changed during autofill. Review the form manually."
        typ=info['type']
        if info['hidden'] or info['disabled'] or (typ!='file' and not el.is_visible()):continue
        text=info['text'] or info['key'] or ''
        if typ in ('button','submit','reset'):continue
        if MANUAL_FIELDS.search(label(text)):
            review.append(text)
            continue
        k,exact=MODEL.predict(text)
        if k=="resume" and typ!="file":
            review.append(text)
            continue
        value=(values.get(k) if exact else None) or answers.get(label(text))
        if k and not exact and label(text) not in answers:
            review.append(text)
            continue
        if info['combo']:
            # Custom dropdowns are filled only when a single visible option matches.
            # Always ask for review when a city suggestion adds regional information.
            if not value and info['key']=='country' and profile.get('country'):
                value=profile['country']
            if not value and info['key']=='candidate-location' and profile.get('city'):
                value=profile['city']
            try:
                if not value or not info['blank']:raise ValueError()
                el.fill(value)
                opt=page.get_by_role('option',name=re.compile('^'+re.escape(value)+r'(?:[ ,(].*)?$',re.I))
                opt.first.wait_for(state='visible',timeout=2000)
                if opt.count()!=1:raise ValueError()
                if opt.inner_text().strip().lower()!=value.lower():review.append(text)
                check()
                opt.click()
                filled.add(text)
                entries.append(dict(element=el, type=typ, value=value))
            except Exception:
                page.keyboard.press('Escape')
                review.append(text or typ)
            continue
        if typ in ('checkbox','radio','password','date'):
            review.append(text or typ)
            continue
        if not info['blank']:
            review.append(text or typ)
            continue
        try:
            check()
            if typ=='file' and k=='resume' and exact and k not in filled:
                problem=form_problem(page,url)
                if problem:return "Review", problem
                value=profile['file']
                el.set_input_files(dict(name=profile['file'],mimeType=mimetypes.guess_type(profile['file'])[0] or 'application/octet-stream',buffer=content))
            elif typ=='select-one' and value:
                el.select_option(label=value,timeout=1500)
            elif typ in ('text','textarea','email','tel','number','url') and value:
                el.fill(value,timeout=2000)
            elif use_codex and typ in ('text','textarea') and not k and codex_bridge.suitable(text):
                if len(pending)<10:pending.append((el,text))
                review.append(text)
                continue
            else:
                if info['required'] or not text or (not k and 'cover letter' not in label(text)):
                    review.append(text or typ)
                continue
            filled.add(k or text)
            entries.append(dict(element=el, type=typ, value=value))
        except Exception:review.append(text or typ)
    if pending:
        check()
        notify('Filling','Codex is drafting answers for your review.')
        questions={i:text for i,(_,text) in enumerate(pending)}
        drafts,message=codex_bridge.draft(job,profile.get('notes',''),questions,stop)
        count=0
        for i,answer in drafts.items():
            check()
            el,original=pending[i]
            try:
                # The form may have changed or been edited while the model was working.
                now=el.evaluate(INSPECT)
                if (now['text']!=original or not now['blank'] or now['combo'] or now['disabled']
                        or now['type'] not in ('text','textarea') or not el.is_visible()):continue
                maximum=el.evaluate('e=>e.maxLength')
                if maximum>=0 and len(answer)>maximum:continue
                check()
                el.fill(answer,timeout=2000)
                count+=1
                filled.add(original)
            except Exception:continue
        codex_note=(message or f'Codex drafted {count} of {len(pending)} answers. Read them before submitting.')+' '
    page.wait_for_timeout(600)
    check()
    complete=('full' in filled or {'first','last'}<=filled) and {'email','resume'}<=filled
    blockers=page.locator('input:invalid,textarea:invalid,select:invalid,[aria-invalid=true],input[type=checkbox]:visible,input[type=radio]:visible,[contenteditable=true]:visible')
    submit=page.get_by_role('button',name=re.compile(r'^(submit application|submit my application|apply now)$',re.I))
    info=codex_note+f"{len(filled)} fields filled. "+("Resume attached. " if 'resume' in filled else "Check resume upload. ")
    confirmation=page.get_by_text(re.compile(r'thank you for applying|application (?:has been )?(?:successfully )?(?:received|submitted)|we.ve received your application|thank you for your application',re.I)).first
    if (auto is not True or review or confirmation.is_visible() or not complete or blockers.count() or submit.count()!=1
            or not submit.is_visible() or not submit.is_enabled() or not form_unchanged(page,submit,fields,entries,original)):
        reason='Check '+', '.join(review[:3])[:120]+'.' if review else 'Review the form and finish in the browser.'
        return 'Review',info+reason
    # Keep a reference to the reviewed button. A replacement requires a new review.
    submit = submit.element_handle(timeout=1500)
    problem=form_problem(page,url)
    if problem:return "Review", problem
    check()
    notify('Submitting','Waiting for employer confirmation.')
    if (stop.is_set() or form_problem(page,url) or blockers.count() or confirmation.is_visible()
            or not form_unchanged(page,submit,fields,entries,original)):
        return "Review", "Stopped or the form changed. Check the application before submitting."
    try:
        submit.click(timeout=4000)
        confirmation.wait_for(state='visible',timeout=12000)
        if trusted(page.url,url) and not page.locator(CHALLENGE).count():
            return 'Applied','Confirmation seen on the employer page.'
    except Exception:
        pass
    return 'Review','Submission attempted. Check receipt before any retry.'

def open_application(browser, target):
    if not trusted(target,target):
        raise ValueError("Unsupported application URL")
    # Isolate site data between employers, including tenants on the same ATS.
    context = browser.new_context(accept_downloads=False, service_workers="block")
    context.set_default_timeout(4500)
    page = context.new_page()
    host = urlsplit(target).netloc
    def handle_request(route):
        request = route.request
        if request.resource_type == "document" and request.frame == page.main_frame:
            guard_navigation(route, target)
            return
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            destination = urlsplit(request.url)
            if destination.scheme != "https" or destination.netloc != host:
                route.abort("blockedbyclient")
                return
            deliver_once(route)
            return
        route.continue_()
    page.route("**/*", handle_request)
    try:
        response=page.goto(target,wait_until='domcontentloaded',timeout=30000)
        if not response or not response.ok or not trusted(page.url,target):
            raise RuntimeError("Application page unavailable.")
    except (BrowserError, RuntimeError):
        context.close()
        raise
    return page

def open_tabs(browser):
    return [page for context in browser.contexts for page in context.pages if not page.is_closed()]

def wait_for_review(browser, limit=1, stop=None):
    # Playwright uses these waits to process tab closures and disconnect events.
    while browser.is_connected() and not (stop and stop.is_set()):
        tabs=open_tabs(browser)
        if len(tabs)<limit:
            return
        try:
            tabs[0].wait_for_timeout(1000)
        except BrowserError:
            if not tabs[0].is_closed():
                raise

def run(jobs,profile,content,auto,stop,update,finished,use_codex=False):
    targets=set()
    eligible=[]
    for job in jobs:
        target=application_target(job)
        if not target:
            update(job['id'],'Review','Open the original listing and apply manually. A supported application destination is unavailable.')
        elif target.rstrip("/") in targets:
            update(job['id'],'Review','This application destination is already in the batch. Check its status first.')
        else:
            targets.add(target.rstrip("/"))
            eligible.append(job)
    if not eligible:
        finished()
        return
    with sync_playwright() as pw:
        opts={'headless':False}
        if os.getenv('JOBPILOT_BROWSER'):opts['executable_path']=os.getenv('JOBPILOT_BROWSER')
        elif sys.platform=='win32':opts['channel']='msedge'
        browser=pw.chromium.launch(**opts)
        for j in eligible:
            key=j['id']
            if stop.is_set():
                update(key,'Stopped','Stopped before opening this job.')
                continue
            page=None
            try:
                if len(open_tabs(browser))>=6:
                    update(key,'Queued','Close a reviewed tab to continue. Six tabs are open.')
                    wait_for_review(browser,6,stop)
                if stop.is_set() or not browser.is_connected():
                    update(key,'Stopped','Stopped before opening this job.')
                    continue
                target=application_target(j)
                if not target:
                    update(key,'Review','The posting has expired or changed. Verify availability first.')
                    continue
                update(key,'Filling','Opening the application form.')
                page=open_application(browser,target)
                page.locator('input:not([type=hidden]):visible').first.wait_for(timeout=12000)
                page.wait_for_timeout(900)
                status,note=fill(page,j,profile,content,auto,stop,lambda s,n:update(key,s,n),use_codex)
            except Exception:
                status,note='Review','Check the application page manually. No submission confirmed.'
            update(key,status,note)
            if page and not page.is_closed():
                try:
                    if status=="Applied":
                        page.context.close()
                    else:
                        # Manual review and further navigation are under the user's control.
                        page.unroute_all(behavior="wait")
                except BrowserError:
                    # Closing a tab after recording the outcome must not overwrite it.
                    pass
        # Keep review windows interactive after releasing the batch lock.
        finished()
        wait_for_review(browser)

