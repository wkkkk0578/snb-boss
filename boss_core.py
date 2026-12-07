# -*- coding: utf-8 -*-
"""S&B 사장님 설득하기 — 룰 · 진행 (방장 PC 에서만 돈다).

흐름: 시작(intro) → 아젠다 발표(announce) → 제안 받기(open, 4분)
      → 채택(exit: 사장님과 제안자가 문으로) 또는 시간 초과(timeout: 사장님 혼자 문으로, 정답 공개)
      → 다음 아젠다 … 3개 끝나면 end
- 제안 기회: 아젠다마다 1인 5번. 반려되면 1번 차감 + 자리에서 10초 고민(이동·제안 불가)
- 사장님은 한 번에 한 명만 → 나머지는 줄(queue)
- 같은 아젠다에서 이미 나온 제안은 기회 차감 없이 "그거 아까 들었는데?"
- 반려되면 나만 보는 힌트 (방장이 그 사람에게만 보내는 view 에만 들어감)
"""
import json
import os
import random
import re
import threading
import time

import boss_ai

TIMES = dict(intro=4, announce=5, open=300, exit=7, timeout=8, end=0)
MAX_TRY = 5               # 아젠다마다 1인 제안 기회
THINK_LOCK = 10           # 반려 후 자리에서 고민하는 시간 (초)
MIN_THINK = 1.6           # 사장님이 생각하는 최소 시간 (바로 답하면 어색함)
N_AGENDA = 3
MAX_PLAYERS = 6           # 쿠리만주(사장님) 를 뺀 캐릭터 6종
MUTE_SEC = 60             # 사장실 안에서 욕하면 시말서 → 채팅 금지
KNOCK_GAP = 2.0           # 노크 연타 방지
TIP_SHARE = 0.5           # 📨 진짜 제보 받고 바로 다음 제안에 채택 → 받은 사람·준 사람 각각 +0.5 (반반)
TIP_LIE_WIN = 0.3         # 가짜 제보 받고 다음 제안이 반려 → 준 사람 +0.3
TIP_SEE_THROUGH = 2.0     # 가짜 제보를 의심하고 다른 제안으로 채택 → 받은 사람 +2 (더블)
TIP_CAUGHT = -1.0         # 그때 가짜를 준 사람 -1 (+ 추리력 감점)
TIP_TIMEOUT = 20          # 수락·거절을 안 하면 자동 거절 (초)
TIP_GAP = 15              # 같은 사람에게 다시 제보하려면 (초)
IDLE_IN = 40              # 사장실에 들어가서 이만큼 제안 안 하면 내보냄 (다른 사람이 못 들어가니까)
STRESS_NAG = 25           # 잔소리 들으면 스트레스 +
STRESS_REJECT = 8         # 그냥 반려
STRESS_SHEET = 20         # 시말서
STRESS_DECAY = 0.25       # 초당 회복
FAINT_SEC = 15            # 쓰러져 있는 시간
FAINT_RISK = (70, 0.3)    # 스트레스 70 이상이면 스트레스 받을 때마다 30% 확률로 쓰러짐 (100이면 무조건)
NAGS = ["회의 시간에 장난하나? 안건 좀 다시 읽어 와.", "그게 지금 이 안건이랑 무슨 상관이야?", "생각은 하고 온 거지? 한숨만 나오네.",
        "요즘 친구들은 참… 기본부터 다시 하자.", "내가 그 얘기 들으려고 문 열어 준 줄 알아?"]
SWEAR_RE = re.compile(r"(시발|씨발|씨빨|ㅅㅂ|ㅆㅂ|병신|ㅂㅅ|븅신|좆|ㅈ같|존나|ㅈㄴ|개새끼|개색|개쉐|이새끼|저새끼|그새끼|새끼야|꺼져|닥쳐|닥치|"
                      r"지랄|ㅈㄹ|등신|또라이|미친놈|미친년|ㄲㅈ|ㄷㅊ|엿먹)")
PERSONAS = ["돈 아끼는 걸 좋아하는 짠돌이", "트렌드에 민감한 편", "건강을 엄청 챙기는 편", "분위기·감성을 중시하는 편"]

HERE = os.path.dirname(os.path.abspath(__file__))

# 🧠 추리력 장갑 (마피아와 같은 색 · 이름) — 최근 10판 추리력 평균으로
BRAIN_TIERS = [  # (키, 이름, 평균 이상, 판수 이상)
    ("red", "빨간 장갑", 0, 3), ("yellow", "노란 장갑", 40, 3), ("green", "초록 장갑", 52, 3),
    ("blue", "파란 장갑", 64, 5), ("purple", "보라 장갑", 74, 8), ("star", "별 장갑", 84, 12)]
PLACEMENT = 3


def brain_avg(scores):
    r = [x for x in scores if x is not None][-10:]
    return round(sum(r) / len(r)) if r else 0


