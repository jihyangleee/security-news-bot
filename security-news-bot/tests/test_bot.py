"""bot.py 동작 검증: 가짜 피드 + 가짜 Discord 웹훅 서버."""
import json
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402

# ───────── 가짜 Discord ─────────
RECEIVED = []
MODE = {"first_429": True, "fail": False}


class Hook(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if MODE["fail"]:
            self.send_response(400); self.end_headers(); self.wfile.write(b'{"message":"bad"}'); return
        if MODE["first_429"]:
            MODE["first_429"] = False
            self.send_response(429); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(b'{"retry_after": 0.1, "global": false}'); return
        RECEIVED.append(body)
        self.send_response(204); self.end_headers()


srv = HTTPServer(("127.0.0.1", 0), Hook)
threading.Thread(target=srv.serve_forever, daemon=True).start()
WEBHOOK = f"http://127.0.0.1:{srv.server_port}/hook"
bot.SLEEP_BETWEEN_MESSAGES = 0

# ───────── 가짜 피드 ─────────
def boan_rss(n):
    items = "".join(
        f"<item><title>보안뉴스 기사 {i}</title><link>https://www.boannews.com/news/articleView.html?idxno={i}</link>"
        f"<description><![CDATA[<p>요약 &amp; 내용 {i}</p>]]></description><pubDate>2026-12-14 09:{i:02d}:00</pubDate></item>"
        for i in range(n, 0, -1))  # 최신순
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>보안뉴스 - 전체기사</title><link></link><description>x</description>{items}</channel></rss>'.encode()


GEEK_TITLES = ["Pharo 14 출시", "Chrome 제로데이 취약점 패치", "CSS-Tricks 소유주 변경", "npm 공급망 공격 분석",
               "Show GN: 음악 서비스", "OpenSSH 신규 CVE-2026-1234", "Rust 2026 로드맵", "대형 커머스 개인정보 유출"]


def geek_atom():
    entries = "".join(
        f"<entry><title>{t}</title><link rel='alternate' href='https://news.hada.io/topic?id={100-i}'/>"
        f"<id>https://news.hada.io/topic?id={100-i}</id><updated>2026-12-14T0{i}:00:00+09:00</updated>"
        f"<content type='html'>&lt;p&gt;보안 이야기도 조금 {i}&lt;/p&gt;</content></entry>"
        for i, t in enumerate(GEEK_TITLES))
    return f"<?xml version='1.0' encoding='UTF-8'?><feed xmlns='http://www.w3.org/2005/Atom'><title>GeekNews</title>{entries}</feed>".encode()


def kev_json(n):
    vulns = [{"cveID": f"CVE-2026-{i:05d}", "vendorProject": "Vendor", "product": f"Prod{i}",
              "vulnerabilityName": f"Vuln {i}", "shortDescription": "desc", "dateAdded": f"2026-{1 + i // 400:02d}-{1 + i % 28:02d}",
              "dueDate": "2027-01-01", "knownRansomwareCampaignUse": "Known" if i % 2 else "Unknown"} for i in range(n)]
    return {"vulnerabilities": vulns}


FEEDS = {"boan": 5, "kev": 1200, "geek": True}


class Resp:
    def __init__(self, content=b"", js=None):
        self.content, self._js = content, js

    def json(self):
        return self._js


def fake_get(url):
    if "boannews" in url:
        return Resp(boan_rss(FEEDS["boan"]))
    if "hada" in url:
        return Resp(geek_atom())
    if "cisa" in url:
        return Resp(js=kev_json(FEEDS["kev"]))
    if "broken" in url:
        raise bot.requests.HTTPError("503 Service Unavailable")
    raise AssertionError(url)


bot.http_get = fake_get

tmp = Path(tempfile.mkdtemp())
cfg = {
    "settings": {"first_run_send": 3, "max_items_per_feed": 10, "summary_length": 50,
                 "highlight_keywords": ["제로데이"], "state_keep_per_feed": 1000},
    "feeds": [
        {"name": "보안뉴스", "url": "https://www.boannews.com/rss/allArticle.xml", "color": "#1F6FEB"},
        {"name": "GeekNews", "url": "https://news.hada.io/rss/news", "keyword_scope": "title",
         "include_keywords": ["보안", "취약점", "공급망 공격", "제로데이", "CVE-", "유출"]},
        {"name": "CISA KEV", "type": "cisa_kev", "url": "https://www.cisa.gov/kev.json", "color": "#DC2626"},
        {"name": "깨진 피드", "url": "https://broken.example/rss"},
    ],
}
(tmp / "feeds.yaml").write_text(bot.yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
bot.CONFIG_PATH = tmp / "feeds.yaml"
bot.STATE_PATH = tmp / "state" / "seen.json"

import os  # noqa: E402
os.environ["DISCORD_WEBHOOK_URL"] = WEBHOOK


def run(*args):
    sys.argv = ["bot.py", *args]
    return bot.main()


def titles(start):
    return [e["title"] for msg in RECEIVED[start:] for e in msg["embeds"]]


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        sys.exit(1)


# 0) dry-run은 상태를 저장하지 않음
run("--dry-run")
check(not bot.STATE_PATH.exists(), "dry-run은 state를 쓰지 않음")
check(RECEIVED == [], "dry-run은 Discord로 보내지 않음")

# 1) 첫 실행
print("\n=== 1차 실행 (첫 실행) ===")
rc = run()
t = titles(0)
print(t)
check(rc == 0, "일부 피드 실패해도 종료코드 0")
check(t[:3] == ["보안뉴스 기사 3", "보안뉴스 기사 4", "보안뉴스 기사 5"], "보안뉴스: 최신 3개를 오래된 순으로 전송")
geek = [x for x in t if "기사" not in x and "CVE-2026-0" not in x]
check(geek == ["OpenSSH 신규 CVE-2026-1234", "npm 공급망 공격 분석", "🚨 Chrome 제로데이 취약점 패치"],
      "GeekNews: 보안 키워드 글 중 최신 3개만 (오래된 순)")
check(not any("Pharo" in x or "CSS" in x for x in t), "GeekNews: 보안과 무관한 글은 제외")
kev = [x for x in t if x.startswith("CVE-")]
check(len(kev) == 3, "KEV: 처음엔 최신 3개만")
emb0 = RECEIVED[0]["embeds"][0]
check("<p>" not in emb0["description"] and "&amp;" not in emb0["description"], "요약에서 HTML 제거·엔티티 해제")
check(emb0["footer"]["text"].startswith("보안뉴스 · 2026-12-14"), "비표준 날짜 문자열을 footer에 그대로 표시")
check(all(len(m["embeds"]) <= 10 for m in RECEIVED), "메시지당 embed 10개 이하")
state = json.loads(bot.STATE_PATH.read_text())
check(len(state["https://www.cisa.gov/kev.json"]) == 1200, "KEV 1200개 전부 기억 (상한 1000 넘어도)")
check("https://broken.example/rss" not in state, "실패한 피드는 state에 안 들어감 → 다음에 첫 실행으로 처리")

# 2) 재실행: 중복 없음
print("\n=== 2차 실행 (변화 없음) ===")
n = len(RECEIVED)
run()
check(len(RECEIVED) == n, "새 글이 없으면 아무것도 보내지 않음")

# 3) 새 글 추가 + 한도 초과
print("\n=== 3차 실행 (보안뉴스 +2, KEV +15) ===")
FEEDS["boan"], FEEDS["kev"] = 7, 1215
n = len(RECEIVED)
run()
t = titles(n)
print(t)
check(t[:2] == ["보안뉴스 기사 6", "보안뉴스 기사 7"], "보안뉴스 새 글 2개만 오래된 순으로")
check(len([x for x in t if x.startswith("CVE-")]) == 10, "KEV 15개 중 한도 10개만 전송")
n = len(RECEIVED)
run()
check(len(RECEIVED) == n, "한도 초과로 건너뛴 글도 다시 보내지 않음")

# 4) Discord 실패 시 다음 실행에서 재시도
print("\n=== 4차 실행 (Discord 400 실패 → 복구) ===")
FEEDS["boan"] = 8
MODE["fail"] = True
n = len(RECEIVED)
run()
check(len(RECEIVED) == n, "실패 시 전송 기록 없음")
MODE["fail"] = False
run()
check(titles(n) == ["보안뉴스 기사 8"], "실패했던 글을 다음 실행에서 재전송")

# 5) 강조 키워드 (제로데이 → 🚨)
all_t = titles(0)
e = bot.build_embed(bot.Item(id="x", title="Chrome 제로데이 취약점 패치", url="https://a"), {"name": "G"}, cfg["settings"])
check(e["title"].startswith("🚨 "), "강조 키워드가 있으면 🚨 표시")
check(MODE["first_429"] is False, "429 응답 후 retry_after 만큼 기다렸다 재전송 성공")

# 6) 모든 피드 실패 시 종료코드 1
bot.http_get = lambda url: (_ for _ in ()).throw(bot.requests.HTTPError("down"))
check(run() == 1, "모든 피드가 실패하면 종료코드 1")
print("\n모든 검사 통과")
