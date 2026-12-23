#!/usr/bin/env python3
"""DOM 최소 스텁 + quickjs 로 index.html 스크립트를 실행해 data.json 로드·폴백 흐름을 검증한다.

(로컬에 Chromium 이 없을 때의 대체 검증. 실제 브라우저 검증은 배포 후 라이브 URL로 수행.)
"""
import json
import pathlib
import re
import sys

import quickjs

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text(encoding="utf-8")
script = re.search(r"<script>(.*)</script>", html, re.S).group(1)
data_json = json.loads((ROOT / "data.json").read_text(encoding="utf-8"))

STUB = r"""
var __els = {};
function FakeEl(id){
  this.id=id; this.textContent=""; this.innerHTML=""; this.hidden=false; this.disabled=false;
  this.attrs={}; this.listeners={}; this.dataset={}; this.style={};
  var self=this;
  this.classList={
    add:function(){ (self._cls=self._cls||[]); for(var i=0;i<arguments.length;i++) if(self._cls.indexOf(arguments[i])<0) self._cls.push(arguments[i]); },
    remove:function(){ (self._cls=self._cls||[]); for(var i=0;i<arguments.length;i++){var k=self._cls.indexOf(arguments[i]); if(k>=0) self._cls.splice(k,1);} },
    contains:function(c){return (self._cls||[]).indexOf(c)>=0;}
  };
}
FakeEl.prototype.setAttribute=function(k,v){this.attrs[k]=String(v);};
FakeEl.prototype.getAttribute=function(k){return (k in this.attrs)?this.attrs[k]:null;};
FakeEl.prototype.removeAttribute=function(k){delete this.attrs[k];};
FakeEl.prototype.addEventListener=function(t,fn){(this.listeners[t]=this.listeners[t]||[]).push(fn);};
FakeEl.prototype.getBoundingClientRect=function(){return {left:0,top:0,width:340,height:166,right:340,bottom:166};};
FakeEl.prototype.setPointerCapture=function(){};
FakeEl.prototype.releasePointerCapture=function(){};
FakeEl.prototype.click=function(){var l=this.listeners["click"]||[]; for(var i=0;i<l.length;i++) l[i]({preventDefault:function(){}});};

var document={
  getElementById:function(id){ if(!__els[id]) __els[id]=new FakeEl(id); return __els[id]; },
  querySelectorAll:function(sel){ return { forEach:function(){} }; },
  querySelector:function(sel){ return null; }
};
var __winListeners={};
var window={ parent:null, addEventListener:function(t,fn){ (__winListeners[t]=__winListeners[t]||[]).push(fn); } };
window.parent=window;
var __posts=[];
var localStorage={ getItem:function(){return null;}, setItem:function(){}, removeItem:function(){} };
var setTimeout=function(){return 0;};
var console={log:function(){},error:function(){},warn:function(){}};
var __fetchMode="ok";
var __fetchCalls=[];
function fetch(url,opts){
  __fetchCalls.push([url, opts && opts.cache]);
  if(__fetchMode==="fail") return Promise.reject(new Error("network down"));
  if(__fetchMode==="http500") return Promise.resolve({ok:false,status:500});
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve(__TEST_DATA);}});
}
var __TEST_DATA=null;
var __dump=function(){
  var ids=["updated-badge","chart-basis","chart-note","range-note","stat-now","stat-max","stat-min","stat-avg","rate-readout","day-detail","updated-note","cal-title"];
  var o={};
  ids.forEach(function(id){o[id]=__els[id]?(__els[id].textContent||__els[id].innerHTML||""):null;});
  o.events=EVENTS.length; o.rates=RATES.length; o.updated=dataUpdated;
  o.first=EVENTS[0]&&EVENTS[0].title; o.lastRate=RATES[RATES.length-1];
  o.selected=selected; o.view=view?fmtD(view):null;
  o.calHasDays=__els["cal"]? (__els["cal"].innerHTML.indexOf("data-date='2026-12-23'")>=0):false;
  o.svgLen=__els["rate-chart"]?(__els["rate-chart"].innerHTML||"").length:0;
  o.chartBasisAttr=__els["rate-chart"]?__els["rate-chart"].getAttribute("data-latest-rate"):null;
  return o;
};
"""


def run_case(mode, payload):
    ctx = quickjs.Context()
    ctx.eval(STUB)
    ctx.eval(f"__fetchMode={json.dumps(mode)};")
    if payload is not None:
        ctx.eval("__TEST_DATA=" + json.dumps(payload, ensure_ascii=False) + ";")
    ctx.eval(script)
    # drain promise jobs
    for _ in range(20):
        ctx.eval("void 0")
        try:
            if not ctx.execute_pending_job():
                break
        except AttributeError:
            break
    return json.loads(ctx.eval("JSON.stringify(__dump())"))


