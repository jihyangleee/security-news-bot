# 보안 뉴스 → Discord 봇

보안뉴스, 데일리시큐, ASEC(안랩), GeekNews(보안 관련 글만), KISA 공지사항·보도자료, BleepingComputer, The Hacker News, CISA KEV의 새 글을
30분마다 Discord의 국내/해외 채널로 나눠 보내는 봇입니다. GitHub Actions에서 돌아가므로 서버가 필요 없습니다.

```
feeds.yaml          보낼 피드 목록과 설정 (여기만 고치면 됨)
bot.py              수집 → 중복 제거·필터 → Discord 전송
state/seen.json     이미 보낸 글 기록 (봇이 자동으로 커밋)
.github/workflows/news.yml   30분마다 실행
tests/test_bot.py   가짜 피드·가짜 웹훅으로 동작 검증
```

## 설치 (5분)

1. **Discord 웹훅 만들기**
   국내 뉴스 채널과 해외 뉴스 채널에서 각각 하나씩 만듭니다.
   채널 설정(⚙) → 연동(Integrations) → 웹후크(Webhooks) → 새 웹후크 → **웹후크 URL 복사**

2. **GitHub 저장소 만들기**
   `.github`와 `security-news-bot` 폴더가 저장소 최상위에 오도록 바깥 폴더의 내용을 올립니다.

3. **웹훅 URL을 Secret으로 등록**
   저장소 Settings → Secrets and variables → Actions → New repository secret

   | Name | Secret |
   |---|---|
   | `DISCORD_WEBHOOK_KR` | 국내 뉴스 채널의 웹훅 URL |
   | `DISCORD_WEBHOOK_GLOBAL` | 해외 뉴스 채널의 웹훅 URL |

   > 웹훅 URL을 아는 사람은 누구나 그 채널에 글을 올릴 수 있습니다. 코드나 feeds.yaml에 직접 적지 마세요.

4. **첫 실행**
   Actions 탭 → `security-news-bot` → **Run workflow**
   처음 실행할 때는 피드마다 최신 글 3개만 보내고, 나머지 기존 글은 "본 것"으로 기록합니다.
   이후에는 새로 올라온 글만 갑니다.

## 설정 바꾸기 (`feeds.yaml`)

| 항목 | 뜻 |
|---|---|
| `first_run_send` | 처음 보는 피드에서 보낼 최신 글 수 (0이면 처음엔 안 보냄) |
| `max_items_per_feed` | 한 번 실행에 피드당 최대 전송 수. 넘치는 글은 건너뜀 |
| `highlight_keywords` | 제목에 있으면 🚨 표시 |
| `include_keywords` | 이 단어가 들어간 글만 보냄 (GeekNews에 사용 중) |
| `exclude_keywords` | 이 단어가 들어간 글은 빼고 보냄 |
| `keyword_scope` | `title`이면 제목만, `all`이면 제목+요약에서 키워드 검사 |
| `webhook_env` | 보낼 채널. 국내는 `DISCORD_WEBHOOK_KR`, 해외는 `DISCORD_WEBHOOK_GLOBAL` (채널을 더 늘리려면 Secret과 워크플로의 `env`에도 추가) |

피드 추가는 `feeds` 목록에 `name`, `url`, `webhook_env`를 넣으면 됩니다. RSS와 Atom 모두 됩니다.

### 들어 있는 피드

| 이름 | 주소 | 비고 |
|---|---|---|
| 보안뉴스 | https://www.boannews.com/rss/allArticle.xml | 섹션별 피드 목록: https://www.boannews.com/rssIndex.html |
| GeekNews | https://news.hada.io/rss/news | 보안 키워드가 제목에 있는 글만 |
| 데일리시큐 | https://www.dailysecu.com/rss/allArticle.xml | 전체기사 |
| ASEC (안랩) | https://asec.ahnlab.com/ko/feed/ | 악성코드·위협 분석 블로그 |
| KISA 공지사항 | https://kisa.or.kr/rss/401 | 목록: https://kisa.or.kr/702 |
| KISA 보도자료 | https://kisa.or.kr/rss/402 | |
| BleepingComputer | https://www.bleepingcomputer.com/feed/ | |
| The Hacker News | https://feeds.feedburner.com/TheHackersNews | |
| CISA KEV | https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json | 실제 악용이 확인된 취약점. NVD 링크로 연결 |

> 보안뉴스의 예전 주소(`media/news_rss.xml`)는 사이트 개편 뒤 홈페이지로 연결되어 동작하지 않습니다.

## 로컬에서 확인

```bash
pip install -r requirements.txt
python bot.py --dry-run        # 보내지 않고 무엇을 보낼지만 출력 (state도 저장 안 함)
python tests/test_bot.py       # 가짜 피드·가짜 웹훅으로 동작 검증
```

## 동작 방식과 주의점

- **중복 판단은 링크(또는 Atom의 id)로 합니다.** 보안뉴스와 KISA 피드는 날짜 형식이 표준(RFC 822)이 아니고 `guid`가 없어서, 날짜는 표시용으로만 씁니다.
- Discord 전송에 실패한 글은 기록하지 않으므로 다음 실행 때 다시 보냅니다. 속도 제한(429)을 받으면 Discord가 알려 준 시간만큼 기다렸다가 다시 보냅니다.
- 한 피드가 실패해도 나머지는 계속 처리합니다. 모든 피드가 실패했을 때만 워크플로가 실패로 표시됩니다.
- GitHub 예약 실행은 UTC 기준이고, 부하에 따라 몇 분 늦게 실행될 수 있습니다.
- 공개 저장소에서 오랫동안 활동이 없으면 예약 실행이 자동으로 꺼질 수 있습니다. 그러면 Actions 탭에서 다시 켜세요.
- 비공개 저장소는 Actions 사용 시간에 월 한도가 있습니다. 30분마다 돌리면 한 달에 약 1,440번 실행되니, 쓰는 플랜의 한도를 확인한 뒤 주기(`cron`)를 정하세요.
