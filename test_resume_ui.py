"""Exercise the local UI in Edge. No real documents, source calls or application sends."""
from contextlib import closing
import os
import socket
from threading import Thread
import tempfile
import time
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright
import uvicorn

import job_connectors
import local_security
from test_local_workflow import CONTACT, isolated_app, examples, sample_board
from test_resume_search import docx


class ResumeBrowser(unittest.TestCase):
    def test_review_replace_and_prepare_only(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        server = isolated_app(directory)
        self.addCleanup(server.db.close)
        self.enterContext(patch("source_registry.registry", return_value=[sample_board()]))
        self.enterContext(patch("job_connectors.credentials",return_value={}))
        self.enterContext(patch("job_connectors.DECODED_FEEDS",job_connectors.FeedCache()))
        retrieve = self.enterContext(patch("job_connectors.retrieve",return_value=(examples(), [])))
        worker = self.enterContext(patch("agent.run"))
        sock = self.enterContext(closing(socket.socket()))
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        base = "http://127.0.0.1:"+str(port)+"/"
        for layer in server.app.user_middleware:
            if layer.cls is local_security.LocalRequests:
                layer.kwargs["port"] = port
        live = uvicorn.Server(uvicorn.Config(server.app, lifespan="off", log_level="error", proxy_headers=False))
        thread = Thread(target=live.run,kwargs={"sockets":[sock]},daemon=True)
        thread.start()
        self.addCleanup(thread.join,5)
        self.addCleanup(setattr,live,"should_exit",True)
        deadline = time.monotonic()+8
        while not live.started and thread.is_alive() and time.monotonic()<deadline:
            time.sleep(.05)
        self.assertTrue(live.started)
        pw = self.enterContext(sync_playwright())
        executable = os.getenv("JOBPILOT_BROWSER")
        browser = pw.chromium.launch(headless=True,executable_path=executable,
                                     channel="msedge" if os.name=="nt" and not executable else None)
        self.addCleanup(browser.close)
        context = browser.new_context(service_workers="block", viewport={"width":1366,"height":820})
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
        page = context.new_page()
        page.set_default_timeout(8500)
        errors = []
        page.on("pageerror", lambda exc:errors.append(str(exc)))
        page.on("console", lambda msg:errors.append(msg.text) if msg.type=="error" else None)
        page.goto(base)
        page.wait_for_selector("#toolbar h2")
        def match(skills, required, expected):
            page.click("#matchResume")
            page.set_input_files("input[name=resume]",dict(name="resume.docx",
                mimeType="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                buffer=docx("Data Engineer "+skills)))
            page.click("#edit button[type=submit]")
            self.assertEqual(page.input_value("[name=roles]"),"Data Engineer")
            self.assertEqual(page.input_value("[name=keywords]"),skills)
            page.fill("[name=minimum]",str(required))
            with page.expect_response(base+"api/search") as response:
                page.click("#edit button[type=submit]")
            self.assertTrue(response.value.ok)
            page.wait_for_selector('[data-job="'+expected+'"] .resume-hits')
            self.assertEqual(page.locator(".card").count(),1)
            self.assertIn(skills,page.inner_text("#list .resume-hits"))
        match("SQL, Python",2,"example")
        page.reload()
        page.wait_for_selector("#matchResume.enabled")
        self.assertIn("2 of 2",page.inner_text("#matchResume"))
        match("Kafka",1,"second")
        page.click("#detail [data-action=apply]")
        for key,value in CONTACT.items():
            page.fill('[name="'+key+'"]',value)
        page.click("#edit button[type=submit]")
        page.wait_for_selector("input[name=submit]")
        self.assertIn("Other",page.inner_text(".targets"))
        self.assertFalse(page.is_checked("input[name=submit]"))
        page.check("input[name=submit]")
        self.assertEqual(page.inner_text("#edit button[type=submit]"),"Start auto-apply")
        page.click("button[aria-label=Close]")
        page.set_viewport_size(dict(width=390,height=844))
        page.click("#matchResume")
        page.click("#edit button[type=submit]")
        self.assertEqual(page.input_value("[name=keywords]"),"Kafka")
        self.assertTrue(page.evaluate("document.querySelector('dialog').scrollWidth <= document.querySelector('dialog').clientWidth"))
        page.click("button[aria-label=Close]")
        page.click("#clearResume")
        page.wait_for_selector('[data-job="example"]')
        self.assertEqual(page.locator(".card").count(),2)
        self.assertEqual(page.locator(".resume-hits").count(),0)
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=window.innerWidth"))
        with page.expect_response(base+"api/search") as response:
            page.click("#quickSearch")
        self.assertTrue(response.value.json()["query"]["cached_only"])
        page.wait_for_selector("#insights .note")
        self.assertIn("Posted",page.inner_text("#list"))
        page.click(".card[data-job=example]")
        page.click("[data-action=compareResume]")
        self.assertEqual(page.input_value("#checkTarget"),"job")
        page.click("#qualityForm button.primary")
        page.wait_for_selector(".job-compare")
        self.assertIn("Python",page.inner_text(".job-compare"))
        self.assertEqual(page.locator(".check-rows .rubric").count(),10)
        page.click("[data-studio=build]")
        page.fill("#draftForm [name=name]","Jordan Example")
        page.fill("#draftForm [name=title]","Data Engineer")
        page.fill("#draftForm [name=skills]","Python, SQL")
        page.fill("#draftForm [name=summary]","Example <b>only text</b>")
        self.assertIn("<b>only text</b>",page.inner_text("#paper"))
        self.assertEqual(page.locator("#paper b").count(),0)
        page.click("#saveDraft")
        page.get_by_text("Saved locally",exact=True).wait_for()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=window.innerWidth"))
        page.set_viewport_size(dict(width=1366,height=820))
        with page.expect_download() as downloaded:
            page.click("#downloadDraft")
        self.assertEqual(downloaded.value.suggested_filename,"Resume.docx")
        page.click("#reviewDraft")
        page.wait_for_selector("#score .job-compare")
        self.assertIn("2 of 2",page.inner_text("#score"))
        page.reload()
        page.wait_for_selector("#toolbar h2")
        page.click("nav [data-nav=resume]")
        page.click("[data-studio=build]")
        page.wait_for_selector("#draftForm fieldset:enabled")
        self.assertEqual(page.input_value("#draftForm [name=name]"),"Jordan Example")
        page.click("#matchDraft")
        page.wait_for_selector("dialog[open] [name=keywords]")
        self.assertIn("SQL",page.input_value("#edit [name=keywords]"))
        page.click("button[aria-label=Close]")
        self.assertEqual(server.read("profile",{})["file"],"resume.docx")
        worker.assert_not_called()
        retrieve.assert_called_once()
        self.assertFalse(errors,errors)
