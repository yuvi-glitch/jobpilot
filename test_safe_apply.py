"""Offline application policy tests. All browser requests are intercepted."""
import os
from threading import Event
import unittest
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

import agent
import codex_bridge


LISTING = "https://jobs.lever.co/example/posting-123"
TARGET = LISTING + "/apply"
JOB = dict(id="example", source="Lever", brand="example", source_key="board:lever:example",
           url=LISTING, source_id="posting-123", apply=TARGET)
PROFILE = dict(first="Taylor", last="Example", email="taylor@example.org", file="fictional.pdf")
FORM = """<!doctype html>
<form method="post" onsubmit="event.preventDefault();this.hidden=true;document.querySelector('h1').hidden=false">
<label>Full name<input name="name" required></label>
<input type="email" aria-label="Email" required>
<input type="file" name="resume" required>
<button type="submit">Submit application</button>
</form><h1 hidden>Thank you for applying</h1>"""


class DestinationTests(unittest.TestCase):
    def test_supported_board_and_legacy_records(self):
        self.assertEqual(agent.application_target(JOB),TARGET)
        ashby = "https://jobs.ashbyhq.com/example/posting-123"
        for suffix in ("/application", "?action=apply"):
            row = dict(JOB,source="Ashby",source_key="board:ash:example",url=ashby,apply=ashby+suffix)
            self.assertEqual(agent.application_target(row),row["apply"])
        old_job = dict(source="Greenhouse",brand="example",
                       apply="https://job-boards.greenhouse.io/embed/job_app?for=example&token=12345")
        self.assertEqual(agent.application_target(old_job),old_job["apply"])

    def test_block_unsupported_or_changed_postings(self):
        for changes in (
            dict(source="LinkedIn"), dict(imported=1), dict(expiry=1), dict(sample=True),
            dict(brand="elsewhere"), dict(source_key="board:lever:elsewhere"),
            dict(source_id="different"), dict(url=LISTING+"-different"),
            dict(apply=TARGET+"?redirect=elsewhere"), dict(apply=TARGET+"#other"),
            dict(apply=TARGET.replace("https:", "http:")),
            dict(apply=TARGET.replace("lever.co", "lever.co.example.org")),
            dict(apply=TARGET.replace("lever.co", "lever.co@elsewhere.example.org")),
            dict(apply=TARGET.replace("example", "..")),
        ):
            with self.subTest(changes=changes):
                self.assertFalse(agent.application_target(dict(JOB,**changes)))

    def test_manual_batch_never_opens_a_browser(self):
        update,finished=Mock(),Mock()
        with patch("agent.sync_playwright") as browser:
            agent.run([dict(JOB,source="LinkedIn")],PROFILE,b"",True,Event(),update,finished)
        browser.assert_not_called()
        finished.assert_called_once()
        self.assertEqual(update.call_args.args[1],"Review")

    def test_reject_redirect_without_replaying_post(self):
        route=Mock()
        route.request.method="POST"
        route.request.url=TARGET
        route.fetch.return_value.status=307
        agent.guard_navigation(route,TARGET)
        route.fetch.assert_called_once_with(max_redirects=0,max_retries=0,timeout=20000)
        route.abort.assert_called_once()
        route.fulfill.assert_not_called()
        route.fetch.reset_mock()
        route.request.url="https://example.org/elsewhere"
        agent.guard_navigation(route,TARGET)
        route.fetch.assert_not_called()

    def test_model_subprocess_has_no_job_source_credentials(self):
        private={"ADZUNA_APP_KEY":"fictional","HIMALAYAS_API_KEY":"fictional","JOBPILOT_DATA":"example"}
        with patch.dict(os.environ,private):
            self.assertFalse(set(private).intersection(codex_bridge.environment()["env"]))


class GuardedFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        play = sync_playwright().start()
        cls.addClassCleanup(play.stop)
        executable = os.getenv("JOBPILOT_BROWSER")
        cls.browser = play.chromium.launch(headless=True,executable_path=executable,
                                          channel="msedge" if os.name=="nt" and not executable else None)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.context=self.browser.new_context(service_workers="block")
        self.addCleanup(self.context.close)
        self.context.route("**/*",lambda route:
                           route.fulfill(content_type="text/html",body=FORM)
                           if route.request.url==TARGET and route.request.method=="GET" else route.abort())
        self.page=self.context.new_page()
        self.page.goto(TARGET)
        self.stop=Event()

    def fill(self, auto=True, notify=None):
        callback=notify or (lambda *_:None)
        return agent.fill(self.page,JOB,PROFILE,b"%PDF-1.4\nfictional",auto,self.stop,callback)[0]

    def test_challenge_or_changed_action_blocks_upload(self):
        for markup in ('<div data-sitekey="test"></div>',
                       '<button formaction="https://example.org">Submit</button>',
                       '<input type="password">'):
            with self.subTest(markup=markup):
                self.page.goto(TARGET)
                self.page.locator("form").evaluate("(f,html)=>f.insertAdjacentHTML('beforeend',html)",markup)
                self.assertEqual(self.fill(),"Review")
                self.assertEqual(self.page.locator("[name=name]").input_value(),"")
                self.assertEqual(self.page.locator("[name=resume]").evaluate("e=>e.files.length"),0)

    def test_browser_entry_and_upload_cannot_be_replaced_by_text(self):
        # Exercise open_application as well as fill, with an offline browser context
        # and a mock serving the job document in place of the provider.
        browser=Mock()
        browser.new_context.side_effect=lambda **options:self.browser.new_context(offline=True,**options)
        form=FORM.replace('type="file"','type="text"')
        def serve(route):
            if route.request.url==TARGET and route.request.method=="GET":
                route.fulfill(content_type="text/html",body=form)
            else:
                route.abort()
        with patch("agent.deliver_once",side_effect=serve):
            page=agent.open_application(browser,TARGET)
            self.addCleanup(page.context.close)
            profile=dict(PROFILE,answers="Resume = placeholder")
            status,_=agent.fill(page,JOB,profile,b"fictional",True,self.stop,lambda *_:None)
            self.assertEqual(status,"Review")
            self.assertEqual(page.locator("[name=resume]").input_value(),"")
            self.assertFalse(page.locator("h1").is_visible())

    def test_unknown_or_changed_form_requires_review(self):
        self.page.locator("form").evaluate("""f=>{
            f.addEventListener('change',()=> {
                f.insertAdjacentHTML('beforeend','<input aria-label="New screening question">')
            }, {once:true})
        }""")
        self.assertEqual(self.fill(),"Review")
        self.assertFalse(self.page.locator("h1").is_visible())

    def test_stop_and_changed_details_after_prefill_block_submission(self):
        for action in (self.stop.set,
                       lambda:self.page.locator("[type=email]").evaluate("e=>e.setAttribute('aria-label','Manager email')"),
                       lambda:self.page.locator("button").evaluate("e=>e.textContent='Accept all terms'"),
                       lambda:self.page.locator("[type=email]").fill("changed@example.org")):
            with self.subTest(action=action):
                self.page.goto(TARGET)
                self.stop.clear()
                notify=Mock(side_effect=lambda *args:action())
                self.assertEqual(self.fill(notify=notify),"Review")
                notify.assert_called_once()
                self.assertFalse(self.page.locator("h1").is_visible())

    def test_only_boolean_opt_in_submits(self):
        self.assertEqual(self.fill(auto="true"),"Review")
        self.assertFalse(self.page.locator("h1").is_visible())
        self.page.goto(TARGET)
        self.assertEqual(self.fill(auto=True),"Applied")
        self.assertTrue(self.page.locator("h1").is_visible())
