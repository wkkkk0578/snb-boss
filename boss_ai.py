# -*- coding: utf-8 -*-
"""S&B 사장님 — 사장님 판정 (방장 PC).

Claude(Sonnet) 가 제안을 숨은 조건표와 대조해 조건별 met / violated / unrelated 를 JSON 으로 준다.
채택 여부는 코드가 정한다: 필수(must) 전부 met + 금지(ban) violated 없음.
→ 같은 제안엔 같은 결과가 나오게 (추리가 성립하도록) Claude 에게 '기분' 판정을 맡기지 않는다.
Claude 를 못 쓰면 조건표의 키워드로 판정한다 (결과에 src="keyword", 실패 이유는 err).
"""
import json
import re
import time
import urllib.error
import urllib.request

MODEL_BIG = "claude-sonnet-5-5"
API = "https://api.anthropic.com/v1/messages"


def clean_key(k):
    """붙여넣다 섞인 공백·줄바꿈·따옴표·'x-api-key:' 같은 머리말 제거 (마피아와 같음)."""
    k = (k or "").strip().strip('"').strip("'").strip()
    for pre in ("x-api-key:", "ANTHROPIC_API_KEY=", "Bearer "):
        if k.lower().startswith(pre.lower()):
            k = k[len(pre):].strip()
    return "".join(k.split())


def http_reason(e, model, key):
    detail = ""
    try:
        detail = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")[:90]
    except Exception:
        pass
    base = {401: f"API 키가 올바르지 않아요 (입력된 키: {key[:12]}…, {len(key)}자)",
            403: "API 키 권한이 없어요", 404: f"모델({model})을 찾을 수 없어요",
            429: "요청이 너무 많아요(한도)", 400: "요청 오류", 529: "Claude 서버가 바빠요"}.get(e.code, f"HTTP {e.code}")
    return base + (f" — {detail}" if detail else "")


