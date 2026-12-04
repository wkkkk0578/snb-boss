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

TIMES = dict(intro=4, announce=5, open=240, exit=7, timeout=8, end=0)
MAX_TRY = 5               # 아젠다마다 1인 제안 기회
THINK_LOCK = 10           # 반려 후 자리에서 고민하는 시간 (초)
MIN_THINK = 1.6           # 사장님이 생각하는 최소 시간 (바로 답하면 어색함)
N_AGENDA = 3
MAX_PLAYERS = 6           # 쿠리만주(사장님) 를 뺀 캐릭터 6종
MUTE_SEC = 60             # 사장실 안에서 욕하면 시말서 → 채팅 금지
KNOCK_GAP = 2.0           # 노크 연타 방지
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


def load_agendas(path=None):
    try:
        with open(path or os.path.join(HERE, "agendas.json"), encoding="utf-8") as f:
            return [a for a in json.load(f) if a.get("conds")]
    except Exception:
        return []


def swear(t):
    """띄어쓰기·기호·숫자를 끼워 넣은 욕(시 발, 시1발)도 잡는다."""
    return bool(SWEAR_RE.search(re.sub(r"[\s\W\d_]+", "", t or "")))


def norm(t):
    return re.sub(r"[\s.,!?~…'\"]+", "", (t or "").lower())


