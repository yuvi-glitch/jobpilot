"""Offline regressions for the source registry and the global search behavior."""
from pathlib import Path
import time
import unittest
from unittest.mock import patch

import httpx

import global_search
import india
import job_connectors as feeds
import search_rules as rules
import source_registry as directory
import sources

NOW = 1798282800

def job(**options):
    return dict(dict(
        id="one", url="https://example.com/jobs/one", role="Data Engineer", company="Example",
        source="Example board", source_key="test", source_id="r-10", mode="", location="",
        exp=[], salary=[], pay="", date=NOW, kind="", body="", apply="", brand="",
    ), **options)

def query(**options):
    return dict(dict(role="Data Engineer",scope="worldwide",countries=[],location="",early_career=False,
                     currency="INR", unknown=True),**options)

def prepared(**options):
    value=rules.decorate(job(**options),NOW)
    value["provenance"]=[{k:value[k] for k in ("source","source_key","url","source_id","locations")}]
    return value

class Registry(unittest.TestCase):
    def test_complete_appendix(self):
        baseline = Path(__file__).with_name("appendix_names.txt").read_text(encoding="utf-8").splitlines()
        names = [entry["original"] for entry in directory.registry() if "original" in entry]
        self.assertEqual(len(set(baseline)), 240)
        self.assertCountEqual(names,baseline)

    def test_original_sources_preserved(self):
        rows = directory.registry()
        self.assertEqual(set(india.PORTALS), {r["original_portal"] for r in rows if "original_portal" in r})
        self.assertEqual({f"{p}:{b}" for p,b in sources.boards() if b},
                         {r["original_board"] for r in rows if "original_board" in r})
        self.assertEqual(set(sources.URLS)-set(sources.BOARDS),
                         {r["connector"] for r in rows if r.get("connector") in sources.URLS and not r.get("board")})
        self.assertTrue(directory.OTHER_ORIGINAL <= {r["id"] for r in rows})
        self.assertEqual(len(rows),len({r["id"] for r in rows}))
        self.assertEqual(len(rules.COUNTRIES),249)

    def test_destination_validation(self):
        for url in ("http://example.com", "https://user@example.com","https://127.0.0.1",
                    "https://jobs.lever.co/example/a-posting", "https://example.com:8080"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                directory.custom_source("Test",url,[])
        with patch("source_registry.socket.getaddrinfo",return_value=[(None,None,None,"",("10.0.0.1",443))]):
            with self.assertRaises(ValueError):
                directory.custom_source("Test","https://example.com",[])
        row = directory.custom_source("Test","https://jobs.smartrecruiters.com/Example",["India"])
        self.assertEqual(row["countries"],["IN"])
        self.assertEqual(row["connector"],"sr")

class Matching(unittest.TestCase):
    def test_india_mixed_and_multiple_locations(self):
        vacancy = prepared(location="Chennai, India",locations=["Berlin, Deutschland","Dubai, UAE"])
        self.assertEqual(vacancy["countries"],["AE","DE","IN"])
        for q in (query(scope="india",location="Chennai"),query(scope="international"),
                  query(scope="countries",countries=["IN","DE","AE"]),query(location="DE")):
            self.assertEqual(rules.reject(vacancy,q),"")
        self.assertEqual(rules.reject(vacancy,query(scope="international",location="Chennai")),"location")
        self.assertEqual(rules.location_countries("Chicago, IL"),{"US"})
        self.assertEqual(rules.location_countries("Bengaluru · Amsterdam"),{"IN","NL"})

    def test_eligibility_negation_and_independence(self):
        vacancy = prepared(body="No visa sponsorship is offered. Relocation assistance is available. "
                                "You must already be authorized to work. International applicants are welcome.")
        e = vacancy["eligibility"]
        self.assertEqual([e[k]["value"] for k in ("sponsorship","relocation","authorization","international","permit")],
                         ["no","yes","yes","yes","unknown"])
        self.assertIn("No visa sponsorship",e["sponsorship"]["evidence"])

    def test_data_role_is_not_generic_engineer(self):
        for title in ("Software Engineer", "Sales Engineer", "Data Privacy Security Engineer"):
            self.assertEqual(sources.evidence(job(role=title,body="Process data using Snowflake."),"Data Engineer")[0],0)
        for title in ("Senior Data Engineer", "Data Platform Engineer", "Ingénieur de données"):
            self.assertGreater(sources.evidence(job(role=title),"Data Engineer")[0],0)
        self.assertGreater(sources.evidence(job(role="Data Engineer",body="Snowflake and dbt."),"Snowflake Developer")[0],0)

    def test_remote_eligibility(self):
        q=query(scope="remote_india",unknown_eligibility=True)
        for loc, body in [("US only",""),("Remote (US only)",""),("","Remote positions are US-only."),
                          ("Worldwide","Work remotely from anywhere except India.")]:
            with self.subTest(loc=loc,body=body):
                vacancy=prepared(mode="Remote",location=loc,body=body)
                self.assertEqual(rules.reject(vacancy,q),"eligibility")
        for loc in ("Worldwide","India"):
            vacancy=prepared(mode="Remote",location=loc)
            self.assertEqual(rules.reject(vacancy,query(scope="remote_india")),"")
        generic=prepared(mode="Remote",location="Remote")
        self.assertEqual(rules.reject(generic,query(scope="remote_worldwide")),"eligibility")
        self.assertEqual(rules.reject(generic,q),"")

    def test_unknown_location_and_old_data(self):
        no_location=prepared()
        self.assertEqual(no_location["countries"],[])
        self.assertEqual(rules.reject(no_location,query()),"")
        self.assertEqual(rules.reject(no_location,query(scope="india")),"location")
        self.assertEqual(rules.reject(no_location,query(scope="india",unknown_location=True)),"")
        old=prepared(location="Pune",salary=["INR",1400000])
        self.assertEqual(old["compensation"],{"currency":"INR","amounts":[1400000],"period":"annual"})
        self.assertEqual(rules.reject(old,query(salary=1300000)),"")

    def test_pay_conversion_and_period(self):
        salary={"currency":"EUR","amounts":[4000,5000],"period":"monthly"}
        rates={"rates":{"EUR":90},"date":"2026-12-25"}
        j=rules.decorate(job(compensation=salary),NOW,rates)
        self.assertEqual(j["inr_estimate"]["annual"],[4320000,5400000])
        self.assertEqual(rules.reject(j,query(salary=5500000),rates),"salary")
        self.assertEqual(rules.annual_amounts(dict(salary,period="hourly"),"INR",rates),[])
        self.assertEqual(rules.annual_amounts(salary,"USD",rates),[])
        self.assertEqual(rules.reject(j,query(salary=100000,unknown=False)),"unknown")

    def test_identity_and_notifications(self):
        a=prepared(req_id="req-1",location="Chennai")
        b=prepared(id="two",url="https://example.com/jobs/two",source_id="r-20",req_id="req-2",location="Chennai")
        c=prepared(id="three",url="https://other.example/jobs/3",source_id="r-30",source_key="second",
                   req_id="req-1",location="Berlin")
        combined=global_search.merge_jobs([(0,a),(1,b),(2,c)])
        self.assertEqual(len(combined),2)
        self.assertEqual(combined[0][1]["locations"],["Chennai","Berlin"])
        self.assertEqual(len(combined[0][1]["provenance"]),2)
        state, notices=global_search.new_matches("search",[a],{},NOW)
        self.assertEqual(notices,[])
        state, notices=global_search.new_matches("search",[c,b],state,NOW+3)
        self.assertEqual([n["id"] for n in notices],["two"])
        self.assertEqual(global_search.new_matches("search",[a,b,c],state,NOW+6)[1],[])

class Provider(unittest.TestCase):
    def setUp(self):
        self.cache={}
        self.read=lambda k,d:self.cache.get(k,d)
        self.write=self.cache.__setitem__

    def test_himalayas_pagination_shape(self):
        called=[]
        def handler(request):
            page=int(request.url.params["page"])
            called.append(page)
            self.assertEqual(request.url.params["country"],"IN")
            row=dict(guid=f"https://himalayas.app/companies/example/jobs/{page}",title="Data Engineer",
                     companyName="Example",applicationLink=f"https://example.org/jobs/{page}",locationRestrictions=["IN"])
            return httpx.Response(200,json={"jobs":[row] if page<=2 else []})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client, patch("job_connectors.acquire_slot"):
            source=next(r for r in directory.registry() if r["id"]=="himalayas")
            data,notes=feeds.retrieve(source,query(scope="remote_india"),client,self.read,self.write,{})
        self.assertEqual(called,[1,2,3])
        self.assertEqual(len(data),2)
        self.assertFalse(notes)

    def test_http_failure_retry_after_and_no_redirect(self):
        def handler(request):
            if "redirect" in request.url.path:
                return httpx.Response(302,headers={"Location":"https://127.0.0.1/private"})
            return httpx.Response(429,headers={"Retry-After":"3600"})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client, patch("job_connectors.acquire_slot"):
            for suffix, message in (("redirect","redirects blocked"),("rate","Retry-After")):
                with self.assertRaisesRegex(feeds.FeedError,message):
                    feeds.fetch_json(client,"https://example.com/"+suffix,None,time.monotonic()+2,self.read,self.write)
        self.assertGreater(self.cache["retry/example.com"],time.time()+3590)

    def test_cache_freshness_and_failure(self):
        source=next(r for r in directory.registry() if r["id"]=="remotive")
        with patch("job_connectors.retrieve",return_value=([job()],[])) as call:
            self.assertEqual(feeds.saved_response(source,query(),None,self.read,self.write,{})[2],"live")
            self.assertEqual(feeds.saved_response(source,query(),None,self.read,self.write,{})[2],"cached")
            self.assertEqual(call.call_count,1)
        record=next(iter(self.cache.values()))
        record["stamp"]-=source["ttl"]+30
        with patch("job_connectors.retrieve",side_effect=feeds.FeedError("HTTP 503")):
            self.assertEqual(feeds.saved_response(source,query(),None,self.read,self.write,{})[2],"stale cache")
            record["stamp"]-=86400
            self.assertEqual(feeds.saved_response(source,query(),None,self.read,self.write,{})[2],"failed")

    def test_custom_remotive_category_shares_provider_cache(self):
        source=directory.custom_source("Data feed","https://remotive.com/api/remote-jobs?category=data",[])
        base=next(row for row in directory.registry() if row["id"]=="remotive")
        records=[job(category="Data and Analytics"),job(category="Software Development",source_id="other")]
        with patch("job_connectors.retrieve",return_value=(records,[])) as call:
            self.assertEqual(len(feeds.saved_response(base,query(),None,self.read,self.write,{})[0]),2)
            data,_,status,_,_=feeds.saved_response(source,query(),None,self.read,self.write,{})
            self.assertEqual(status,"cached")
            self.assertEqual(len(data),1)
            self.assertEqual(call.call_count,1)

    def test_report_isolates_provider_errors(self):
        rows = [dict(id=p,name=p,connector=p,countries=["*"],enabled=True,method="api") for p in ("a","b","c")]
        results={"a":([job()],[],"live",NOW,None),"b":([],[],"failed",0,"HTTP 503"),"c":([],[],"live",NOW,None)}
        with patch("source_registry.registry",return_value=rows), patch("job_connectors.saved_response",side_effect=
                   lambda row,*args:results[row["id"]]):
            report=global_search.search(query(),read=self.read,write=self.write,imports={},sheets=0,
                                        progress=lambda **_:None,profile={},secrets={})
        statuses={r["id"]:r["status"] for r in report["coverage"]}
        self.assertEqual(statuses,{"a":"live","b":"failed","c":"valid zero results"})
        self.assertEqual(report["summary"]["succeeded"],2)
        self.assertEqual(len(report["jobs"]),1)

if __name__=="__main__":
    unittest.main()
