"""End-to-end check against a running container (used by CI): python -m scripts.smoke_test URL"""
import http.cookiejar
import json
import re
import sys
import time
import urllib.parse
import urllib.request

base = sys.argv[1]
questions = sys.argv[2:] or ["What are the symptoms of asthma?"]
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(path, data=None, headers=None):
    return opener.open(urllib.request.Request(base + path, data=data, headers=headers or {}), timeout=60).read().decode()


for _ in range(60):
    try:
        ready = json.loads(call("/api/ready"))
        break
    except Exception:
        time.sleep(2)
else:
    sys.exit("server never became ready")
assert ready["rag_loaded"], ready

token = re.search(r'name="csrf_token" value="([^"]+)"', call("/register")).group(1)
form = {"csrf_token": token, "username": f"smoke{int(time.time())}", "password": "CorrectHorse42", "confirm": "CorrectHorse42"}
page = call("/register", urllib.parse.urlencode(form).encode())
token = re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)

for q in questions:
    for expected in ("rag", "cache"):
        body = call("/api/chat", json.dumps({"message": q}).encode(),
                    {"Content-Type": "application/json", "X-CSRFToken": token})
        events = [json.loads(x[6:]) for x in body.split("\n\n") if x.startswith("data: ")]
        meta = next(e for e in events if e["type"] == "meta")
        assert events[-1].get("route") == expected, (q, expected, events[-1])
    top = meta["sources"][0]
    print(f"OK {q} -> p.{top['page']} score {top['score']}: {top['excerpt'][:90]!r}")
assert len(json.loads(call("/api/conversations"))["conversations"]) == 2 * len(questions)
print("smoke test passed")
