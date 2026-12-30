# JobPilot

Search job boards across India and worldwide, compare a resume with a posting, build a Word resume and track applications in a Windows app that runs on your computer.

This portfolio fork builds on [kalyanasundaram02/jobpilot](https://github.com/kalyanasundaram02/jobpilot). It adds multi-country discovery, transparent source reports, local resume analysis and creation, cached searches, protected application data and additional safeguards for browser autofill.

**[Quick start](#quick-start) · [Search](#search-for-jobs) · [Resume tools](#resume-tools) · [Sources](#sources-and-coverage) · [Applications](#apply-and-track) · [Privacy](#privacy-and-github)**

![JobPilot comparing a fictional resume against a pasted job description](docs/resume-check.png)

## Quick start

Use Python 3.12 x64 on Windows. From the folder containing `app.py`, run these commands in PowerShell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
& ".\Start Jobpilot.cmd"
```

Double-click **Start Jobpilot.cmd** for subsequent launches. Leave the command window open and visit [127.0.0.1:8741](http://127.0.0.1:8741/) if the browser does not open automatically. Launching it again opens the existing site. Press **Ctrl+C** in the command window to stop the server.

No AI subscription, paid API key or hosting account is required for core features. You need internet access for initial setup, new job listings and employer sites. Microsoft Edge supports optional browser autofill. The initial listings are examples. Run a search to refresh them.


## Search for jobs

Use **Search jobs** to check providers and reuse recent feeds. **Search cached jobs** uses only available local feeds and imports. It skips unavailable feeds and labels stale data. Online results may take longer while sources respond. Early matches appear as the first boards finish.

Cards distinguish **Posted** from **Updated**. Open a listing to see the exact date. **Filters → Posted within** offers the past 24 hours, 3, 7, 14 or 30 days. Only known original posting dates qualify. **Newest** sorts recent postings first. The last check time in Sources tells you when Jobpilot contacted a board.

**Worldwide, including India** is the default. Use the scope picker for India only, international excluding India, any set of ISO countries, worldwide remote or remote open to India. Enter a city, country or region in the location field to refine the search. Cities such as Chennai, Bengaluru and Dubai have name aliases. Choose whether to include unknown location or eligibility in the scope picker.

Separate roles with commas. Open **Search profile** to edit your local match preferences and load your role list into a search. Results explain the 100-point score using role (40), skills (20), experience (15), location (15), sponsorship (10) and pay (10). Unspecified criteria receive a neutral contribution.

- **Experience** and **Salary** apply during the search. The top of a comparable advertised pay range must meet the threshold. The default preserves jobs with undisclosed details. For INR searches, `4.5` means ₹4.5 LPA and `450000` means ₹450,000 per year.
- **Filters** narrow returned results by role, source, country, city, work mode, date, eligibility and match. Select a job to see separate evidence for visa sponsorship, relocation, work permit help, existing authorization, international applicants and remote eligibility.
- INR estimates are optional. Enable them in **Search settings**. Dated [Frankfurter](https://frankfurter.dev/) rates are cached locally. Jobpilot keeps hourly and daily amounts in the original period and currency.
- **Saved searches & alerts** stores searches locally. Checks can run every 3, 6, 12 or 24 hours while Jobpilot is open. Alerts are off by default and appear inside Jobpilot. The first successful check establishes a baseline if the same search has not already run.

### Match a new or edited resume

1. In **Discover**, choose **Match resume**. Select your latest PDF or DOCX (10 MB maximum, up to 25 PDF pages). Select the file again after editing it, even if its name stayed the same. Leaving the picker blank uses the saved copy.
2. Choose **Review keywords**. Check the suggested roles, edit the comma-separated keywords and set the minimum. For example, entering SQL, Python and Snowflake with a minimum of 2 requires at least two of those skills in the job title or description. Enter 3 to require all three.
3. Choose **Save & search**. This also replaces your application attachment. Jobpilot keeps your contact details. Results show the matching terms. Select **Turn off resume filter** to search normally.

Jobpilot recognizes known job titles, skills, aliases and terms from your search profile. It can miss unusual wording, so add any overlooked terms. A scan needs OCR or an export with selectable text for matching. Roles and locations may go to search providers. Keyword checks run locally on available listings and snippets. External portal searches opened in a separate tab use the portal's own filters.

Saved searches with resume matching retain their own roles and use the latest reviewed keywords. Replacing the file through **Profile & resume** pauses those alerts until you review it. A changed selection starts a new alert baseline. No alert submits applications.

## Resume tools

**Resume → ATS check** gives an English-language resume a score out of 100. Ten checks cover readable contact fields, sections, work history, dates, action verbs and measurable outcomes. Each check includes its point value and a suggestion. The score is a local checklist and cannot predict an employer's decision. Check a saved resume or choose a new file without replacing the application copy.

Paste a job description or open a listing and choose **Check resume against this job** to compare recognized skills. Missing terms are suggestions to review. Only include skills you have used.

**Resume → Resume builder** has a live preview and an editable DOCX export. Use **Save draft** to keep a separate local copy. **Check draft** runs the same checklist. **Use for search** lets you review the generated file's keywords before updating the application resume. The builder only formats information you supply.

## Sources and coverage

**Sources** shows automated connectors, individual employer boards, manual/import routes and candidate links. Expand a row to see retrieval and match counts, omissions, observed locations and listing evidence. Export the latest report as CSV. During a search, partial matches appear as sources finish. Cached results and truncated, failed and zero-result responses have separate statuses.

| Sources | Discovery |
| --- | --- |
| Greenhouse, Lever, Ashby, SmartRecruiters | Verified public employer boards. Supported application forms retain the original autofill workflow |
| Himalayas, Remotive, Remote OK, Jobicy, Arbeitnow | Public feeds with original provider attribution |
| Adzuna | Optional. Copy `.env.example` to `.env` and fill in `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` if you have authorized Adzuna access |
| Indeed and LinkedIn, including India editions, Naukri and Job Hai | External search or supported local imports |
| Other board candidates and employers | Interactive links, platform references or unresolved directory entries |

Jobpilot uses bounded requests, provider cooldowns, a cache and explicit page limits. Remote feed refresh windows, quotas, ranking and pagination vary. Search terms and requested locations may go to public providers. Profile data stays local during discovery.

To add a source, choose **Sources → Add source**, then enter its name, HTTPS URL and optional country codes. A supported employer board homepage URL enables its public connector. A documented Remotive category API URL, such as https://remotive.com/api/remote-jobs?category=software-dev, adds a filtered view of its shared feed. A generic public link opens in your browser. Custom automated requests use fixed provider domains and reject redirects. Use settings to enter known board IDs directly, such as `gh:stripe`, `ash:notion`, `lever:fampay`, or `sr:BoschGroup`.

See [GLOBAL_SOURCES.md](GLOBAL_SOURCES.md), [GLOBAL_SOURCES.csv](GLOBAL_SOURCES.csv) and [LIVE_CHECKS.json](LIVE_CHECKS.json) for the registry audit and observed live-search coverage. Some providers block automated access or expose only a limited set of listings. Check the original posting when applying.

### Import listings and alerts

1. Open LinkedIn, Naukri or Indeed from the row below the search box.
2. Copy job cards with linked titles, companies and locations.
3. Select **Import jobs**, paste the cards and choose **Import & search**. You can also select saved HTML pages or HTML email alerts in `.eml` format.

For recurring imports, save alerts in `private/job-alerts/`. Each search reads the newest 20 supported files from the past 30 days. Jobpilot does not connect to your inbox. Plain text and tracking links may lack the direct job URL needed for import.

## Apply and track

1. Open your profile and enter your contact details, saved answers and an original PDF or DOCX resume up to 10 MB.
2. Open a supported posting or use **Select jobs** to choose up to 100. Choose **Quick apply** to check the employers, roles and current resume. The review expires after five minutes. Filling a form may share information with its employer immediately.
3. **Fill for review** is the default. To authorize automatic submission for only these selected openings, check **Auto-apply** and choose **Start auto-apply**. Only recent direct Greenhouse, Lever and Ashby postings checked within the past day can qualify. Verify the employer and use automation only where permitted.
4. Check **Applications** for status and any steps that need attention. Confirm receipt on the employer site before retrying an interrupted application.

> **Track manually** records a job in your tracker. It does not send an application. Use **View original** to apply, then update the status yourself.

For LinkedIn jobs, choose **Apply on LinkedIn** and complete Easy Apply yourself when available. [LinkedIn prohibits third-party automation](https://www.linkedin.com/help/linkedin/answer/a1341387/prohibited-software-and-extensions).

Jobpilot attaches the original resume. Changed forms, verification, sensitive questions, unknown answers, Codex drafts and missing confirmations can leave an application in **Review**. The agent waits when six tabs are open. Close each reviewed tab to continue. **Stop batch** prevents additional attempts but cannot undo a submission.

### Optional Codex assistance

Local autofill uses profile information and saved answers. Codex CLI can draft answers to additional screening questions using your career notes.

Under **Agent settings → Optional Codex drafting**, choose **Check installation** to verify the local executable and sign-in status. Windows discovery checks signed installations, including the official VS Code extension. If you have a standalone CLI, you can also run these commands in a terminal.

    codex --version
    codex login status

If needed, run `codex login`, restart Jobpilot and open **Agent settings** to test the connection. Enable Codex for a batch only when you want drafting assistance.

Codex sends relevant question and career information to OpenAI. **Test Codex** sends a fictional question and may use your account allowance. Keep drafting disabled to avoid model usage. The local installation check does not request a model response.

## Privacy and GitHub

Jobpilot listens on the loopback address `127.0.0.1`. Keep it private and use a trusted Windows account. The server checks host and origin, requires a local API header, caps uploads and sets browser security headers. There is no separate app login. Other programs running as you may access local data.

- On Windows, current-user DPAPI protects the saved application profile, resume, builder draft and reviewed keyword settings. Keep the original document separately. Other Windows accounts may be unable to open these protected records.
- Search preferences, search results including matched and missing skills, tracking records, source data and older backups may be readable on disk. Keep the entire private folder out of shared directories and Git. The backup made before an upgrade can contain the original unencrypted records.

- `private/local.db` can contain your profile, resume, saved answers, applications, imports and cached listings.
- Search providers receive search terms and location. Application sites receive information you enter or upload.
- The repository ignores common private files and folders, including `.env`, `.venv`, resumes, alerts, logs and databases. The environment example contains blank placeholders.
- The first upgraded launch backs up any existing local database to `private/backups/` before saving new settings. Saved jobs, profiles, imports and application tracking use the existing store.

## Development

| File | Responsibility |
| --- | --- |
| `app.py` | FastAPI server, SQLite storage, search and application queues |
| `resume_tools.py`, `web/studio.js` | Resume checks, skill comparison, live preview and editable Word export |
| `resume_search.py`, `local_security.py` | Local document parsing, keyword matching, request boundaries and Windows storage protection |
| `sources.py` | Original feed formats, title matching and portal helpers |
| `source_registry.py`, `job_connectors.py` | Source registry, supported connectors and public HTTPS policies |
| `global_search.py`, `search_rules.py` | Search orchestration, geographic rules, match scores and local alerts |
| `india.py` | Indian portal searches and listing extraction |
| `portal_jobs.py` | Portal result parsing and local HTML or email imports |
| `agent.py` | Playwright form filling and submission |
| `codex_bridge.py` | Optional Codex CLI integration |
| `web/` | HTML, CSS, JavaScript and bundled assets |

Run the offline tests from the project folder with Edge installed.

    .\.venv\Scripts\python.exe -m unittest -v

The tests use sample listings and intercepted browser requests. They do not submit real applications.

Run `python audit_sources.py --links` to refresh the public source audit, `python verify_live.py` to repeat live searches in an isolated database and `python export_coverage.py` to regenerate the coverage reports.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The app won't open | Keep the launcher running, check the terminal for errors and open [the local app](http://127.0.0.1:8741/) directly. |
| The search shows zero matches | Check **Search report**, allow missing pay or experience and try a broader location. |
| A portal shows no readable listings | Open the portal in your browser. Use **Import jobs** for supported job links. |
| Only **Track manually** appears | This listing has no supported application form. Use **View original** to apply. |
| Results look old | Employer boards are typically cached for 30 minutes. Some remote feeds are cached for six hours. Verify availability on the source site. |
| Codex is unavailable | Check CLI sign-in and restart Jobpilot so it picks up changes to your Windows PATH. |

## Third-party notices

The project includes license notices for [Inter](INTER-LICENSE.txt) and [Lucide](LUCIDE-LICENSE.txt). Brand symbols, job listings and trademarks belong to their respective owners. Jobpilot is independent of the listed employers and job portals.
