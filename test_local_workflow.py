"""Isolated HTTP workflows using synthetic files, providers and application workers."""
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import job_connectors
import local_security
from test_global_search import job
from test_resume_search import docx, pdf
from test_safe_apply import JOB
from test_search_performance import board

BASE = "http://127.0.0.1:8741"
CONTACT = dict(first="Example", last="Tester", email="tester@example.org", phone="0000000000")


def isolated_app(folder):
    spec = importlib.util.spec_from_file_location("isolated_jobpilot", Path(__file__).with_name("app.py"))
    app = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, {"JOBPILOT_DATA":folder}):
        spec.loader.exec_module(app)
    return app


def sample_board():
    return dict(board(), id="board:lever:example", connector="lever", platform="lever")


def examples():
    a = job(**JOB, body="SQL with Python.", location="Chennai")
    return [a, dict(a, id="second", company="Other", body="NoSQL with Kafka.",
                    source_id="second", url=a["url"].replace("posting-123","second"),
                    apply=a["apply"].replace("posting-123","second"))]


class Workflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory=tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.app=isolated_app(directory.name)
        cls.addClassCleanup(cls.app.db.close)
        cls.client=TestClient(cls.app.app, base_url=BASE,headers={"x-jobpilot":"local"})
        cls.addClassCleanup(cls.client.close)

    def setUp(self):
        a=self.app
        with a.db:
            a.db.execute("DELETE FROM store")
        a.last=dict(jobs=[], query={}, report=[], sample=False)
        a.jobs.clear()
        a.apps.clear()
        a.saved.clear()
        a.reviews.clear()
        self.enterContext(patch("source_registry.registry",return_value=[sample_board()]))
        self.enterContext(patch("job_connectors.credentials",return_value={}))
        self.enterContext(patch("job_connectors.DECODED_FEEDS",job_connectors.FeedCache()))
        self.fetch=self.enterContext(patch("job_connectors.retrieve",return_value=(examples(),[])))
        self.agent=self.enterContext(patch("agent.run"))

    def upload(self, content, minimum=1):
        files={"resume":("example.docx",content)}
        preview=self.client.post("/api/resume/preview",files=files).raise_for_status().json()
        selection=dict(fingerprint=preview["fingerprint"],revision=preview["revision"],
                       keywords=preview["skills"], minimum=minimum)
        result=self.client.post("/api/resume",files=files,data={"selection":json.dumps(selection)})
        return result.raise_for_status().json()["resumeInfo"]

    def profile(self, attachment=None, **changes):
        revision=self.app.read("profile",{}).get("revision","")
        fields=dict(CONTACT, revision=revision)
        fields.update(changes)
        files={"fields":(None,json.dumps(fields))}
        if attachment:
            files["resume"]=("example.pdf",attachment)
        return self.client.post("/api/profile",files=files)

    def test_local_boundary_headers_and_actual_body_size(self):
        result=self.client.get("/api/state")
        self.assertEqual(result.status_code,200)
        self.assertIn("frame-ancestors 'none'",result.headers["content-security-policy"])
        self.assertEqual(result.headers["cache-control"],"no-store")
        for headers in ({"Host":"example.org:8741"},{"Origin":"https://example.org"},
                        {"X-Jobpilot":"wrong"},{"Sec-Fetch-Site":"cross-site"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.client.get("/api/state",headers=headers).status_code,403)
        self.assertEqual(self.client.post("/api/search",content="{}",headers={"Content-Type":"text/plain"}).status_code,415)
        self.assertEqual(self.client.post("/api/search",content=iter([b"x"*90000,b"x"*90000]),
                                          headers={"Content-Type":"application/json"}).status_code,413)
        self.assertEqual(self.client.post("/api/resume/preview",files={"resume":("fake.pdf",b"hello")}).status_code,400)
        self.assertEqual(self.client.post("/api/resume/preview",files={"resume":("fake.pdf",b"x"*11_000_000)}).status_code,413)
        self.assertNotIn("private-value",self.client.post("/api/search",json={"role":["private-value"]}).text)
        self.fetch.assert_not_called()

    def test_draft_is_private_and_cannot_overwrite_a_newer_save(self):
        draft={"name":"Fictional Example","skills":"Kafka, Python","experience":"Example work from 2024"}
        self.assertFalse(self.client.get("/api/resume/draft").json()["draft"])
        url="/api/resume/draft"
        saved=self.client.post(url,json={"draft":draft}).raise_for_status().json()
        self.assertEqual(self.client.get(url).json(),dict(saved,draft=draft|{k:"" for k in
            ("email","phone","title","location","links","projects","education","certifications","summary")}))
        self.assertEqual(self.client.post(url,json={"draft":{"name":"Stale"}}).status_code,409)
        self.assertEqual(self.client.post(url,json=dict(saved,draft={"notes":"Unknown field"})).status_code,422)
        if sys.platform=="win32":
            raw=self.app.db.execute("SELECT value FROM store WHERE k='resume-draft'").fetchone()[0]
            self.assertTrue(raw.startswith(local_security.PREFIX))
            self.assertNotIn(draft["name"].encode(),raw)
        self.assertNotIn(draft["name"],self.client.get("/api/state").text)
        self.assertIn("no-store",self.client.get(url).headers["cache-control"])
        self.assertEqual(self.client.post("/api/resume/docx",json={"summary":"Missing name"}).status_code,400)
        word=self.client.post("/api/resume/docx",json=draft).raise_for_status()
        self.assertIn("attachment",word.headers["content-disposition"])
        files={"resume":("draft.docx",word.content)}
        result=self.client.post("/api/resume/check",files=files,data={"description":"Kafka and SQL"}).raise_for_status().json()
        self.assertEqual(result["matched"],["Kafka"])
        self.assertEqual(result["missing"],["SQL"])
        self.assertEqual(self.client.post("/api/resume/check",files=files,data={"job_id":"missing"}).status_code,404)
        self.assertIsNone(self.app.get("resume"))
        self.assertIsNone(self.app.get("profile"))
        self.fetch.assert_not_called()

    def test_static_boundary_and_cache_only_requests(self):
        for filename in (".env","private/local.db","profile.docx","unknown.js"):
            self.assertEqual(self.client.get("/web/"+filename).status_code,404)
        self.assertEqual(self.client.get("/web/studio.js").status_code,200)
        self.app.save("enable-fx",True)
        with patch("global_search.httpx.Client") as network:
            result=self.client.post("/api/search",json={"role":"Data Engineer","cached_only":True}).raise_for_status().json()
            network.assert_not_called()
        self.fetch.assert_not_called()
        self.assertEqual(result["summary"]["attempted"],0)
        self.assertEqual(result["jobs"],[])
        self.assertTrue(result["query"]["cached_only"])
        saved=self.client.post("/api/saved-searches",json={"name":"Later","query":result["query"],"hours":3}).json()
        self.assertFalse(next(iter(saved.values()))["query"]["cached_only"])

    def test_replacing_same_filename_changes_results_and_preserves_contact(self):
        info=self.upload(docx("Data Engineer SQL and Python"),2)
        q=dict(role="Data Engineer",resume_only=True,resume_version=info["version"])
        response=self.client.post("/api/search",json=q).raise_for_status()
        result=response.json()
        self.assertEqual([r["id"] for r in result["jobs"]],["example"])
        self.assertNotIn("coverage",result)
        self.assertEqual(self.client.get("/api/sources").json()[0]["matched"],1)
        self.assertEqual(result["rejected"]["resume"],1)
        self.assertNotIn("resume_keywords",result["query"])
        self.assertNotIn("resume_keywords",self.fetch.call_args.args[1])
        self.assertTrue(result["jobs"][0]["apply"])
        self.assertEqual(self.client.post("/api/apply/preview",json={"keys":["example"]}).status_code,400)
        self.profile().raise_for_status()
        new=docx("Data Engineer with Kafka")
        edited=self.upload(new)
        self.assertNotEqual(edited["version"],info["version"])
        self.assertEqual(self.app.get("resume"),new)
        self.assertEqual(self.app.read("profile",{})["email"],CONTACT["email"])
        self.assertEqual(self.client.post("/api/search",json=q).status_code,409)
        q["resume_version"]=edited["version"]
        results=self.client.post("/api/search",json=q).raise_for_status().json()
        self.assertEqual([r["id"] for r in results["jobs"]],["second"])
        self.assertEqual(results["jobs"][0]["resume_hits"],["Kafka"])
        self.assertEqual(results["summary"]["cached"],1)
        self.assertEqual(self.client.get("/api/state").headers.get("content-encoding"),"gzip")
        self.fetch.assert_called_once()
        if sys.platform=="win32":
            for key in ("profile","resume","resume-info"):
                raw=self.app.db.execute("SELECT value FROM store WHERE k=?",(key,)).fetchone()[0]
                self.assertTrue(raw.startswith(local_security.PREFIX))
                self.assertNotIn(CONTACT["email"].encode(),raw)
                self.assertNotIn(new,raw)

    def test_preview_and_invalid_updates_do_not_replace_attachment(self):
        first=docx("Python")
        info=self.upload(first)
        other=docx("SQL")
        preview=self.client.post("/api/resume/preview",files={"resume":("example.docx",other)}).json()
        form=dict(fingerprint=preview["fingerprint"], revision=preview["revision"],keywords=["SQL"],minimum=1)
        result=self.client.post("/api/resume",data={"selection":json.dumps(form)},files={"resume":("example.docx",first)})
        self.assertEqual(result.status_code,409)
        self.assertEqual(self.app.get("resume"),first)
        self.assertEqual(self.profile(revision="stale").status_code,409)
        self.assertEqual(self.profile(pdf(encrypt=True)).status_code,400)
        self.assertEqual(self.app.read("resume-info",{}),info)
        scan=self.profile(pdf()).raise_for_status().json()
        self.assertIn("message",scan["resumeInfo"])
        self.assertNotIn("version",scan["resumeInfo"])
        self.assertEqual(self.client.post("/api/resume/preview").status_code,400)
        self.assertEqual(self.client.post("/api/search",json={"role":"SQL","resume_only":True}).status_code,409)
        self.fetch.assert_not_called()

    def test_application_review_scope_staleness_and_duplicates(self):
        self.profile(pdf("Sample Data Engineer SQL")).raise_for_status()
        j=dict(examples()[0],freshness="live",last_checked=int(time.time()))
        self.app.jobs[j["id"]]=j
        keys={"keys":[j["id"]]}
        def preview():
            return self.client.post("/api/apply/preview",json=keys).raise_for_status().json()
        def start(token,submit):
            return self.client.post("/api/apply",json=dict(keys,review=token,submit=submit))
        self.assertEqual(self.client.post("/api/apply",json=keys).status_code,422)
        first=preview()
        self.assertTrue(first["canSubmit"])
        self.assertEqual(start(first["review"],"false").status_code,422)
        self.profile(first="New").raise_for_status()
        self.assertEqual(start(first["review"],True).status_code,409)
        token=preview()["review"]
        j["role"]="Other posting"
        self.assertEqual(start(token,True).status_code,409)
        j["freshness"]="stale cache"
        old=preview()
        self.assertFalse(old["canSubmit"])
        self.assertEqual(start(old["review"],True).status_code,409)
        j["freshness"]="cached"
        token=preview()["review"]
        with patch("time.monotonic",return_value=time.monotonic()+301):
            self.assertEqual(start(token,True).status_code,409)
        for changes in ({"sample":True},{"source":"LinkedIn"},{"imported":1},{"expiry":1}):
            self.app.jobs["bad"]=dict(j,id="bad",**changes)
            self.assertEqual(self.client.post("/api/apply/preview",json={"keys":["bad"]}).status_code,409)
        self.app.jobs["duplicate"]=dict(j,id="duplicate")
        self.assertEqual(self.client.post("/api/apply/preview",json={"keys":["example","duplicate"]}).status_code,409)
        self.agent.assert_not_called()
        token=preview()["review"]
        start(token,True).raise_for_status()
        self.assertTrue(self.app.batchlock.acquire(timeout=5))
        self.app.batchlock.release()
        self.agent.assert_called_once()
        self.assertIs(self.agent.call_args.args[3],True)
        self.assertEqual(self.client.post("/api/apply/preview",json={"keys":["duplicate"]}).status_code,409)
        self.app.apps.clear()
        self.assertEqual(start(token,True).status_code,409)
        self.agent.assert_called_once()

    @unittest.skipUnless(sys.platform=="win32","DPAPI migration")
    def test_old_profile_backed_up_before_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            db=sqlite3.connect(Path(folder)/"local.db")
            with db:
                db.execute("CREATE TABLE store(k TEXT PRIMARY KEY, value BLOB)")
                db.execute("INSERT INTO store VALUES('profile',?)",(json.dumps(CONTACT),))
                db.execute("INSERT INTO store VALUES('global-search-version','1')")
            db.close()
            migrated=isolated_app(folder)
            try:
                self.assertEqual(migrated.read("profile",{}),CONTACT)
                raw=migrated.db.execute("SELECT value FROM store WHERE k='profile'").fetchone()[0]
                self.assertTrue(raw.startswith(local_security.PREFIX))
                self.assertEqual(len(list(Path(folder).glob("backups/*.db"))),1)
            finally:
                migrated.db.close()