def main():
    fails = 0
    def check(name, cond, detail=""):
        nonlocal fails
        print(("PASS " if cond else "FAIL ") + name + ((" :: " + str(detail)) if detail else ""))
        if not cond:
            fails += 1

    # 1) 정상: data.json 로드 성공
    d = dict(data_json)
    # 오늘(실행일) 값 2026-12-23을 다른 값으로 덮어써 data.json 반영을 확인한다.
    # 2026-12-24(미래 날짜)는 그래프 '예정 구간'이라 최신 통계에는 안 들어가야 정상.
    d["rates"] = d["rates"][:-1] + [["2026-12-23", 1399.9], ["2026-12-24", 1402.3]]
    d["updated"] = "2026-12-24"
    d["events"] = d["events"] + [{"title": "테스트 일정", "start": "2027-01-05", "end": "2027-01-05", "direction": "up"}]
    o = run_case("ok", d)
    check("ok: badge shows updated date", o["updated-badge"] == "데이터 기준일 2026-12-24 · 평일 자동 갱신(환율)", o["updated-badge"])
    check("ok: chart-basis from data.json (today 12-23)", o["chart-basis"] == "기준일 2026-12-23", o["chart-basis"])
    check("ok: chart-note uses latest data", "기준일 2026-12-23" in o["chart-note"], o["chart-note"])
    check("ok: stat-now from data.json", o["stat-now"] == "1,399.9원", o["stat-now"])
    check("ok: range-note", o["range-note"] == "현재 일정: ~2027년 9월", o["range-note"])
    check("ok: events merged (9)", o["events"] == 9, o["events"])
    check("ok: rates count", o["rates"] == 133, o["rates"])
    check("ok: svg rendered", o["svgLen"] > 500, o["svgLen"])
    check("ok: day detail selected today", o["selected"] == "2026-12-23", o["selected"])
    check("ok: view month", o["view"] == "2026-12-01", o["view"])
    check("ok: calendar has day cells", o["calHasDays"], o["calHasDays"])

    # 2) 실패(네트워크): 내장 BASE 데이터로 폴백
    o2 = run_case("fail", None)
    check("fail: badge falls back to base date", o2["updated-badge"] == "데이터 기준일 2026-12-23 · 평일 자동 갱신(환율)", o2["updated-badge"])
    check("fail: chart-basis base 2026-12-23", o2["chart-basis"] == "기준일 2026-12-23", o2["chart-basis"])
    check("fail: stat-now base 1,337.6원", o2["stat-now"] == "1,337.6원", o2["stat-now"])
    check("fail: events base 8", o2["events"] == 8, o2["events"])
    check("fail: rates base", o2["rates"] == len(data_json["rates"]), o2["rates"])
    check("fail: svg rendered", o2["svgLen"] > 500, o2["svgLen"])

    # 3) HTTP 500: 동일하게 폴백
    o3 = run_case("http500", None)
    check("http500: falls back", o3["stat-now"] == "1,337.6원" and o3["events"] == 8, o3["stat-now"])

    # 4) 잘못된 JSON(빈 rates): 폴백 유지
    o4 = run_case("ok", {"updated": "2026-12-25", "events": [], "rates": []})
    check("empty rates: falls back to base", o4["events"] == 8 and o4["updated-badge"].startswith("데이터 기준일 2026-12-23"), o4["updated-badge"])

    # 5) data.json이 base와 완전히 같은 값이어도 문제 없음
    o5 = run_case("ok", data_json)
    check("same data: badge 2026-12-23", o5["updated-badge"].startswith("데이터 기준일 2026-12-23"), o5["updated-badge"])
    check("same data: 8 events", o5["events"] == 8, o5["events"])

    # 6) iframe 임베드(window.parent !== window): 높이 postMessage 발신 확인
    ctx = quickjs.Context()
    ctx.eval(STUB)
    ctx.eval('window.parent={postMessage:function(m,o){__posts.push(m);}};')
    ctx.eval('document.querySelector=function(sel){var e=new FakeEl("wrap"); return e;};')
    ctx.eval(script)
    for _ in range(20):
        ctx.eval("void 0")
        try:
            if not ctx.execute_pending_job():
                break
        except AttributeError:
            break
    ctx.eval('(__winListeners["load"]||[]).forEach(function(f){f();});')
    posts = json.loads(ctx.eval("JSON.stringify(__posts)"))
    check("embed: posts fxcal:height once", len(posts) == 1 and posts[0].get("type") == "fxcal:height" and posts[0].get("height") == 166, posts)

    # 7) 비임베드(window.parent === window): postMessage 없음
    ctx2 = quickjs.Context()
    ctx2.eval(STUB)
    ctx2.eval(script)
    posts2 = json.loads(ctx2.eval("JSON.stringify(__posts)"))
    check("standalone: no postMessage", posts2 == [], posts2)

    print("\n" + ("ALL PASSED" if fails == 0 else f"{fails} FAILED"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
