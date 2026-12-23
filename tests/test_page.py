#!/usr/bin/env python3
"""Playwright 헤드리스 점검: data.json 로드·폴백·렌더 확인.

    python3 tests/test_page.py
"""
import functools
import http.server
import json
import pathlib
import socketserver
import threading

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve():
    handler = functools.partial(QuietHandler, directory=str(ROOT))
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, httpd.server_address[1]


def main():
    httpd, port = serve()
    url = f"http://127.0.0.1:{port}/index.html"
    out_dir = pathlib.Path("/tmp/fx_shots")
    out_dir.mkdir(exist_ok=True)
    results = []

    def check(name, cond, detail=""):
        results.append((name, bool(cond), detail))
        print(("PASS " if cond else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        # 1) 정상 로드 (data.json 200)
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2)
        page = ctx.new_page()
        errors = []
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(url, wait_until="networkidle")
        page.wait_for_timeout(300)

        badge = page.locator("#updated-badge").inner_text()
        basis = page.locator("#chart-basis").inner_text()
        note = page.locator("#chart-note").inner_text()
        rng = page.locator("#range-note").inner_text()
        now = page.locator("#stat-now").inner_text()
        check("badge contains data.json updated", "2026-12-23" in badge and "평일 자동 갱신" in badge, badge)
        check("chart-basis from data", basis == "기준일 2026-12-23", basis)
        check("chart-note has basis date", "기준일 2026-12-23" in note, note[:60])
        check("range-note from events", rng == "현재 일정: ~2027년 9월", rng)
        check("latest rate from data.json (12-22 overwritten 1338.9)", now == "1,337.6원", now)
        check("no prompt: link", page.locator("a[href^='prompt:']").count() == 0)
        check("no console errors (normal)", not errors, errors)
        # 달력에 12/1 일정 표시되는지
        dec1 = page.locator(".day[data-date='2026-12-01'] .mk").count()
        check("calendar marks on 2026-12-01", dec1 >= 2, dec1)

        # 12-22 셀 선택 시 덮어쓴 환율(1338.9) 표시 확인
        page.locator(".day[data-date='2026-12-22']").click()
        page.wait_for_timeout(100)
        strip = page.locator("#day-rate").inner_text()
        check("overwritten rate shown for 2026-12-22", "1,338.9원" in strip, strip)
        page.screenshot(path=str(out_dir / "mobile_390.png"), full_page=True)

        # 2) data.json 이 더 최신 데이터를 주면 갱신되는지 (route intercept)
        data = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))
        data["rates"].append(["2026-12-24", 1402.3])
        data["updated"] = "2026-12-24"
        data["events"].append({"title": "테스트 일정", "start": "2027-01-05", "end": "2027-01-05", "direction": "up"})
        page2 = ctx.new_page()
        err2 = []
        page2.on("console", lambda m: err2.append(m.text) if m.type == "error" else None)
        page2.on("pageerror", lambda e: err2.append(str(e)))
        page2.route("**/data.json", lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(data, ensure_ascii=False)))
        page2.goto(url, wait_until="networkidle")
        page2.wait_for_timeout(300)
        badge2 = page2.locator("#updated-badge").inner_text()
        basis2 = page2.locator("#chart-basis").inner_text()
        now2 = page2.locator("#stat-now").inner_text()
        check("route data: badge updated to 2026-12-24", "2026-12-24" in badge2, badge2)
        check("route data: chart-basis 2026-12-24", basis2 == "기준일 2026-12-24", basis2)
        check("route data: stat-now 1,402.3원", now2 == "1,402.3원", now2)
        page2.goto(url, wait_until="networkidle")
        page2.wait_for_timeout(100)
        # 2027-01 월로 이동해 새 일정 확인
        for _ in range(1):
            page2.locator("#next").click()
        page2.wait_for_timeout(100)
        jan5 = page2.locator(".day[data-date='2027-01-05']").get_attribute("aria-label") or ""
        check("route data: new event visible in Jan 2027", "테스트 일정" in jan5, jan5)
        check("no console errors (route)", not err2, err2)

        # 3) data.json 실패 시 폴백 (내장 BASE 데이터)
        page3 = ctx.new_page()
        err3 = []
        page3.on("console", lambda m: err3.append(m.text) if m.type == "error" else None)
        page3.on("pageerror", lambda e: err3.append(str(e)))
        page3.route("**/data.json", lambda route: route.abort())
        page3.goto(url, wait_until="networkidle")
        page3.wait_for_timeout(300)
        badge3 = page3.locator("#updated-badge").inner_text()
        basis3 = page3.locator("#chart-basis").inner_text()
        now3 = page3.locator("#stat-now").inner_text()
        rng3 = page3.locator("#range-note").inner_text()
        check("fallback: badge still 2026-12-23", "2026-12-23" in badge3, badge3)
        check("fallback: chart-basis 2026-12-23", basis3 == "기준일 2026-12-23", basis3)
        check("fallback: built-in latest 1,337.6원", now3 == "1,337.6원", now3)
        check("fallback: events range", rng3 == "현재 일정: ~2027년 9월", rng3)
        # pageerror 없어야 함 (콘솔 error는 fetch 실패로 나타날 수 있음)
        pe3 = [e for e in err3 if "ERR_FAILED" not in e and "Failed to load resource" not in e]
        check("fallback: no page errors", not pe3, pe3)

        # 4) iframe 임베드 폭(예: 760px) 데스크톱 스크린샷
        ctx4 = browser.new_context(viewport={"width": 760, "height": 1200})
        page4 = ctx4.new_page()
        page4.goto(url, wait_until="networkidle")
        page4.wait_for_timeout(300)
        overflow = page4.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        check("760px: no horizontal overflow", overflow <= 0, overflow)
        page4.screenshot(path=str(out_dir / "embed_760.png"), full_page=True)
        ctx4.close()

        browser.close()
    httpd.shutdown()

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