def brain_tier(scores):
    """→ (키, 이름). 3판 전엔 하얀 장갑(배치 중)."""
    n = len([x for x in scores if x is not None])
    if n < PLACEMENT:
        return "white", "하얀 장갑 (배치 중)"
    avg, best = brain_avg(scores), BRAIN_TIERS[0]
    for t in BRAIN_TIERS:
        if avg >= t[2] and n >= t[3]:
            best = t
    return best[0], best[1]


def brain_next(scores):
    n = len([x for x in scores if x is not None])
    if n < PLACEMENT:
        return f"배치까지 {PLACEMENT - n}판"
    key = brain_tier(scores)[0]
    i = [t[0] for t in BRAIN_TIERS].index(key)
    if i + 1 >= len(BRAIN_TIERS):
        return "최고 장갑"
    k, name, need, games = BRAIN_TIERS[i + 1]
    out = []
    if brain_avg(scores) < need:
        out.append(f"평균 {need}점")
    if n < games:
        out.append(f"{games - n}판 더")
    return f"{name}까지 " + (" · ".join(out) or "조금만 더")


def load_agendas(path=None):
    try:
        with open(path or os.path.join(HERE, "agendas.json"), encoding="utf-8") as f:
            return [a for a in json.load(f) if a.get("conds") or a.get("pool")]
    except Exception:
        return []


def roll_agenda(a, rng, last=None):
    """안건 은행 한 줄 → 이번 판 조건표. 후보(pool)에서 필수 2 · 금지 1 · 가산점 1 을 뽑아
    같은 안건이 나와도 판마다 사장님 취향이 달라지게.
    last: 이 안건이 지난번에 나왔을 때 쓴 조건 {"must": [...], "ban": [...], "bonus": [...]}
          → 그때 안 쓴 후보를 먼저 뽑아서, 지난 판 정답을 그대로 말하면 안 통하게."""
    if a.get("conds"):
        return dict(a)
    p, last = a["pool"], last or {}

    def pick(kind, n):
        cands = list(p.get(kind, []))
        rng.shuffle(cands)
        cands.sort(key=lambda c: c["id"] in last.get(kind, ()))     # 지난번에 안 쓴 것 먼저
        return [dict(c, type=kind) for c in cands[:min(n, len(cands))]]
    conds = pick("must", 2) + pick("ban", 1) + pick("bonus", 1)
    return dict({k: v for k, v in a.items() if k != "pool"}, conds=conds)


def pick_agendas(bank, rng, n=None, recent=(), last_conds=None):
    """한 판 안건 n 개 — 기획 업무 30% : 가벼운 안건 70%.
    recent: 최근 판들에 나온 안건 id — 될 수 있으면 다시 안 나오게 뒤로 미룸."""
    n = n or N_AGENDA
    recent = list(recent)
    work = [a for a in bank if a.get("kind", "work") == "work"]
    fun = [a for a in bank if a.get("kind") == "fun"]
    rng.shuffle(work)
    rng.shuffle(fun)
    age = lambda a: (len(recent) - recent.index(a["id"])) if a["id"] in recent else 10 ** 6   # 안 나온 것 먼저
    work.sort(key=lambda a: -age(a))
    fun.sort(key=lambda a: -age(a))
    # 가벼운 안건 70% — 3개면 가벼운 1 · 2 · 3개가 10 · 70 · 20% (평균 2.1개)
    k_fun = (rng.choices([1, 2, 3], [10, 70, 20])[0] if n == 3 else round(n * 0.7)) if fun else 0
    k_fun = max(n - len(work), min(k_fun, len(fun)))
    out = work[:n - k_fun] + fun[:k_fun]
    rng.shuffle(out)
    last_conds = last_conds or {}
    return [roll_agenda(a, rng, last_conds.get(a["id"])) for a in out[:n]]


def swear(t):
    """띄어쓰기·기호·숫자를 끼워 넣은 욕(시 발, 시1발)도 잡는다."""
    return bool(SWEAR_RE.search(re.sub(r"[\s\W\d_]+", "", t or "")))


def norm(t):
    return re.sub(r"[\s.,!?~…'\"]+", "", (t or "").lower())


