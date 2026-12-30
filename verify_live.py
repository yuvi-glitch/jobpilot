"""Run the requested read-only searches against the app in an isolated test store."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from fastapi.testclient import TestClient

CASES = [
    ("Data Engineer", "Chennai", "india"),
    ("Data Engineer", "Bengaluru", "india"),
    ("Data Engineer", "Germany", "worldwide"),
    ("Data Engineer", "Singapore", "worldwide"),
    ("Data Engineer", "Dubai", "worldwide"),
    ("Data Engineer", "Canada", "worldwide"),
    ("Data Engineer", "Australia", "worldwide"),
    ("Snowflake Developer", "Chennai", "india"),
    ("Snowflake Developer", "Switzerland", "worldwide"),
    ("Analytics Engineer", "Netherlands", "worldwide"),
    ("dbt Developer", "UK", "worldwide"),
    ("Data Engineer", "", "countries", {"countries":["IN","DE","AE"]}),
    ("Data Engineer", "", "international"),
    ("Data Engineer", "", "worldwide"),
    ("Data Engineer", "", "remote_india"),
    ("Data Engineer", "", "remote_worldwide"),
    ("Data Engineer", "", "worldwide", {"sponsorship":"yes"}),
]

def main():
    with TemporaryDirectory(prefix="live-",dir=Path(".venv").resolve()) as isolated:
        os.environ["JOBPILOT_DATA"] = isolated
        import app
        client = TestClient(app.app,base_url="http://127.0.0.1:8741",headers={"x-jobpilot":"local"})
        output = []
        target = Path("LIVE_CHECKS.json")
        for role, location, scope, *options in CASES:
            params = dict(role=role,location=location,scope=scope,**(options[0] if options else {}))
            start = time.monotonic()
            response = client.post("/api/search",json=params)
            data = response.json()
            entry = dict(query=params,http=response.status_code,seconds=round(time.monotonic()-start,1))
            if response.is_success:
                entry.update(stamp=data["stamp"],summary=data["summary"],matches=len(data["jobs"]),
                             countries=data["dashboard"]["country"],
                             examples=[dict(url=j["url"], role=j["role"], location=j["location"], source=j["source"],
                                            freshness=j["freshness"]) for j in
                                       sorted(data["jobs"],key=lambda listing:(listing["score"],listing["date"]),reverse=True)[:4]],
                             sources=[{k:r[k] for k in ("id","status","retrieved","matched","unique","freshness","error")
                                       if k in r} for r in client.get("/api/sources").raise_for_status().json() if r.get("attempted") or r.get("freshness")
                                       or r.get("connector") and r["status"] != "link only"])
            else:
                entry["error"] = data.get("detail","Unavailable")
            output.append(entry)
            target.write_text(json.dumps(output, ensure_ascii=False, indent=2)+"\n",encoding="utf-8")
            print(params, entry.get("matches"), entry.get("summary") or entry.get("error"), flush=True)
        app.db.close()

if __name__ == "__main__":
    main()