class Game:
    def __init__(self, members, now, api_key="", model=boss_ai.MODEL_BIG, agendas=None, rng=None, notify=None):
        self.rng = rng or random.Random()
        self.order = [m["id"] for m in members]
        self.players = {m["id"]: dict(id=m["id"], name=m["name"], ch=m.get("ch"), score=0, used=0, used_total=0,
                                      lock=0.0, mute=0.0, hints=[], stress=0.0, faint=0.0,
                                      inside=False, knock_t=0.0, nags=0) for m in members}
        bank = list(agendas if agendas is not None else load_agendas())
        self.rng.shuffle(bank)
        self.agendas = bank[:N_AGENDA]
        self.persona = self.rng.choice(PERSONAS)
        self.api_key, self.model = api_key, model
        self.notify = notify or (lambda msg: None)       # 방장 화면 알림 (모델 실패 등)
        self.ai, self.phase, self.t_end = -1, "intro", now + TIMES["intro"]
        self.queue, self.judging, self.heard = [], None, []
        self.acc = None                                  # 이번 아젠다 채택된 사람
        self.chat, self.seq, self.ev, self.eid = [], 0, [], 0
        self.version = 0
        self.ranking = []
        self.log = dict(persona=self.persona, agendas=[a["id"] for a in self.agendas], proposals=[])
        self.usage = dict(claude=0, keyword=0, fail=0, in_tok=0, out_tok=0)
        self._lock = threading.Lock()
        self.later = []                                  # (시각, 할 일) — 노크 뒤 "들어와" 처럼 살짝 늦게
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
            self.line("sys", f"🏆 결재왕: {win} (채택 {top['score']}개)")
        else:
            self.line("sys", "🏁 오늘은 아무도 결재를 못 받았어요…")
        self.line("sys", "📊 " + "  ".join(f"{p['name']} {p['score']}개(제안 {p['used_total']}번)" for p in rk))
        self.fx("end", top["id"] if top and top["score"] > 0 else None)

    # ------------------------------------------------ 행동
    def propose(self, pid, text, now):
        p = self.players.get(pid)
        text = re.sub(r"\s+", " ", (text or "")).strip()[:80]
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
            self.log["proposals"].append(dict(ag=self.agenda["id"], who=p["name"], text=text, accept=False,
                                              src="swear", at=round(now, 1)))
            return self.sheet(p, now, "제안")
        self.line("say", text, pid, p["name"])
        if norm(text) in self.heard:
            self.boss_say("그거 아까 들었는데?")
            self.line("priv", "같은 제안은 기회가 차감되지 않아요.", to=pid)
            self.fx("dup", pid)
            return
        self.heard.append(norm(text))
        self.queue.append((pid, text))
        if self.judging or len(self.queue) > 1:
            self.line("priv", f"🚶 줄 섰어요 (앞에 {len(self.queue) - 1 + bool(self.judging)}명)", to=pid)
        self.version += 1

    def say(self, pid, text, now=None, inside=None):
        """inside: 말한 사람 캐릭터가 사장실 안에 있나 (그 사람 PC 가 알려 줌). 밖에선 욕해도 됨."""
        p = self.players.get(pid)
        text = (text or "").strip()[:200]
        now = now or time.time()
        if not p or not text:
            return
        if p["faint"] > now:
            return self.line("priv", "😵 쓰러져 있어서 말을 못 해요…", to=pid)
        if p["mute"] > now:
            return self.line("priv", f"📄 시말서 쓰는 중… {int(p['mute'] - now) + 1}초 동안 채팅 금지", to=pid)
        if (inside or (inside is None and p["inside"])) and swear(text):
            return self.sheet(p, now, "사장실에서 한 말")
        self.line("say", text, pid, p["name"])

    def sheet(self, p, now, what):
        """📄 시말서: 1분 채팅 금지 + 스트레스."""
        p["mute"] = now + MUTE_SEC
        self.boss_say("방금 뭐라고 했어? 시말서 써 와.")
        self.line("sys", f"📄 {p['name']}님 시말서 — {MUTE_SEC}초 채팅 금지")
        self.line("priv", f"{what}에 욕이 들어가서 시말서를 쓰는 중이에요. {MUTE_SEC}초 동안 채팅할 수 없어요. "
                          "(사장실 밖에선 괜찮아요)", to=p["id"])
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
        elif self.judging and self.judging["pid"] != pid and not self.queue_has_room():
            reply, ok = "잠깐, 지금 얘기 중이야.", False
        else:
            reply, ok = self.rng.choice(["들어와.", "네~ 들어와요.", "어, 들어와."]), True

        def answer(t):
            if ok and self.phase == "open":
                p["inside"] = True
                self.fx("enter", pid)
            self.boss_say(reply)
            if not ok:
                self.fx("deny", pid)
        self.later.append((now + 1.0, answer))
        self.version += 1

    def queue_has_room(self):
        return len(self.queue) < 3

    def go_out(self, pid):
        p = self.players.get(pid)
        if p and p["inside"]:
            p["inside"] = False
            self.version += 1

    # ------------------------------------------------ 😩 스트레스
    def stress_up(self, p, amt, now):
        p["stress"] = min(100.0, p["stress"] + amt)
        lim, chance = FAINT_RISK
        if p["faint"] <= now and (p["stress"] >= 100 or (p["stress"] >= lim and self.rng.random() < chance)):
            self.faint(p, now)

    def faint(self, p, now):
        p["faint"] = now + FAINT_SEC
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
        self.log["proposals"].append(dict(ag=a["id"], who=p["name"], text=j["text"], accept=r["accept"],
                                          results=r["results"], hint=r.get("hint"), public=r.get("public"),
                                          weird=r.get("weird"), nag=r.get("nag"),
                                          src=r["src"], model=r.get("model"), ms=r.get("ms"), err=r.get("err"),
                                          raw=r.get("raw"), at=round(now, 1)))
        p["used_total"] += 1
        if r["accept"]:
            p["score"] += 1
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
                        hints=[h for h in me["hints"]])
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
            chat=[dict(s=c["s"], k=c["k"], x=c["x"], w=c["w"], n=c["n"]) for c in self.chat[-120:]
                  if c["to"] is None or c["to"] == pid],
            ev=self.ev[-20:])

    def usage_line(self):
        u = self.usage
        cost = u["in_tok"] / 1e6 * 3 + u["out_tok"] / 1e6 * 15
        return (f"🤖 이번 판 판정: Sonnet {u['claude']}번 · 키워드 {u['keyword']}번 · 실패 {u['fail']}번"
                f" · 예상 비용 약 ${cost:.3f}")