class Game:
    def __init__(self, members, now, api_key="", model=boss_ai.MODEL_BIG, agendas=None, rng=None, notify=None,
                 recent=(), last_conds=None):
        self.rng = rng or random.Random()
        self.order = [m["id"] for m in members]
        self.players = {m["id"]: dict(id=m["id"], name=m["name"], ch=m.get("ch"), score=0, used=0, used_total=0,
                                      lock=0.0, mute=0.0, hints=[], stress=0.0, faint=0.0,
                                      inside=False, knock_t=0.0, nags=0, in_t=0.0) for m in members}
        bank = list(agendas if agendas is not None else load_agendas())
        self.agendas = pick_agendas(bank, self.rng, recent=recent, last_conds=last_conds)
        self.persona = self.rng.choice(PERSONAS)
        self.api_key, self.model = api_key, model
        self.notify = notify or (lambda msg: None)       # 방장 화면 알림 (모델 실패 등)
        self.ai, self.phase, self.t_end = -1, "intro", now + TIMES["intro"]
        self.queue, self.judging, self.heard = [], None, []
        self.acc = None                                  # 이번 아젠다 채택된 사람
        self.chat, self.seq, self.ev, self.eid = [], 0, [], 0
        self.version = 0
        self.ranking = []
        self.brain = {}
        self.log = dict(persona=self.persona, agendas=[a["id"] for a in self.agendas], proposals=[])
        self.usage = dict(claude=0, keyword=0, fail=0, in_tok=0, out_tok=0)
        self._lock = threading.Lock()
        self.later = []                                  # (시각, 할 일) — 노크 뒤 "들어와" 처럼 살짝 늦게
        self.tips, self.tip_seq = {}, 0                  # 📨 제보: id → dict(frm, to, real, cond, text, ag, state, t)
        self.brain_adj = {}                              # 제보로 생긴 추리력 가감 (pid → [점수])
        self.last_t = now

    # ------------------------------------------------ 기록 · 연출
    @property
    def agenda(self):
        return self.agendas[self.ai] if 0 <= self.ai < len(self.agendas) else None

    def line(self, kind, text, who=None, name="", to=None):
        self.seq += 1
        self.chat.append(dict(s=self.seq, k=kind, x=text, w=who, n=name, to=to, t=time.time()))
        self.chat = self.chat[-300:]
        self.version += 1

    def boss_say(self, text, to=None):
        self.line("boss", text, "boss", "사장님", to)

    def fx(self, kind, pid=None, **kw):
        self.eid += 1
        self.ev.append(dict(id=self.eid, k=kind, p=pid, **kw))
        self.ev = self.ev[-30:]
        self.version += 1

    def set_phase(self, ph, now):
        self.phase, self.t_end = ph, now + TIMES.get(ph, 0)
        self.version += 1

    # ------------------------------------------------ 진행
    def tick(self, now):
        dt, self.last_t = max(0.0, now - self.last_t), now
        for p in self.players.values():
            if p["stress"] > 0 and p["faint"] <= now:
                p["stress"] = max(0.0, p["stress"] - STRESS_DECAY * dt)
        for t in self.tips.values():                     # 수락·거절 안 하면 자동 거절
            if t["state"] == "offered" and now - t["t"] > TIP_TIMEOUT:
                t["state"] = "declined"
                self.line("priv", f"📨 {self.players[t['to']]['name']}님이 제보에 답하지 않았어요.", to=t["frm"])
                self.version += 1
        due = [x for x in self.later if x[0] <= now]
        self.later = [x for x in self.later if x[0] > now]
        for _, fn in due:
            fn(now)
        j = self.judging
        if j and j.get("res") is not None and now - j["t0"] >= MIN_THINK:
            self.apply(j, now)
        ph = self.phase
        if ph == "intro" and now >= self.t_end:
            self.next_agenda(now)
        elif ph == "announce" and now >= self.t_end:
            self.set_phase("open", now)
            self.line("sys", "📝 사장님 앞으로 걸어가서 ↓ 키를 누르면 제안할 수 있어요.")
        elif ph == "open":
            for p in self.players.values():                      # 들어와서 말없이 버티면 내보냄
                busy = (self.judging and self.judging["pid"] == p["id"]) or any(q[0] == p["id"] for q in self.queue)
                if p["inside"] and not busy and now - p["in_t"] > IDLE_IN:
                    p["inside"] = False
                    p["lock"] = max(p["lock"], now + 3)
                    self.boss_say("할 말 없으면 나가 줘. 다음 사람 기다려.")
                    self.line("priv", f"🚪 {IDLE_IN}초 동안 제안이 없어서 사장실에서 나왔어요.", to=p["id"])
            if not self.judging and self.queue:
                self.start_judge(now)
            all_out = all(p["used"] >= MAX_TRY for p in self.players.values())
            if not self.judging and not self.queue and (now >= self.t_end or all_out):
                self.time_over(now)
        elif ph in ("exit", "timeout") and now >= self.t_end:
            self.next_agenda(now)

    def next_agenda(self, now):
        self.ai += 1
        self.queue, self.judging, self.heard, self.acc = [], None, [], None
        for t in self.tips.values():                     # 안건이 바뀌면 남은 제보는 무효
            if t["state"] in ("offered", "accepted"):
                t["state"] = "void"
        for p in self.players.values():
            p["used"], p["lock"], p["inside"] = 0, 0.0, False
        if self.ai >= len(self.agendas):
            return self.finish(now)
        a = self.agenda
        self.set_phase("announce", now)
        self.line("sys", f"📋 안건 {self.ai + 1}/{len(self.agendas)}: {a['title']}")
        self.boss_say(a.get("intro") or f"{a['title']}, 좋은 생각 있으면 가져와.")
        self.fx("announce", title=a["title"], n=self.ai + 1)

    def time_over(self, now):
        a = self.agenda
        for p in self.players.values():
            p["inside"] = False
        self.set_phase("timeout", now)
        self.boss_say("다들 생각 좀 하고 와.")
        musts = [c["desc"] for c in a["conds"] if c["type"] == "must"]
        bans = [c["desc"] for c in a["conds"] if c["type"] == "ban"]
        bon = [c["desc"] for c in a["conds"] if c["type"] == "bonus"]
        self.line("sys", f"⏰ 시간 초과 — 사장님 속마음 공개\n· 꼭: {' / '.join(musts)}\n· 절대 싫음: {' / '.join(bans)}"
                         + (f"\n· 있으면 좋음: {' / '.join(bon)}" if bon else ""))
        self.fx("timeout")

    def finish(self, now):
        self.set_phase("end", now)
        rk = sorted(self.players.values(), key=lambda p: (-p["score"], p["used_total"]))
        self.ranking = [p["id"] for p in rk]
        top = rk[0] if rk else None
        if top and top["score"] > 0:
            ties = [p for p in rk if p["score"] == top["score"] and p["used_total"] == top["used_total"]]
            win = " · ".join(p["name"] for p in ties)
            self.line("sys", f"🏆 결재왕: {win} ({top['score']:g}점)")
        else:
            self.line("sys", "🏁 오늘은 아무도 결재를 못 받았어요…")
        self.line("sys", "📊 " + "  ".join(f"{p['name']} {p['score']:g}점(제안 {p['used_total']}번)" for p in rk))
        self.brain = {pid: self.brain_of(pid) for pid in self.players}
        br = sorted(((b["score"], self.players[pid]["name"]) for pid, b in self.brain.items() if b["score"] is not None),
                    reverse=True)
        if br:
            self.line("sys", "🧠 이번 판 추리력 — " + " · ".join(f"{n} {sc}" for sc, n in br))
        self.log["brain"] = self.brain
        self.fx("end", top["id"] if top and top["score"] > 0 else None)

    # ------------------------------------------------ 🧠 추리력
    def brain_of(self, pid):
        """안건별 추리력 (0~100) 평균.
        - 채택: k번째 제안에 채택 → 100 - 12(k-1)
        - 못 받았으면: 가장 가까웠던 제안의 필수 조건 충족률 × 70 (금지에 걸리면 -0.5)
        - 힌트 반영: 받은 힌트의 조건을 다음 제안에서 맞췄는가 × 15
        - 엉뚱한 제안·단어 나열·시말서: 하나당 -10
        제안을 한 번도 안 한 안건은 빼고 계산."""
        per, follow_n, follow_hit = [], 0, 0
        for a in self.agendas:
            es = [e for e in self.log["proposals"] if e.get("pid") == pid and e["ag"] == a["id"]]
            if not es:
                continue
            judged = [e for e in es if e["src"] != "swear"]
            musts = [c["id"] for c in a["conds"] if c["type"] == "must"]
            bans = [c["id"] for c in a["conds"] if c["type"] == "ban"]
            types = {c["id"]: c["type"] for c in a["conds"]}
            best = 0.0
            for e in judged:
                r = e.get("results") or {}
                cov = sum(r.get(m) == "met" for m in musts) / max(1, len(musts)) - \
                    0.5 * any(r.get(b) == "violated" for b in bans)
                best = max(best, cov)
            score = 70 * best
            acc = next((i for i, e in enumerate(judged) if e["accept"]), None)
            if acc is not None:
                score = max(score, 100 - 12 * acc)
            given, fr = [], []
            for e in judged:
                r = e.get("results") or {}
                if given:
                    ok = [(r.get(c) != "violated") if types.get(c) == "ban" else (r.get(c) == "met") for c in given]
                    fr.append(sum(ok) / len(ok))
                    follow_n += len(ok)
                    follow_hit += sum(ok)
                if e.get("hint_cond"):
                    given.append(e["hint_cond"])
            if fr and acc != 0:
                score += 15 * sum(fr) / len(fr)
            score -= 10 * sum(1 for e in es if e.get("weird") or e["src"] in ("stuffed", "swear"))
            per.append(dict(t=a["title"], sc=max(0, min(100, round(score)))))
        total = round(sum(x["sc"] for x in per) / len(per)) if per else None
        adj = sum(self.brain_adj.get(pid, []))           # 📨 제보: 간파·진짜 공유 +, 거짓말 들킴 -15
        if total is not None and adj:
            total = max(0, min(100, total + adj))
        elif total is None and adj < 0:
            total = max(0, 50 + adj)
        return dict(score=total, per=per, follow=[follow_hit, follow_n], tip=adj)

    # ------------------------------------------------ 행동
    def propose(self, pid, text, now):
        p = self.players.get(pid)
        text = re.sub(r"\s+", " ", (text or "")).strip()[:400]   # 제안 최대 400자
        if not p or not text:
            return
        if self.phase != "open":
            return self.line("priv", "지금은 제안 시간이 아니에요.", to=pid)
        if p["faint"] > now:
            return self.line("priv", "😵 쓰러져 있어요…", to=pid)
        if not p["inside"]:
            return self.line("priv", "🚪 사장실 문을 노크하고 들어가야 제안할 수 있어요.", to=pid)
        if p["lock"] > now:
            return self.line("priv", f"🤔 아직 고민 중 ({int(p['lock'] - now) + 1}초)", to=pid)
        if p["used"] >= MAX_TRY:
            return self.line("priv", "이번 안건 제안 기회를 다 썼어요. 채팅으로 다른 사람을 도와 보세요!", to=pid)
        if any(q[0] == pid for q in self.queue) or (self.judging and self.judging["pid"] == pid):
            return self.line("priv", "이미 줄 서 있어요.", to=pid)
        if len(norm(text)) < 2:
            return
        if swear(text):                                  # 📄 사장 앞에서 욕 → 시말서 (제안은 판정 안 하고 돌려보냄)
            self.line("say", text, pid, p["name"])         # 한 말은 그대로 보임
            self.log["proposals"].append(dict(ag=self.agenda["id"], pid=pid, who=p["name"], text=text, accept=False,
                                              src="swear", at=round(now, 1)))
            return self.sheet(p, now, "제안")
        self.line("say", text, pid, p["name"])
        if norm(text) in self.heard:
            p["in_t"] = now
            self.boss_say("그거 아까 들었는데?")
            self.line("priv", "같은 제안은 기회가 차감되지 않아요.", to=pid)
            self.fx("dup", pid)
            return
        self.heard.append(norm(text))
        p["in_t"] = now
        self.queue.append((pid, text))
        if self.judging or len(self.queue) > 1:
            self.line("priv", f"🚶 줄 섰어요 (앞에 {len(self.queue) - 1 + bool(self.judging)}명)", to=pid)
        self.version += 1

    def say(self, pid, text, now=None, inside=None):
        """inside: 말한 사람 캐릭터가 사장실 안에 있나 (그 사람 PC 가 알려 줌). 밖에선 욕해도 됨."""
        p = self.players.get(pid)
        text = (text or "").strip()[:500]                       # 채팅 최대 500자
        now = now or time.time()
        if not p or not text:
            return
        if p["faint"] > now:
            return self.line("priv", "😵 쓰러져 있어서 말을 못 해요…", to=pid)
        if p["mute"] > now:
            return self.line("priv", f"📄 시말서 쓰는 중… {int(p['mute'] - now) + 1}초 동안 채팅 금지", to=pid)
        if (inside or (inside is None and p["inside"])) and swear(text):
            self.line("say", text, pid, p["name"])         # 한 말은 그대로 보이고, 시말서는 그 뒤에
            return self.sheet(p, now, "사장실에서 한 말")
        self.line("say", text, pid, p["name"])

    def sheet(self, p, now, what):
        """📄 시말서: 1분 채팅 금지(사장실 안팎 모두) + 사장실에서 쫓겨나 자리로 + 스트레스."""
        p["mute"] = now + MUTE_SEC
        if p["inside"] or any(q[0] == p["id"] for q in self.queue):
            p["inside"] = False                          # 🚪 바로 나가! → 자리로 걸어감 (기회는 안 깎음)
            self.queue = [q for q in self.queue if q[0] != p["id"]]
            p["lock"] = max(p["lock"], now + THINK_LOCK)
        self.boss_say("방금 뭐라고 했어? 당장 나가서 시말서 써 와.")
        self.line("sys", f"📄 {p['name']}님 시말서 — {MUTE_SEC}초 채팅 금지")
        self.line("priv", f"{what}에 욕이 들어가서 시말서를 쓰는 중이에요. {MUTE_SEC}초 동안 어디서도 채팅할 수 없고, "
                          "자리로 쫓겨났어요. (사장실 밖에서 한 욕은 괜찮아요)", to=p["id"])
        self.fx("swear", p["id"])
        self.stress_up(p, STRESS_SHEET, now)

    # ------------------------------------------------ 🚪 노크 · 사장실 출입
    def knock(self, pid, now):
        p = self.players.get(pid)
        if not p or now - p["knock_t"] < KNOCK_GAP or p["inside"]:
            return
        p["knock_t"] = now
        if p["faint"] > now:
            return
        self.line("say", "똑똑", pid, p["name"])
        self.fx("knock", pid)
        if self.phase != "open":
            reply, ok = "지금은 안 돼. 이따 와.", False
        elif p["lock"] > now:
            reply, ok = "방금 나갔잖아. 좀 더 생각하고 와.", False
        elif p["used"] >= MAX_TRY:
            reply, ok = "또 왔어? 이번 건은 그만하자.", False
        elif self.busy_with() not in (None, pid):            # 🚪 다른 사람이 안에 있거나 얘기 중이면 못 들어감
            reply, ok = self.rng.choice(["잠깐, 지금 얘기 중이야.", "지금 손님 있어. 이따 와.", "좀 기다려 봐, 얘기 중이야."]), False
        else:
            reply, ok = self.rng.choice(["들어와.", "네~ 들어와요.", "어, 들어와."]), True

        def answer(t):
            nonlocal ok, reply
            if ok and self.busy_with() not in (None, pid):    # 1초 사이에 다른 사람이 먼저 들어갔으면
                ok, reply = False, "어, 잠깐만. 지금 얘기 중이야."
            if ok and self.phase == "open":
                p["inside"], p["in_t"] = True, t
                self.fx("enter", pid)
            self.boss_say(reply)
            if not ok:
                self.fx("deny", pid)
        self.later.append((now + 1.0, answer))
        self.version += 1

    def queue_has_room(self):
        return len(self.queue) < 3

    def busy_with(self):
        """사장실을 쓰고 있는 사람 (안에 있거나, 판정 중이거나, 줄에 있음) → pid / None."""
        if self.judging:
            return self.judging["pid"]
        for p in self.players.values():
            if p["inside"]:
                return p["id"]
        return self.queue[0][0] if self.queue else None

    def go_out(self, pid):
        p = self.players.get(pid)
        if p and p["inside"]:
            p["inside"] = False
            self.version += 1

    # ------------------------------------------------ 📨 제보 (진짜 / 가짜)
    def offer_tip(self, frm, to, real, pick, now):
        """frm 이 to 에게 제보. real=True 면 pick = 내가 받은 힌트 번호(이번 안건), False 면 pick = 직접 쓴 가짜 문장."""
        a, f, r = self.agenda, self.players.get(frm), self.players.get(to)
        if not a or not f or not r or frm == to:
            return
        if self.phase != "open":
            return self.line("priv", "📨 제보는 안건 진행 중에만 줄 수 있어요.", to=frm)
        if f["mute"] > now:
            return self.line("priv", "📄 시말서 쓰는 중엔 제보도 못 해요.", to=frm)
        busy = [t for t in self.tips.values() if t["frm"] == frm and t["to"] == to and
                (t["state"] in ("offered", "accepted") or now - t["t"] < TIP_GAP)]
        if busy:
            return self.line("priv", f"📨 {r['name']}님에게는 조금 있다가 다시 제보할 수 있어요.", to=frm)
        if real:
            mine = [h for h in f["hints"] if h["ag"] == a["id"]]
            try:
                h = mine[int(pick)]
            except Exception:
                return self.line("priv", "📨 줄 수 있는 진짜 힌트가 없어요. 반려될 때 받은 힌트만 진짜로 줄 수 있어요.", to=frm)
            text, cond = h["text"], h["cond"]
        else:
            text, cond = re.sub(r"\s+", " ", str(pick or "")).strip()[:150], None
            if len(text) < 2:
                return
        self.tip_seq += 1
        tid = self.tip_seq
        self.tips[tid] = dict(id=tid, frm=frm, to=to, real=bool(real), cond=cond, text=text, ag=a["id"],
                              state="offered", t=now)
        self.line("priv", f"📨 {r['name']}님에게 {'진짜' if real else '가짜'} 제보를 보냈어요. (받을지 기다리는 중)", to=frm)
        self.fx("tip_offer", to, frm=frm, tid=tid)
        self.version += 1

    def answer_tip(self, pid, tid, accept, now):
        t = self.tips.get(tid)
        if not t or t["to"] != pid or t["state"] != "offered":
            return
        f = self.players[t["frm"]]
        if not accept:
            t["state"] = "declined"
            self.line("priv", f"📨 {self.players[pid]['name']}님이 제보를 거절했어요.", to=t["frm"])
            self.version += 1
            return
        t["state"] = "accepted"
        self.line("hint", f"📨 {f['name']}님 제보: {t['text']}", to=pid)
        self.line("priv", "   진짜일까 가짜일까? 바로 다음 제안 결과로 점수가 정산돼요.", to=pid)
        self.line("priv", f"📨 {self.players[pid]['name']}님이 제보를 받았어요. 다음 제안 결과를 기다려요.", to=t["frm"])
        self.fx("tip_got", pid, frm=t["frm"])
        self.version += 1

    def give(self, pid, delta, why=""):
        """점수 변화 + 머리 위에 실시간으로 표시."""
        p = self.players[pid]
        p["score"] = round(p["score"] + delta, 2)
        self.fx("score", pid, d=delta, why=why)

    def settle_tips(self, pid, accepted, now):
        """pid 의 판정이 나오면, 받아 둔 제보를 정산 → (이 사람 결재 점수 배율, 설명들)."""
        a = self.agenda
        mine = [t for t in self.tips.values() if t["to"] == pid and t["state"] == "accepted" and t["ag"] == a["id"]]
        for t in mine:
            t["state"] = "settled"
        reals = [t for t in mine if t["real"]]
        fakes = [t for t in mine if not t["real"]]
        name = self.players[pid]["name"]
        gain = 1.0
        if accepted:
            if fakes:                                    # 🕵 가짜를 간파하고 다른 제안으로 결재 → 더블, 거짓말한 사람 -1
                gain = TIP_SEE_THROUGH
                for t in fakes:
                    liar = self.players[t["frm"]]
                    self.give(liar["id"], TIP_CAUGHT, "lie_caught")
                    self.brain_adj.setdefault(liar["id"], []).append(-15)
                    self.line("sys", f"🕵 {name}님이 {liar['name']}님의 가짜 제보를 간파하고 결재 성공! "
                                     f"{name} +{TIP_SEE_THROUGH:g} · {liar['name']} {TIP_CAUGHT:g}")
                self.brain_adj.setdefault(pid, []).append(+5)
            elif reals:                                  # 🤝 진짜 제보로 바로 결재 → 반반
                gain = TIP_SHARE
                for t in reals:
                    g = self.players[t["frm"]]
                    self.give(g["id"], TIP_SHARE, "share")
                    self.brain_adj.setdefault(g["id"], []).append(+5)
                    self.line("sys", f"🤝 {g['name']}님 제보로 {name}님 결재! 둘이 반반 (+{TIP_SHARE:g} / +{TIP_SHARE:g})")
        else:
            for t in fakes:                              # 🤥 가짜 제보에 넘어가 반려 → 준 사람 +0.3
                liar = self.players[t["frm"]]
                self.give(liar["id"], TIP_LIE_WIN, "lie_win")
                self.brain_adj.setdefault(liar["id"], []).append(+3)
                self.line("priv", f"🤥 속이기 성공! {name}님이 반려됐어요. (+{TIP_LIE_WIN:g})", to=liar["id"])
            for t in reals:
                self.line("priv", f"📨 {name}님이 진짜 제보를 받고도 반려됐어요.", to=t["frm"])
        return gain

    # ------------------------------------------------ 😩 스트레스
    def stress_up(self, p, amt, now):
        p["stress"] = min(100.0, p["stress"] + amt)
        lim, chance = FAINT_RISK
        if p["faint"] <= now and (p["stress"] >= 100 or (p["stress"] >= lim and self.rng.random() < chance)):
            self.faint(p, now)

    def faint(self, p, now):
        p["faint"] = now + FAINT_SEC
        p["inside"] = False
        p["lock"] = max(p["lock"], now + FAINT_SEC + THINK_LOCK)
        p["stress"] = 50.0
        self.queue = [q for q in self.queue if q[0] != p["id"]]
        self.line("sys", f"😵 {p['name']}님이 스트레스로 쓰러졌어요! ({FAINT_SEC}초)")
        self.later.append((now + 1.2, lambda t: self.boss_say("어어, 괜찮아?! 누가 물 좀 갖다줘!")))
        self.fx("faint", p["id"])

    # ------------------------------------------------ 판정
    def start_judge(self, now):
        pid, text = self.queue.pop(0)
        a = self.agenda
        past = [h for h in self.players[pid]["hints"] if h["ag"] == a["id"]]
        j = self.judging = dict(pid=pid, text=text, t0=now, res=None, ag=a)
        self.fx("think", pid)

        def run():
            try:
                r = boss_ai.judge(a, text, self.api_key, self.model, past, self.persona)
            except Exception as e:                      # 판정이 통째로 죽어도 게임은 계속
                r = boss_ai.keyword_judge(a, text)
                r.update(src="keyword", err=f"{type(e).__name__}", ms=0, model="", raw="", usage={})
                r["accept"] = False
            with self._lock:
                j["res"] = r
        threading.Thread(target=run, daemon=True).start()

    def apply(self, j, now):
        self.judging = None
        r, pid, a = j["res"], j["pid"], j["ag"]
        p = self.players[pid]
        u = self.usage
        if r["src"] == "claude":
            u["claude"] += 1
            u["in_tok"] += int(r.get("usage", {}).get("input_tokens", 0))
            u["out_tok"] += int(r.get("usage", {}).get("output_tokens", 0))
        else:
            u["keyword"] += 1
        if r.get("err"):
            u["fail"] += 1
            self.notify(f"🤖 Sonnet 판정 실패 → 키워드 판정으로 대신했어요 ({r['err']})")
        entry = dict(ag=a["id"], pid=pid, who=p["name"], text=j["text"], accept=r["accept"],
                                          results=r["results"], hint=r.get("hint"), public=r.get("public"),
                                          weird=r.get("weird"), nag=r.get("nag"),
                                          src=r["src"], model=r.get("model"), ms=r.get("ms"), err=r.get("err"),
                                          raw=r.get("raw"), at=round(now, 1))
        self.log["proposals"].append(entry)
        p["used_total"] += 1
        gain = self.settle_tips(pid, r["accept"], now)   # 📨 받아 둔 제보 정산
        if r["accept"]:
            self.give(pid, gain, "accept")
            self.acc = pid
            for q in self.players.values():
                q["inside"] = False
            self.boss_say(r.get("yes_line") or a.get("yes_line") or "좋아, 바로 가지!")
            self.line("sys", f"✅ 결재 완료 — {p['name']}님 제안 채택!")
            if self.queue:
                self.line("sys", f"줄 서 있던 제안 {len(self.queue)}개는 기회 차감 없이 취소됐어요.")
            self.queue = []
            self.set_phase("exit", now)
            self.fx("accept", pid)
            return
        p["used"] += 1
        p["lock"] = now + THINK_LOCK
        p["inside"] = False
        if r.get("weird"):                               # 🗯 엉뚱한 제안 → 모두 앞에서 잔소리 + 스트레스
            p["nags"] += 1
            self.boss_say(r.get("nag") or self.rng.choice(NAGS))
            self.fx("nag", pid)
        else:
            self.boss_say(r.get("public") or self.rng.choice(["음… 다음.", "흠, 글쎄.", "그건 좀…", "다음 사람."]))
        given = [h["cond"] for h in p["hints"] if h["ag"] == a["id"]]
        hc, ht = r.get("hint_cond"), r.get("hint")
        if r["src"] == "stuffed":                        # 단어 나열 → 힌트 없음 (힌트 뽑기 방지)
            self.line("priv", "🙅 단어만 나열한 제안이라 힌트가 없어요. 장소·물건을 하나 정해서 구체적으로 말해 보세요.", to=pid)
        else:
            if not ht:
                hc, ht = boss_ai.fallback_hint(a, r["results"], given)
            p["hints"].append(dict(ag=a["id"], cond=hc, text=ht))
            entry["hint_cond"] = hc
            self.line("hint", f"🤫 사장님 속마음: {ht}", to=pid)
        left = MAX_TRY - p["used"]
        self.line("priv", f"반려 — 자리에서 {THINK_LOCK}초 고민 · 남은 기회 {left}번", to=pid)
        self.fx("reject", pid)
        self.stress_up(p, STRESS_NAG if r.get("weird") else STRESS_REJECT, now)

    # ------------------------------------------------ 화면 정보
    def remain(self, now):
        return max(0.0, self.t_end - now)

    def view(self, pid, now):
        a = self.agenda
        qids = [q[0] for q in self.queue]
        me = self.players.get(pid)
        mine = None
        if me:
            qpos = 1 if (self.judging and self.judging["pid"] == pid) else \
                (qids.index(pid) + 1 + bool(self.judging) if pid in qids else 0)
            mine = dict(used=me["used"], max=MAX_TRY, lock=round(max(0.0, me["lock"] - now), 1), q=qpos,
                        mute=round(max(0.0, me["mute"] - now), 1), stress=int(me["stress"]),
                        faint=round(max(0.0, me["faint"] - now), 1), inside=me["inside"],
                        hints=[h for h in me["hints"]],
                        offers=[dict(id=t["id"], frm=t["frm"], n=self.players[t["frm"]]["name"]) for t in self.tips.values()
                                if t["to"] == pid and t["state"] == "offered"],
                        sent=[dict(to=t["to"], st=t["state"]) for t in self.tips.values()
                              if t["frm"] == pid and t["state"] in ("offered", "accepted")])
        reveal = None
        if a and self.phase == "timeout":
            reveal = [dict(t=c["type"], d=c["desc"]) for c in a["conds"]]
        return dict(
            phase=self.phase, rf=round(self.remain(now), 1), ai=self.ai, na=len(self.agendas),
            ag=(dict(id=a["id"], title=a["title"]) if a and self.phase != "intro" else None),
            players=[dict(id=i, n=self.players[i]["name"], ch=self.players[i]["ch"], sc=self.players[i]["score"],
                          used=self.players[i]["used"], lock=self.players[i]["lock"] > now, mute=self.players[i]["mute"] > now,
                          faint=self.players[i]["faint"] > now, inside=self.players[i]["inside"],
                          q=i in qids) for i in self.order],
            boss=dict(think=bool(self.judging), who=(self.judging or {}).get("pid")),
            acc=self.acc, me=mine, reveal=reveal, rank=self.ranking,
            brain=(self.brain.get(pid) if self.phase == "end" else None),
            win=(self.ranking[0] if self.ranking and self.players[self.ranking[0]]["score"] > 0 else None),
            chat=[dict(s=c["s"], k=c["k"], x=c["x"], w=c["w"], n=c["n"]) for c in self.chat[-120:]
                  if c["to"] is None or c["to"] == pid],
            ev=self.ev[-20:])

    def usage_line(self):
        u = self.usage
        cost = u["in_tok"] / 1e6 * 3 + u["out_tok"] / 1e6 * 15
        return (f"🤖 이번 판 판정: Sonnet {u['claude']}번 · 키워드 {u['keyword']}번 · 실패 {u['fail']}번"
                f" · 예상 비용 약 ${cost:.3f}")


def used_conds(agendas):
    """이번 판에 쓴 조건 → {안건 id: {"must": [...], "ban": [...], "bonus": [...]}} (다음에 다른 걸 뽑으려고 기억)."""
    return {a["id"]: {k: [c["id"] for c in a["conds"] if c["type"] == k] for k in ("must", "ban", "bonus")}
            for a in agendas}
