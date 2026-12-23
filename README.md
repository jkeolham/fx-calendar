# 달러환전 달력 (USD/KRW FX Calendar)

날짜가 정해진 대형 수급 일정(배당·법인세·성과급·자사주 매입 등)을 달력으로 미리 보고,
최근 6개월~앞으로 6개월의 일간 USD/KRW 환율 추이를 함께 보는 **공개 정적 웹앱**입니다.

- 라이브: https://jkeolham.github.io/fx-calendar/
- 저장소: https://github.com/jkeolham/fx-calendar
- 데이터: https://jkeolham.github.io/fx-calendar/data.json

> ※ 투자 권유가 아닙니다. 공개된 일정을 참고용으로 정리한 것이며, 일정은 기업의 결정이나 공시에 따라 변경될 수 있습니다.

## 파일 구성

```
index.html                     화면 한 장 (별도 빌드 없음, 외부 라이브러리 없음)
data.json                      일정(events) + 일간 환율(rates) + 기준일(updated)
scripts/update_rates.py        USD/KRW 환율 자동 갱신 스크립트 (표준 라이브러리만 사용)
scripts/test_update_rates.py   위 스크립트 단위 테스트 (네트워크 없이 실행)
tests/run_with_quickjs.py      DOM 스텁 + quickjs 로 화면 스크립트의 data.json 로드·폴백 흐름 점검 (선택)
tests/test_page.py             Playwright 헤드리스 화면 점검 (선택, Chromium 필요)
.github/workflows/update-rates.yml   평일 자동 갱신 워크플로
```

## 데이터 형식 (`data.json`)

```json
{
  "updated": "2026-12-23",
  "source": "fx-calendar-public",
  "events": [
    {"title": "법인세 납부 기한", "start": "2027-03-31", "end": "2027-03-31", "direction": "down"}
  ],
  "rates": [
    ["2026-06-22", 1539.1],
    ["2026-12-23", 1337.6]
  ]
}
```

- `updated`: 데이터 기준일(환율의 마지막 날짜).
- `events[]`: `title`(제목), `start`/`end`(YYYY-MM-DD, 하루면 같은 날짜), `direction`(아래 중 하나)
  - `down` ▼ 환율 하락 재료 (원화 수요 증가)
  - `up` ▲ 환율 상승 재료 (달러 수요 증가)
  - `conditional` ◆ 조건부 재료 (방향 유동적)
  - `unknown` ● 방향 미정
  - `neutral` ● 방향 미정
- `rates[]`: `[YYYY-MM-DD, 원/달러]` 오름차순. 같은 날짜가 있으면 나중 값으로 덮어씁니다.

## 환율 자동 갱신

`.github/workflows/update-rates.yml`이 **평일(월~금) KST 16:30**(UTC 07:30, `cron: '30 7 * * 1-5'`)에
하루 1회 돌며, GitHub 화면의 **Actions → Update USD/KRW rates → Run workflow**(`workflow_dispatch`)로 수동 실행도 됩니다.

1. `scripts/update_rates.py`가 무료 공개 API에서 최신 USD/KRW를 가져옵니다. (키 불필요)
   - 1순위: `https://api.frankfurter.dev/v1/latest?from=USD&to=KRW` — ECB 기준환율, 응답의 `date`를 날짜 키로 사용
     (`api.frankfurter.app` 주소는 이 주소로 301 리다이렉트됩니다)
   - 폴백: `https://open.er-api.com/v6/latest/USD` — `rates.KRW`, `time_last_update_unix`를 KST 날짜로 변환해 날짜 키로 사용
   - 둘 다 실패하면 워크플로가 실패로 끝나고 `data.json`은 그대로입니다.
2. `data.json`의 `rates`에 (날짜, 환율 소수 1자리)를 넣습니다. 같은 날짜는 덮어쓰기, 최근 365일만 유지,
   `updated`는 가장 최신 날짜로 맞춥니다.
3. 변경이 있을 때만 `github-actions[bot]`이 커밋·푸시합니다.

로컬에서 직접 돌려 보기:

```bash
python3 scripts/update_rates.py data.json --dry-run   # 미리보기 (파일 안 씀)
python3 scripts/update_rates.py data.json             # 실제 갱신
python3 scripts/test_update_rates.py                  # 단위 테스트 22개
python3 tests/run_with_quickjs.py                     # 화면 스크립트 로드·폴백 점검 (quickjs 필요)
```

## 화면 동작

- 페이지는 `data.json`을 `fetch("./data.json", {cache: "no-store"})`로 불러와 일정·환율·기준일
  (`기준일 YYYY-MM-DD`, 그래프 설명, `현재 일정: ~YYYY년 M월`, 데이터 기준일 배지)을 최신 값으로 다시 그립니다.
- 불러오기에 실패하면(오프라인·차단 등) `index.html`에 내장된 기본 데이터로 그대로 동작합니다.

## 일정(events) 수동 갱신 방법

환율과 달리 일정은 자동 수집하지 않습니다. 거시·기업 일정이 발표되면 `data.json`의 `events` 배열을 직접 고쳐 커밋하면 됩니다.

1. GitHub 웹에서 `data.json`을 열고 연필(Edit) 버튼을 누릅니다.
2. `events` 배열에 항목을 추가·수정·삭제합니다. (위 "데이터 형식"의 필드 규칙)
   - 예: `{"title": "외국인 배당금 지급", "start": "2027-04-01", "end": "2027-04-30", "direction": "up"}`
   - `title`·`start`·`end`가 비었거나 날짜 형식이 틀리면 화면에서 그 항목이 조용히 무시됩니다.
3. `updated`는 손대지 않아도 됩니다. (환율 기준일이 들어갑니다. 일정만 바꿀 때는 `source`도 그대로 둡니다.)
4. Commit changes → 1~2분 뒤 Pages에 반영됩니다.

## 참고 · 제약

- **환율 기준 차이**: 자동 갱신 값은 ECB 기준환율(frankfurter) 또는 시장 환율(open.er-api)이라
  서울외국환중개 매매기준율·은행 고시 환율과 시점·수치가 조금 다를 수 있습니다. 참고용 추이로만 보세요.
- **날짜 기준**: frankfurter의 날짜는 ECB 고시일이라 KST 기준 전 영업일 값이 들어올 수 있습니다.
- **갱신 시각**: 평일 KST 16:30 1회. 공휴일에도 돌지만 API가 새 값을 주지 않으면 같은 날짜를 덮어쓸 뿐입니다.
- **임베드**: `<iframe>`으로 다른 페이지(예: 티스토리 블로그)에 그대로 넣을 수 있습니다. 프레임 차단 헤더·메타가 없습니다.
- **개인정보 없음**: 로그인·추적·개인정보 수집이 없는 정적 페이지입니다.