def test_key(api_key, model=MODEL_BIG):
    """키가 되는지 바로 확인 → (성공?, 설명)."""
    api_key = clean_key(api_key)
    body = json.dumps({"model": model, "max_tokens": 5, "messages": [{"role": "user", "content": "안녕"}]}).encode()
    rq = urllib.request.Request(API, data=body, headers={
        "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(rq, timeout=12):
            return True, f"연결 성공! 사장님이 Claude({model})로 판정해요."
    except urllib.error.HTTPError as e:
        return False, http_reason(e, model, api_key)
    except Exception as e:
        return False, f"연결 실패: {type(e).__name__} (회사 네트워크에서 api.anthropic.com 이 막혔을 수 있어요)"


# ---------------------------------------------------------------- 키워드 판정 (Claude 없이)
def _norm(t):
    return re.sub(r"\s+", " ", (t or "").lower()).strip()


def stuffed(agenda, text):
    """단어 나열인가: 너무 짧거나, 말의 대부분이 조건표 단어이거나, 조건표 단어가 너무 많이 몰려 있음."""
    t = _norm(text)
    kws = [k.lower() for c in agenda["conds"] for k in c.get("kw", [])]
    words = [w for w in re.split(r"[\s,./!?~]+", t) if w]
    hit = sum(any(k in w for k in kws) for w in words)
    return len(t.replace(" ", "")) < 6 or (len(words) >= 2 and hit / len(words) >= 0.7) or hit >= 5


def keyword_judge(agenda, text, given=()):
    t = _norm(text)
    if stuffed(agenda, text):                                  # 단어만 나열 → 판정 없이 엉뚱한 제안 취급
        res = {c["id"]: "unrelated" for c in agenda["conds"]}
        return dict(results=res, public="", hint="", hint_cond="", yes_line="", weird=True,
                    nag="단어만 늘어놓지 말고, 어디서 뭘 할지 제대로 말해 봐.")
    res = {}
    for c in agenda["conds"]:
        hit = any(k.lower() in t for k in c.get("kw", []))
        if c["type"] == "ban":
            res[c["id"]] = "violated" if hit else "unrelated"
        else:
            res[c["id"]] = "met" if hit else "unrelated"
    weird = all(v == "unrelated" for v in res.values())       # 조건표 어디에도 안 걸림 = 엉뚱한 제안
    return dict(results=res, public="", hint="", hint_cond="", yes_line="", weird=weird, nag="")


# ---------------------------------------------------------------- Claude 판정
def _prompt(agenda, text, past, persona):
    conds = "\n".join(f"- id={c['id']} · 종류={dict(must='필수', ban='절대 금지', bonus='가산점')[c['type']]} · {c['desc']}"
                      for c in agenda["conds"])
    hist = "\n".join(f"- (이미 준 힌트 · 조건 {h['cond']}) {h['text']}" for h in past) or "- 없음"
    system = (
        "당신은 작은 회사의 사장님입니다. 직원들이 아젠다마다 제안을 들고 오면 숨은 취향(조건표)에 맞는지 판정합니다.\n"
        f"성향: {persona}\n"
        "직원들은 조건표를 모르고, 거절당할 때 받는 '속마음 힌트'로 취향을 추리하는 게임입니다.\n\n"
        f"[아젠다] {agenda['title']}\n[숨은 조건표]\n{conds}\n\n"
        "[판정 규칙]\n"
        "- 조건마다 met / violated / unrelated 중 하나.\n"
        "- 필수 조건: 제안이 그 조건을 분명히 만족한다고 읽힐 때만 met. 만족 못 하면 violated, 언급이 없어 알 수 없으면 unrelated.\n"
        "- 절대 금지: 제안에 그게 들어 있으면 violated, 아니면 unrelated.\n"
        "- 가산점: 들어 있으면 met, 아니면 unrelated.\n"
        "- 너그럽게 보지 말 것. 애매하면 unrelated.\n"
        "- 구체적인 제안만 인정: 실제 장소·물건·방법이 하나로 특정된 제안이어야 함 (예: '회사 앞 ○○ 삼겹살집, 1인 2만 원').\n"
        "  '근처 가성비 고기'처럼 조건에 맞을 만한 단어만 나열한 것, 여러 후보를 한꺼번에 던진 것은 모든 조건을 unrelated 로 두고 weird=true.\n\n"
        "[힌트 규칙]\n"
        "- hint_cond: 이 제안과 가장 관련 있는 조건 하나. 만족 못 한 필수 조건이나 걸린 금지 조건을 우선.\n"
        "- hint: 그 조건에 대한 사장님 속마음, 반말 혼잣말 한두 문장. 조건을 그대로 말하지 말고 돌려서. "
        "제안 내용을 살짝 언급하며 시작하면 좋음. 한 번에 정답 전체를 말하지 말 것.\n"
        "- 이 직원에게 이미 준 힌트와 같은 조건이면 다른 각도로 말할 것.\n"
        "- public: 다른 직원들도 듣는 짧은 한마디 (25자 이내, 힌트 내용은 빼고). 예: 음… 다음. / 흠, 글쎄.\n"
        "- yes_line: 모든 필수 조건을 만족할 때 할 채택 대사 (40자 이내). 아니면 빈 문자열.\n"
        "- weird: 아젠다와 상관없거나, 장난·말이 안 되는 제안이면 true. 진지하게 고민한 제안이면 false.\n"
        "- nag: weird 가 true 일 때 모두가 듣는 사장님 잔소리 한두 문장 (80자 이내, 꼰대스럽지만 욕·비하 없이). 아니면 빈 문자열.\n\n"
        f"[이 직원에게 이미 준 힌트]\n{hist}\n\n"
        "판정 결과는 반드시 verdict 도구로만 제출할 것."
    )
    return system, f"직원의 제안: {text}"


def _parse(d, agenda):
    if isinstance(d, str):
        m = re.search(r"\{.*\}", d, re.S)
        if not m:
            raise ValueError(f"JSON 없음 — 받은 글: {d[:40]!r}")
        d = json.loads(m.group(0))
    ids = {c["id"] for c in agenda["conds"]}
    res = {k: v for k, v in (d.get("results") or {}).items() if k in ids and v in ("met", "violated", "unrelated")}
    if len(res) != len(ids):
        raise ValueError("조건 결과가 빠짐")
    return dict(results=res, public=str(d.get("public", ""))[:120], hint=str(d.get("hint", ""))[:500],
                hint_cond=d.get("hint_cond") if d.get("hint_cond") in ids else "", yes_line=str(d.get("yes_line", ""))[:150],
                weird=bool(d.get("weird")), nag=str(d.get("nag", ""))[:300])


def _tool(agenda):
    ids = [c["id"] for c in agenda["conds"]]
    st = {"type": "string", "enum": ["met", "violated", "unrelated"]}
    return {"name": "verdict", "description": "사장님의 판정 결과를 제출한다.",
            "input_schema": {"type": "object", "properties": {
                "results": {"type": "object", "properties": {i: st for i in ids}, "required": ids},
                "hint_cond": {"type": "string", "enum": ids},
                "hint": {"type": "string"}, "public": {"type": "string"}, "yes_line": {"type": "string"},
                "weird": {"type": "boolean"}, "nag": {"type": "string"}},
                "required": ["results", "hint_cond", "hint", "public", "yes_line", "weird", "nag"]}}


def claude_judge(api_key, model, agenda, text, past=(), persona="평범한 사장님", retry=False):
    """→ (raw 문자열, usage, 판정 dict 또는 None).
    verdict 도구를 주고 쓰라고 지시 (도구 강제 tool_choice 는 모델에 따라 거절돼서 쓰지 않음).
    도구 대신 글로 답하면 글 속 JSON 을 읽는다."""
    system, user = _prompt(agenda, text, past, persona)
    if retry:
        user += "\n\n(다른 말 없이 verdict 도구만 호출해서 판정을 제출할 것)"
    body = json.dumps({"model": model, "max_tokens": 900, "system": system,
                       "tools": [_tool(agenda)],
                       "messages": [{"role": "user", "content": user}]}).encode("utf-8")
    rq = urllib.request.Request(API, data=body, headers={
        "x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(rq, timeout=25) as f:
        out = json.loads(f.read().decode("utf-8"))
    usage = dict(out.get("usage", {}), stop=out.get("stop_reason"))
    for b in out.get("content", []):
        if b.get("type") == "tool_use" and isinstance(b.get("input"), dict):
            return json.dumps(b["input"], ensure_ascii=False), usage, b["input"]
    raw = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
    return raw, usage, None


def judge(agenda, text, api_key="", model=MODEL_BIG, past=(), persona="평범한 사장님"):
    """→ dict(accept, results, public, hint, hint_cond, yes_line, src, model, ms, raw, err, usage)."""
    t0 = time.time()
    out, err, raw, usage = None, "", "", {}
    key = clean_key(api_key)
    if stuffed(agenda, text):                                   # 단어 나열은 Claude 부르지 않고 바로 잔소리
        out = keyword_judge(agenda, text)
        out["src"] = "stuffed"
    elif key:
        try:
            raw, usage, d = claude_judge(key, model, agenda, text, past, persona)
            try:
                out = _parse(d if d is not None else raw, agenda)
            except ValueError:                              # 형식이 안 맞으면 한 번만 다시 물어봄
                raw, usage2, d = claude_judge(key, model, agenda, text, past, persona, retry=True)
                usage = {k: usage.get(k, 0) + v if isinstance(v, int) else v for k, v in usage2.items()}
                out = _parse(d if d is not None else raw, agenda)
            out["src"] = "claude"
        except urllib.error.HTTPError as e:
            err = http_reason(e, model, key)
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:80]}" + (f" (stop={usage.get('stop')})" if usage.get("stop") else "")
    if out is None:
        out = keyword_judge(agenda, text)
        out["src"] = "keyword"
    r = out["results"]
    out["accept"] = all(r.get(c["id"]) == "met" for c in agenda["conds"] if c["type"] == "must") and \
        not any(r.get(c["id"]) == "violated" for c in agenda["conds"] if c["type"] == "ban")
    out.update(model=model if out["src"] == "claude" else "", ms=int((time.time() - t0) * 1000), raw=raw, err=err,
               usage=usage)
    return out


def fallback_hint(agenda, results, given_conds):
    """Claude 가 힌트를 못 줬을 때: 조건표의 준비된 힌트 중 하나."""
    conds = agenda["conds"]
    order = [c for c in conds if c["type"] == "ban" and results.get(c["id"]) == "violated"] + \
            [c for c in conds if c["type"] == "must" and results.get(c["id"]) != "met"] + \
            [c for c in conds if c["type"] == "bonus"]
    fresh = [c for c in order if c["id"] not in given_conds]
    c = (fresh or order or conds)[0]
    return c["id"], c["hint"]
