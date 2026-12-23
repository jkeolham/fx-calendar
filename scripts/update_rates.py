#!/usr/bin/env python3
"""USD/KRW 일간 환율을 무료 공개 API에서 받아 data.json의 rates와 updated를 갱신한다.

사용법:
    python3 scripts/update_rates.py [data.json 경로] [--dry-run] [--today YYYY-MM-DD]

동작:
    1) 1순위  https://api.frankfurter.dev/v1/latest?from=USD&to=KRW  (ECB 기준환율, 키 불필요)
    2) 폴백   https://open.er-api.com/v6/latest/USD                  (키 불필요)
    받은 환율을 날짜 키로 rates에 넣고(같은 날짜는 덮어쓰기), 최근 365일만 남긴 뒤
    updated를 가장 최신 날짜로 맞춘다. 바뀐 내용이 있을 때만 파일을 다시 쓴다.
    (GitHub Actions는 이 스크립트 실행 뒤 `git diff`가 있을 때만 커밋한다.)

종료 코드:
    0  갱신 성공 또는 변경 없음
    1  환율 조회 실패 / 데이터 검증 실패
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.error
import urllib.request

FRANKFURTER_URL = "https://api.frankfurter.dev/v1/latest?from=USD&to=KRW"
ERAPI_URL = "https://open.er-api.com/v6/latest/USD"
KST = dt.timezone(dt.timedelta(hours=9))
MIN_RATE = 500.0
MAX_RATE = 5000.0
KEEP_DAYS = 365
USER_AGENT = "fx-calendar-rates-updater/1.0 (+https://github.com/jkeolham/fx-calendar)"


class FetchError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# 네트워크
# --------------------------------------------------------------------------
def http_get_json(url: str, timeout: float = 20.0):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200) or 200
            body = resp.read().decode("utf-8")
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        raise FetchError(f"{url}: {exc}") from exc
    if status != 200:
        raise FetchError(f"{url}: HTTP {status}")
    try:
        return json.loads(body)
    except ValueError as exc:
        raise FetchError(f"{url}: JSON 아님 ({exc})") from exc


def parse_frankfurter(payload) -> tuple[str, float]:
    if not isinstance(payload, dict):
        raise FetchError("frankfurter: 응답 형식 오류")
    date = payload.get("date")
    rates = payload.get("rates")
    if not isinstance(date, str) or not isinstance(rates, dict) or "KRW" not in rates:
        raise FetchError("frankfurter: date/rates.KRW 없음")
    return date, _validated_rate(rates["KRW"], "frankfurter")


def parse_erapi(payload) -> tuple[str, float]:
    if not isinstance(payload, dict) or payload.get("result") != "success":
        raise FetchError("open.er-api: result != success")
    rates = payload.get("rates")
    if not isinstance(rates, dict) or "KRW" not in rates:
        raise FetchError("open.er-api: rates.KRW 없음")
    unix = payload.get("time_last_update_unix")
    if isinstance(unix, (int, float)) and unix > 0:
        date = dt.datetime.fromtimestamp(unix, tz=KST).date().isoformat()
    else:
        date = dt.datetime.now(tz=KST).date().isoformat()
    return date, _validated_rate(rates["KRW"], "open.er-api")


def fetch_rate() -> tuple[str, float, str]:
    """(YYYY-MM-DD, 환율, 출처 이름)을 돌려준다. 1순위 실패 시 2순위로 폴백한다."""
    errors = []
    try:
        return (*parse_frankfurter(http_get_json(FRANKFURTER_URL)), "frankfurter")
    except FetchError as exc:
        errors.append(str(exc))
    try:
        return (*parse_erapi(http_get_json(ERAPI_URL)), "open.er-api")
    except FetchError as exc:
        errors.append(str(exc))
    raise FetchError(" | ".join(errors))


# --------------------------------------------------------------------------
# 데이터 갱신 (순수 함수 — 단위 테스트 대상)
# --------------------------------------------------------------------------
def _validated_rate(value, source: str) -> float:
    try:
        rate = float(value)
    except (TypeError, ValueError) as exc:
        raise FetchError(f"{source}: 환율 숫자가 아님 ({value!r})") from exc
    if not (MIN_RATE <= rate <= MAX_RATE):
        raise FetchError(f"{source}: 환율 범위 밖 ({rate})")
    return round(rate, 1)


def valid_date(s) -> bool:
    if not isinstance(s, str) or len(s) != 10:
        return False
    try:
        return dt.date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


def clean_rates(raw) -> list[list]:
    out: dict[str, float] = {}
    if not isinstance(raw, list):
        return []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        d, v = item[0], item[1]
        if isinstance(d, str) and valid_date(d.strip()):
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            if MIN_RATE <= fv <= MAX_RATE:
                out[d.strip()] = round(fv, 1)
    return [[d, out[d]] for d in sorted(out)]


def apply_rate(data: dict, date: str, rate: float, keep_days: int = KEEP_DAYS) -> tuple[dict, bool]:
    """data(사본)의 rates에 (date, rate)를 넣고 최근 keep_days일만 남긴다."""
    if not valid_date(date):
        raise ValueError(f"잘못된 날짜: {date!r}")
    rate = _validated_rate(rate, "update")
    new = dict(data)
    rates_map = {d: v for d, v in clean_rates(data.get("rates"))}
    before = dict(rates_map)
    rates_map[date] = rate

    newest = max(rates_map) if rates_map else date
    cutoff = (dt.date.fromisoformat(newest) - dt.timedelta(days=keep_days)).isoformat()
    trimmed = {d: v for d, v in rates_map.items() if d >= cutoff}

    rates_sorted = [[d, trimmed[d]] for d in sorted(trimmed)]
    new["rates"] = rates_sorted
    new["updated"] = rates_sorted[-1][0]
    if "source" not in new:
        new["source"] = "fx-calendar-public"
    changed = (before != trimmed) or (new.get("updated") != data.get("updated")) or (data.get("rates") != rates_sorted)
    return new, changed


def validate_data(data: dict) -> None:
    if not isinstance(data, dict):
        raise ValueError("data.json 최상위가 객체가 아님")
    for key in ("updated", "source", "events", "rates"):
        if key not in data:
            raise ValueError(f"data.json에 {key} 없음")
    if not valid_date(data["updated"]):
        raise ValueError("updated 날짜 형식 오류")
    if not isinstance(data["events"], list) or not isinstance(data["rates"], list):
        raise ValueError("events/rates는 배열이어야 함")
    if not data["rates"]:
        raise ValueError("rates가 비어 있음")
    prev = ""
    for item in data["rates"]:
        if not (isinstance(item, list) and len(item) == 2 and valid_date(item[0]) and isinstance(item[1], (int, float))):
            raise ValueError(f"rates 항목 오류: {item!r}")
        if item[0] <= prev:
            raise ValueError("rates 날짜가 오름차순이 아님")
        if not (MIN_RATE <= float(item[1]) <= MAX_RATE):
            raise ValueError(f"rates 범위 오류: {item!r}")
        prev = item[0]
    if data["updated"] != data["rates"][-1][0]:
        raise ValueError("updated가 rates의 마지막 날짜와 다름")
    for ev in data["events"]:
        if not isinstance(ev, dict):
            raise ValueError("events 항목이 객체가 아님")
        if not all(isinstance(ev.get(k), str) and ev.get(k) for k in ("title", "start", "end", "direction")):
            raise ValueError(f"events 항목 필드 누락: {ev!r}")


# --------------------------------------------------------------------------
# 파일 입출력
# --------------------------------------------------------------------------
def _compact(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(", ", ": "))


def format_data_json(data: dict) -> str:
    """한 줄에 한 항목씩 — 커밋 diff가 읽기 쉽게 유지되도록."""
    lines = ["{"]
    lines.append(f'  "updated": {json.dumps(data["updated"])},')
    lines.append(f'  "source": {json.dumps(data["source"], ensure_ascii=False)},')
    lines.append('  "events": [')
    evs = []
    for ev in data["events"]:
        ordered = {}
        for k in ("id", "title", "start", "end", "direction"):
            if k in ev and ev[k] not in (None, ""):
                ordered[k] = ev[k]
        evs.append("    " + _compact(ordered))
    lines.append(",\n".join(evs))
    lines.append("  ],")
    lines.append('  "rates": [')
    lines.append(",\n".join("    " + _compact([d, v]) for d, v in data["rates"]))
    lines.append("  ]")
    lines.append("}")
    return "\n".join(lines) + "\n"


def load_data(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    validate_data(data)
    return data


# --------------------------------------------------------------------------
# 진입점
# --------------------------------------------------------------------------
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="USD/KRW 환율을 받아 data.json을 갱신")
    parser.add_argument("data_json", nargs="?", default="data.json", help="data.json 경로 (기본: data.json)")
    parser.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만 출력")
    parser.add_argument("--today", help="(테스트용) 오늘 날짜 YYYY-MM-DD — API가 날짜를 안 줄 때만 사용")
    args = parser.parse_args(argv)

    try:
        data = load_data(args.data_json)
    except (OSError, ValueError) as exc:
        print(f"[error] data.json 읽기 실패: {exc}", file=sys.stderr)
        return 1

    try:
        date, rate, source = fetch_rate()
    except FetchError as exc:
        print(f"[error] 환율 조회 실패: {exc}", file=sys.stderr)
        return 1
    if args.today and not valid_date(date):
        date = args.today

    old_text = format_data_json(data)
    try:
        new_data, changed = apply_rate(data, date, rate)
        validate_data(new_data)
    except ValueError as exc:
        print(f"[error] 갱신 검증 실패: {exc}", file=sys.stderr)
        return 1
    new_text = format_data_json(new_data)

    print(f"[info] source={source} date={date} rate={rate:.1f}")
    print(f"[info] updated={new_data['updated']} rates={len(new_data['rates'])}건")
    if not changed and old_text == new_text:
        print("[info] 변경 없음 — data.json을 다시 쓰지 않습니다.")
        return 0
    if args.dry_run:
        print("[info] --dry-run: 파일을 쓰지 않았습니다.")
        return 0
    with open(args.data_json, "w", encoding="utf-8") as fh:
        fh.write(new_text)
    print(f"[info] {args.data_json} 갱신 완료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
