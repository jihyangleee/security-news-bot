#!/usr/bin/env python3
"""보안 뉴스 → Discord 봇

feeds.yaml에 적힌 RSS/Atom 피드와 CISA KEV(JSON)를 읽어서,
아직 보내지 않은 글만 Discord 웹훅으로 보냅니다.
이미 보낸 글은 state/seen.json에 기록합니다.

사용법:
    DISCORD_WEBHOOK_URL=... python bot.py          # 실제 전송
    python bot.py --dry-run                         # 전송/저장 없이 출력만
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import feedparser
import requests
import yaml

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "feeds.yaml"
STATE_PATH = BASE_DIR / "state" / "seen.json"

USER_AGENT = "Mozilla/5.0 (compatible; security-news-bot/1.0)"
HTTP_TIMEOUT = 20

# Discord 제한: 메시지당 embed 10개, embed 제목 256자, 메시지 전체 embed 6000자
EMBEDS_PER_MESSAGE = 10
EMBED_TITLE_MAX = 256
MESSAGE_EMBED_CHAR_BUDGET = 5500  # 6000보다 여유 있게
DISCORD_MAX_RETRIES = 5
SLEEP_BETWEEN_MESSAGES = 1.0


@dataclass
class Item:
    id: str
    title: str
    url: str
    summary: str = ""
    date: str = ""
    fields: list[tuple[str, str]] = field(default_factory=list)


# ─────────────────────────── 유틸 ───────────────────────────

def log(msg: str) -> None:
    print(msg, flush=True)


def warn(msg: str) -> None:
    # GitHub Actions에서 경고 주석으로 표시됨
    print(f"::warning::{msg}", flush=True)


def clean_text(raw: str) -> str:
    """HTML 태그 제거, 엔티티 해제, 공백 정리."""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def normalize_id(value: str) -> str:
    return value.strip().split("#", 1)[0].rstrip("/")


def parse_color(value) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return int(value.lstrip("#").replace("0x", ""), 16)
    return 0x5865F2  # Discord 기본 파란색


def contains_any(text: str, keywords: list[str]) -> bool:
    low = text.lower()
    return any(k.lower() in low for k in keywords)


# ─────────────────────────── 상태 ───────────────────────────

def load_state() -> dict[str, list[str]]:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            warn("state/seen.json을 읽지 못해 새로 시작합니다.")
    return {}


def save_state(state: dict[str, list[str]]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )


# ─────────────────────────── 수집 ───────────────────────────

def http_get(url: str) -> requests.Response:
    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    return resp


def fetch_rss(feed: dict) -> list[Item]:
    """RSS/Atom 피드를 읽어 문서 순서(보통 최신순) 그대로 반환."""
    resp = http_get(feed["url"])
    # KISA 피드처럼 XML 선언 앞에 빈 줄이 있는 경우 대비
    parsed = feedparser.parse(resp.content.lstrip())
    if not parsed.entries:
        reason = getattr(parsed, "bozo_exception", "글이 없음")
        raise ValueError(f"피드를 해석하지 못했습니다: {reason}")

    items = []
    for e in parsed.entries:
        link = (e.get("link") or "").strip()
        raw_id = e.get("id") or link or e.get("title", "")
        if not raw_id:
            continue
        summary = e.get("summary") or ""
        if not summary and e.get("content"):
            summary = e["content"][0].get("value", "")
        items.append(
            Item(
                id=normalize_id(raw_id),
                title=clean_text(e.get("title", "(제목 없음)")),
                url=link,
                summary=clean_text(summary),
                # 보안뉴스·KISA는 날짜가 표준 형식이 아니라서 원문 문자열을 그대로 씀
                date=(e.get("published") or e.get("updated") or "").strip(),
            )
        )
    return items


def fetch_cisa_kev(feed: dict) -> list[Item]:
    """CISA KEV JSON → 추가일 최신순."""
    data = http_get(feed["url"]).json()
    vulns = sorted(
        data.get("vulnerabilities", []),
        key=lambda v: (v.get("dateAdded", ""), v.get("cveID", "")),
        reverse=True,
    )
    items = []
    for v in vulns:
        cve = v.get("cveID", "").strip()
        if not cve:
            continue
        ransomware = v.get("knownRansomwareCampaignUse", "Unknown")
        items.append(
            Item(
                id=cve,
                title=f"{cve} · {v.get('vendorProject', '')} {v.get('product', '')}".strip(),
                url=f"https://nvd.nist.gov/vuln/detail/{cve}",
                summary=clean_text(
                    f"{v.get('vulnerabilityName', '')}. {v.get('shortDescription', '')}"
                ),
                date=v.get("dateAdded", ""),
                fields=[
                    ("KEV 추가일", v.get("dateAdded", "-")),
                    ("조치 기한(미 연방기관)", v.get("dueDate", "-")),
                    ("랜섬웨어 악용", "확인됨" if ransomware == "Known" else "미확인"),
                ],
            )
        )
    return items


FETCHERS = {"rss": fetch_rss, "cisa_kev": fetch_cisa_kev}


def apply_filters(items: list[Item], feed: dict) -> list[Item]:
    include = feed.get("include_keywords") or []
    exclude = feed.get("exclude_keywords") or []
    scope = feed.get("keyword_scope", "all")

    def target(it: Item) -> str:
        return it.title if scope == "title" else f"{it.title} {it.summary}"

    if include:
        items = [it for it in items if contains_any(target(it), include)]
    if exclude:
        items = [it for it in items if not contains_any(target(it), exclude)]
    return items


# ─────────────────────────── Discord ───────────────────────────

def build_embed(item: Item, feed: dict, settings: dict) -> dict:
    title = item.title
    if contains_any(title, settings.get("highlight_keywords") or []):
        title = "🚨 " + title
    embed = {
        "title": truncate(title, EMBED_TITLE_MAX),
        "color": parse_color(feed.get("color")),
        "footer": {"text": truncate(f"{feed['name']} · {item.date}" if item.date else feed["name"], 200)},
    }
    if item.url.startswith("http"):
        embed["url"] = item.url
    if item.summary:
        embed["description"] = truncate(item.summary, int(settings.get("summary_length", 200)))
    if item.fields:
        embed["fields"] = [{"name": n, "value": truncate(str(v) or "-", 100), "inline": True} for n, v in item.fields]
    return embed


def embed_size(embed: dict) -> int:
    size = len(embed.get("title", "")) + len(embed.get("description", "")) + len(embed["footer"]["text"])
    for f in embed.get("fields", []):
        size += len(f["name"]) + len(f["value"])
    return size


def chunk_embeds(embeds: list[dict]) -> list[list[dict]]:
    chunks, cur, cur_size = [], [], 0
    for e in embeds:
        s = embed_size(e)
        if cur and (len(cur) >= EMBEDS_PER_MESSAGE or cur_size + s > MESSAGE_EMBED_CHAR_BUDGET):
            chunks.append(cur)
            cur, cur_size = [], 0
        cur.append(e)
        cur_size += s
    if cur:
        chunks.append(cur)
    return chunks


def post_discord(webhook_url: str, embeds: list[dict]) -> None:
    payload = {"embeds": embeds, "allowed_mentions": {"parse": []}}
    for attempt in range(1, DISCORD_MAX_RETRIES + 1):
        resp = requests.post(webhook_url, json=payload, timeout=HTTP_TIMEOUT)
        if resp.status_code == 429:
            try:
                wait = float(resp.json().get("retry_after", 1.0))
            except ValueError:
                wait = float(resp.headers.get("Retry-After", 1.0))
            log(f"  Discord 속도 제한, {wait:.1f}초 대기 ({attempt}/{DISCORD_MAX_RETRIES})")
            time.sleep(wait + 0.2)
            continue
        if resp.status_code >= 500 and attempt < DISCORD_MAX_RETRIES:
            time.sleep(2 * attempt)
            continue
        if not resp.ok:
            raise RuntimeError(f"Discord 전송 실패 {resp.status_code}: {resp.text[:300]}")
        return
    raise RuntimeError("Discord 전송 재시도 횟수 초과")


# ─────────────────────────── 실행 ───────────────────────────

def process_feed(feed: dict, settings: dict, state: dict, dry_run: bool) -> tuple[int, bool]:
    """반환값: (보낸 글 수, 성공 여부)"""
    name = feed["name"]
    key = feed["url"]
    kind = feed.get("type", "rss")
    fetcher = FETCHERS.get(kind)
    if fetcher is None:
        warn(f"[{name}] 알 수 없는 type: {kind}")
        return 0, False

    try:
        items = fetcher(feed)
    except Exception as exc:  # 한 피드가 실패해도 나머지는 계속
        warn(f"[{name}] 가져오기 실패: {exc}")
        return 0, False

    first_run = key not in state
    seen = set(state.get(key, []))
    all_ids = [it.id for it in items]

    new_items = [it for it in items if it.id not in seen]
    new_items = apply_filters(new_items, feed)

    limit = int(settings.get("first_run_send", 3)) if first_run else int(settings.get("max_items_per_feed", 10))
    to_send = new_items[:limit]
    skipped = len(new_items) - len(to_send)

    if first_run:
        log(f"[{name}] 처음 실행: 기존 글 {len(items)}개를 본 것으로 표시, 최신 {len(to_send)}개 전송")
    else:
        log(f"[{name}] 새 글 {len(new_items)}개 (전송 {len(to_send)}, 한도 초과로 건너뜀 {skipped})")

    # 오래된 글부터 보내도록 뒤집기
    to_send.reverse()
    send_ids = {it.id for it in to_send}

    webhook_env = feed.get("webhook_env", "DISCORD_WEBHOOK_URL")
    webhook_url = os.environ.get(webhook_env, "")

    sent_ids: set[str] = set()
    ok = True
    if to_send:
        embeds = [build_embed(it, feed, settings) for it in to_send]
        if dry_run:
            for e in embeds:
                log(f"  [DRY] {e['title']}  {e.get('url', '')}")
            sent_ids = send_ids
        elif not webhook_url:
            warn(f"[{name}] 환경변수 {webhook_env}가 비어 있어 전송하지 않았습니다.")
            ok = False
        else:
            idx = 0
            for chunk in chunk_embeds(embeds):
                try:
                    post_discord(webhook_url, chunk)
                except Exception as exc:
                    warn(f"[{name}] {exc}")
                    ok = False
                    break
                sent_ids.update(it.id for it in to_send[idx: idx + len(chunk)])
                idx += len(chunk)
                time.sleep(SLEEP_BETWEEN_MESSAGES)

    # 보낸 글 + 보내지 않기로 한 글(필터 탈락·한도 초과·첫 실행의 기존 글)은 본 것으로 기록.
    # 전송에 실패한 글만 다음 실행에서 다시 시도.
    failed = send_ids - sent_ids
    # 현재 피드에 있는 글은 항상 전부 기억해야 다시 "새 글"로 잡히지 않음 (KEV는 1,500개 이상)
    keep = max(int(settings.get("state_keep_per_feed", 1000)), len(all_ids))
    merged = [i for i in all_ids if i not in failed]
    merged_set = set(merged)
    merged += [i for i in state.get(key, []) if i not in merged_set and i not in failed]
    state[key] = merged[:keep]
    return len(sent_ids), ok


def main() -> int:
    parser = argparse.ArgumentParser(description="보안 뉴스 → Discord 봇")
    parser.add_argument("--dry-run", action="store_true", help="전송·저장 없이 출력만")
    args = parser.parse_args()

    config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    settings = config.get("settings", {}) or {}
    feeds = config.get("feeds", []) or []

    state = load_state()
    total, failures = 0, 0
    for feed in feeds:
        sent, ok = process_feed(feed, settings, state, args.dry_run)
        total += sent
        failures += 0 if ok else 1

    if not args.dry_run:
        save_state(state)
    log(f"완료: {total}개 전송, 실패한 피드 {failures}/{len(feeds)}")
    # 모든 피드가 실패했을 때만 실패로 종료 (일부 사이트 장애로 매번 빨간불이 뜨지 않게)
    return 1 if feeds and failures == len(feeds) else 0


if __name__ == "__main__":
    sys.exit(main())
