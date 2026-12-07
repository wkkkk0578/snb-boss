# -*- coding: utf-8 -*-
"""S&B 사장님 설득하기 — 바탕화면에 띄워 두고 동료들과 온라인으로 하는 추리 게임.

취향을 숨긴 사장님(쿠리만주)에게 직접 걸어가 제안하고, 반려되며 받은 '나만 보는 힌트'로
사장님 취향을 추리해 먼저 결재받는 게임. 힌트는 채팅으로 공유해도, 거짓말해도 된다.

연결: config.json 의 Supabase Realtime(Broadcast) — S&B 마피아와 같은 서버, 채널 이름만 boss-<방 코드>.
진행: 방장 PC 가 사장님 역할 (판정 · 줄 관리 · 타이머).
Claude API 키: 이 PC 설정 → 없으면 S&B 마피아에 넣어 둔 키 → config.json 순서로 찾는다.
"""
import json
import os
import queue
import random
import secrets
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import boss_core as core  # noqa: E402
import boss_ai  # noqa: E402
import desk as deskmod  # noqa: E402
import office  # noqa: E402

VERSION = "0.18"
APPDIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "SnBBoss")
MAFIA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "SnBMafia")
SETTINGS = os.path.join(APPDIR, "settings.json")
LOGDIR = os.path.join(APPDIR, "logs")
STATS = os.path.join(APPDIR, "my_stats.json")
RECENT = os.path.join(APPDIR, "recent_agendas.json")   # 방장 PC: 최근에 나온 안건 (다음 판엔 덜 나오게)      # 🧠 내 추리력 전적 (내 PC — 누가 방장이든 이어짐)
ERRLOG = os.path.join(APPDIR, "error.log")
APP_NAME = "아기새 채팅방"                     # 🐣 바깥에 보이는 이름은 마피아와 같은 위장 이름
PLAYER_CHARS = [c for c in deskmod.ALL_CHARS if c != office.BOSS_CH]


def log_error(where, exc=None):
    import traceback
    try:
        txt = "".join(traceback.format_exception(*exc)) if exc else traceback.format_exc()
        os.makedirs(APPDIR, exist_ok=True)
        old = ""
        if os.path.exists(ERRLOG):
            with open(ERRLOG, encoding="utf-8", errors="ignore") as f:
                old = f.read()[-60000:]
        with open(ERRLOG, "w", encoding="utf-8") as f:
            f.write(old + f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] v{VERSION} {where}\n{txt}")
    except Exception:
        pass


def build_no():
    try:
        with open(os.path.join(HERE, "version.json"), encoding="utf-8") as f:
            return int(json.load(f).get("version", 0))
    except Exception:
        return 0


BUILD = build_no()


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


# ---------------------------------------------------------------- 연결 (S&B 마피아 Net 과 같음, 채널 이름만 boss-)
def ws_url(url, key):
    if url.startswith(("ws://", "wss://")):
        return url
    host = url.replace("https://", "").replace("http://", "").rstrip("/")
    return f"wss://{host}/realtime/v1/websocket?apikey={key}&vsn=1.0.0"


class Net:
    """Supabase Realtime Broadcast 채널 하나. 받은 메시지는 q 로, 끊기면 3초 뒤 다시 연결."""

    def __init__(self, url, key, room):
        self.url, self.topic = ws_url(url, key), "realtime:boss-" + room
        self.q, self.ws, self.ready, self.alive, self.ref = queue.Queue(), None, False, True, 0
        self.lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        import websocket
        while self.alive:
            self.ws = websocket.WebSocketApp(self.url, on_open=self._open, on_message=self._msg,
                                             on_error=lambda ws, e: self.q.put(("error", str(e))))
            self.ws.run_forever()
            self.ready = False
            if self.alive:
                self.q.put(("error", "연결 끊김 — 다시 연결 중"))
                time.sleep(3)

    def _raw(self, topic, event, payload):
        with self.lock:
            self.ref += 1
            self.ws.send(json.dumps({"topic": topic, "event": event, "payload": payload,
                                     "ref": str(self.ref), "join_ref": "1"}))

    def _open(self, ws):
        self.ref = 0
        self._raw(self.topic, "phx_join", {"config": {"broadcast": {"ack": False, "self": False},
                                                       "presence": {"enabled": False}, "private": False}})

    def _msg(self, ws, raw):
        try:
            m = json.loads(raw)
        except ValueError:
            return
        if m.get("topic") != self.topic:
            return
        p = m.get("payload") or {}
        ev = m.get("event")
        if ev == "phx_reply" and m.get("ref") == "1":
            self.ready = p.get("status") == "ok"
            self.q.put(("open", None) if self.ready else ("error", str(p.get("response"))))
        elif ev == "broadcast" and isinstance(p.get("payload"), dict):
            self.q.put(("msg", p["payload"]))
        elif ev in ("phx_error", "phx_close"):
            self.ready = False
            self.q.put(("error", ev))

    def send(self, msg):
        if self.ready:
            try:
                self._raw(self.topic, "broadcast", {"type": "broadcast", "event": "m", "payload": msg})
            except Exception:
                pass

    def heartbeat(self):
        try:
            self.ws and self.ws.sock and self.ws.sock.connected and self._raw("phoenix", "heartbeat", {})
        except Exception:
            pass

    def close(self):
        self.alive = False
        try:
            self.ws and self.ws.close()
        except Exception:
            pass


class Solo:
    """혼자 연습 (서버 없이)."""
    def __init__(self):
        self.q, self.ready = queue.Queue(), True

    def send(self, msg):
        pass

    def heartbeat(self):
        pass

    def close(self):
        pass


# ---------------------------------------------------------------- 방장
class Host:
    def __init__(self, me, nick, net, api_key="", model=boss_ai.MODEL_BIG):
        self.me, self.net = me, net
        self.api_key, self.model = api_key, model
        self.members = {me: dict(nick=nick, seen=time.time(), ch=random.choice(PLAYER_CHARS))}
        self.order = [me]
        self.game, self.gid = None, ""
        self.last_lobby, self.sent_ver, self.last_views = 0, -1, 0
        self.notices = []
        self.logged = False

    def humans(self):
        out = []
        for m in self.order:
            if m in self.members and m not in out:
                out.append(m)
        return out

    def drop(self, mid):
        self.members.pop(mid, None)
        if mid in self.order:
            self.order.remove(mid)
        self.last_lobby = 0

    def nick_of(self, mid):
        return self.members.get(mid, {}).get("nick", "?")

    def _unique(self, mid, nick):
        nick = (nick or "손님").strip()[:10] or "손님"
        taken = {v["nick"] for k, v in self.members.items() if k != mid}
        base, k = nick, 2
        while nick in taken:
            nick, k = f"{base}{k}", k + 1
        return nick

    def handle(self, m):
        t, mid = m.get("t"), m.get("id")
        if not mid or mid == self.me:
            return
        if t == "hi":
            if mid not in self.members:
                if m.get("build") is not None and m.get("build") != BUILD:
                    self.notices.append(f"🚨 {str(m.get('nick', '?'))[:10]}님은 버전이 달라요 (상대 v{m.get('build')} / 나 v{BUILD}). "
                                        "둘 다 껐다 켜면 최신으로 맞춰져요.")
                if len(self.members) >= core.MAX_PLAYERS or self.game:
                    self.net.send(dict(t="full", to=mid, why="started" if self.game else "full"))
                    return
                used = {v.get("ch") for v in self.members.values()}
                free = [c for c in PLAYER_CHARS if c not in used] or PLAYER_CHARS
                self.members[mid] = dict(nick=self._unique(mid, m.get("nick")), seen=time.time(), ch=random.choice(free))
                if mid not in self.order:
                    self.order.append(mid)
                self.last_lobby = 0
            self.members[mid]["seen"] = time.time()
            if m.get("tier") and self.members[mid].get("tier") != m.get("tier"):
                self.members[mid]["tier"] = str(m["tier"])[:10]
                self.last_lobby = 0
            if isinstance(m.get("rec"), dict) and self.members[mid].get("rec") != m["rec"]:
                self.members[mid]["rec"] = {k: v for k, v in m["rec"].items() if isinstance(v, (int, float))}
                self.last_lobby = 0
        elif t == "bye":
            if mid in self.members and not (self.game and mid in self.game.players):
                self.drop(mid)
        elif t == "act" and self.game:
            self.act(mid, m.get("k"), m.get("text"), m.get("inside"), m)

    def act(self, pid, kind, text=None, inside=None, m=None):
        g = self.game
        if not g:
            return
        now = time.time()
        if kind == "propose":
            g.propose(pid, text, now)
        elif kind == "say":
            g.say(pid, text, now, None if inside is None else bool(inside))
        elif kind == "knock":
            g.knock(pid, now)
        elif kind == "out":
            g.go_out(pid)
        elif kind == "tip":                                   # 📨 제보 보내기
            m = m or {}
            g.offer_tip(pid, m.get("to"), bool(m.get("real")), m.get("pick"), now)
        elif kind == "tipans":                                # 📨 제보 받기 / 거절
            m = m or {}
            g.answer_tip(pid, m.get("tid"), bool(m.get("ok")), now)

    def start(self):
        hs = self.humans()
        mem = [dict(id=h, name=self.nick_of(h), ch=self.members[h].get("ch")) for h in hs]
        self.gid = uuid.uuid4().hex[:8]
        rec = read_json(RECENT, {})
        if isinstance(rec, list):                          # 예전 형식 (안건 id 목록만)
            rec = {"agendas": rec}
        recent, last = rec.get("agendas", []), rec.get("conds", {})
        self.game = core.Game(mem, time.time(), api_key=self.api_key, model=self.model,
                              notify=self.notices.append, recent=recent, last_conds=last)
        last.update(core.used_conds(self.game.agendas))
        write_json(RECENT, {"agendas": (recent + [a["id"] for a in self.game.agendas])[-24:], "conds": last})
        if not self.game.agendas:
            self.game = None
            self.notices.append("🚨 agendas.json 을 못 읽어서 시작할 수 없어요.")
            return False
        if not self.api_key:
            self.notices.append("🤖 Claude 키가 없어서 이번 판은 키워드로 판정해요 (시작 화면 맨 아래에서 키 넣기).")
        self.logged, self.sent_ver, self.last_lobby = False, -1, 0
        self.stamp, self._saved_n = time.strftime("%Y%m%d_%H%M%S"), 0
        return True

    def save_game(self, final=True):
        """판 기록 — 제안이 판정될 때마다 덮어써서, 판이 끝나기 전에 꺼도 남게."""
        g = self.game
        if not g or self.logged:
            return
        self.logged = final
        stamp = getattr(self, "stamp", time.strftime("%Y%m%d_%H%M%S"))
        write_json(os.path.join(LOGDIR, f"game_{stamp}_{self.gid}.json"), dict(
            gid=self.gid, when=stamp, build=BUILD, persona=g.persona,
            agendas=g.agendas, players=[dict(name=p["name"], score=p["score"], used=p["used_total"], stress=int(p["stress"]),
                                             nags=p["nags"], hints=p["hints"]) for p in g.players.values()],
            proposals=g.log["proposals"], usage=g.usage,
            chat=[dict(n=c["n"], k=c["k"], x=c["x"], to=c["to"]) for c in g.chat]))

    def back_to_lobby(self):
        self.game, self.gid = None, ""
        self.last_lobby = 0

    def lobby_msg(self):
        return dict(t="lobby", host=self.me, gid=self.gid, started=bool(self.game), build=BUILD,
                    members=[dict(id=h, nick=self.nick_of(h), ch=self.members[h].get("ch"),
                                 tier=self.members[h].get("tier"), rec=self.members[h].get("rec")) for h in self.humans()],
                    llm=bool(self.api_key))

    def tick(self, now):
        if not self.game:
            for mid in [k for k, v in self.members.items() if k != self.me and now - v["seen"] > 12]:
                self.drop(mid)
        if now - self.last_lobby > 2.0:
            self.last_lobby = now
            self.net.send(self.lobby_msg())
        g = self.game
        if g:
            g.tick(now)
            if len(g.log["proposals"]) != getattr(self, "_saved_n", 0) and g.phase != "end":
                self._saved_n = len(g.log["proposals"])
                self.save_game(final=False)
            if g.phase == "end" and not self.logged:
                if g.usage["claude"] or g.usage["fail"]:
                    self.notices.append(g.usage_line())
                self.save_game()
            if g.version != self.sent_ver or now - self.last_views > 2.5:
                self.sent_ver, self.last_views = g.version, now
                for h in self.humans():
                    if h != self.me and h in g.players:
                        self.net.send(dict(t="view", to=h, gid=self.gid, v=g.view(h, now)))
                if any(h not in g.players for h in self.humans()):
                    self.net.send(dict(t="view", to="*", gid=self.gid, v=g.view(None, now)))
        return self.lobby_msg(), (g.view(self.me, now) if g else None)


# ---------------------------------------------------------------- 화면
BG, PANEL, LINE, TXT, SUB = "#f4f5f9", "#ffffff", "#dde0e8", "#1f2330", "#6b7280"
ACCENT, RED, GOLD, BOSSC, HINTC = "#3d7bfd", "#e5484d", "#b7791f", "#8a5a2b", "#7b4fd6"
SOFT = "#e8ebf2"
NAME_COLORS = ["#e2595b", "#e08a1e", "#2f9e57", "#2b8fd6", "#7b61d9", "#c2479a"]
HELP = [
    ("🎯 목표", "숨은 취향을 가진 사장님에게 안건마다 제안해서 먼저 결재받기. 채택 수가 많으면 결재왕."),
    ("🚪 들어가기", "왼쪽 사장실 문 앞에서 ↓ 노크 → \"들어와\" 하면 문이 열리고 사장님 앞까지 걸어감.\n"
                 "사장실에는 한 번에 한 명만 — 누가 얘기 중이면 \"잠깐, 지금 얘기 중이야\".\n"
                 "사장실에서 나오면 다시 들어갈 때 또 노크. 들어가서 40초 동안 말 없으면 내보냄."),
    ("📝 제안", "사장님 책상 앞에서 ↓ → 한 줄 입력 → Enter. 안건마다 5분, 1인 5번.\n"
              "다른 사람이 말하는 중이면 줄 서서 기다림. 같은 제안은 기회 차감 없이 돌려보냄."),
    ("🧩 정답 구조", "안건마다 꼭 원하는 것 2개 + 절대 싫은 것 1개 (+ 있으면 좋은 것).\n"
                 "꼭 2개를 모두 만족하고 싫은 게 없으면 채택. 판마다 취향이 새로 바뀜.\n"
                 "단어 나열 말고 장소·물건·방법을 하나 정해서 구체적으로!"),
    ("🤫 힌트", "반려되면 나만 보는 '속마음' 힌트 = 조건 하나를 돌려서 말한 것.\n"
              "채팅으로 나눠도 되고, 거짓말해도 됨. 반려 후 10초는 자리에서 고민."),
    ("📨 제보", "채팅창 「📨 제보」 → 동료에게 진짜(내가 받은 힌트) 또는 가짜(직접 쓰기)를 보냄. 받는 사람은 받기/거절.\n"
              "받은 사람의 바로 다음 제안으로 정산:\n"
              "· 진짜 받고 채택 → 둘이 반반 +0.5 / +0.5\n"
              "· 가짜에 속아 반려 → 준 사람 +0.3\n"
              "· 가짜를 간파하고 채택 → 받은 사람 +2, 준 사람 -1 (추리력도 깎임)"),
    ("📄 시말서", "사장실 안에서 욕하면 그 말은 다 보이고, 바로 자리로 쫓겨남 + 1분 동안 어디서도 채팅 금지.\n"
                "사장실 밖에서 한 욕은 괜찮음."),
    ("😩 스트레스", "엉뚱한 제안 → 잔소리 +25 · 반려 +8 · 시말서 +20.\n"
                "70 넘으면 가끔, 100이면 무조건 15초 쓰러짐. 시간이 지나면 내려감."),
    ("🧠 추리력", "판마다 0~100점: 빨리 채택될수록 · 필수 조건에 가까울수록 · 힌트를 반영할수록 ↑,\n"
               "엉뚱한 제안·단어 나열·시말서는 ↓. 최근 10판 평균으로 장갑 색.\n"
               "캐릭터를 클릭하면 그 사람 장갑·추리력 카드 · 채팅창 🧠 버튼 = 내 카드"),
    ("⌨ 조작", "← → 걷기 · Shift/두 번 = 달리기 · ↑ 점프 · ↓ 노크/제안 · Esc 제안 취소 · F1 설명서\n"
             "(채팅 입력칸이 비었을 때) · 채팅창 최소화 = 캐릭터도 숨김"),
]
PHASE_TXT = {"intro": "🏢 곧 회의 시작", "announce": "📋 안건 발표", "exit": "✅ 결재 완료", "timeout": "⏰ 시간 초과",
             "end": "🏁 게임 끝"}


class App:
    def __init__(self):
        import tkinter as tk
        from tkinter import font as tkfont
        self.tk = tk
        self.cfg = read_json(os.path.join(HERE, "config.json"), {})
        self.st = read_json(SETTINGS, {})
        self.root = tk.Tk()
        self.root.report_callback_exception = lambda *a: log_error("tk", a)
        self.root.title(APP_NAME)
        try:
            from PIL import ImageTk
            self._icon = [ImageTk.PhotoImage(deskmod.chick_icon(sz), master=self.root) for sz in (64, 32, 16)]
            self.root.iconphoto(True, *self._icon)
        except Exception:
            pass
        self.root.configure(bg=BG)
        try:
            self.S = max(1.0, self.root.winfo_fpixels("1i") / 96)
        except Exception:
            self.S = 1.0
        fams = set(tkfont.families())
        self.FF = next((f for f in ("맑은 고딕", "Malgun Gothic", "Noto Sans CJK KR", "NanumGothic") if f in fams),
                       "TkDefaultFont")
        w, h = self.px(400), self.px(620)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        x, y = self.st.get("x", sw - w - self.px(24)), self.st.get("y", max(0, sh - h - self.px(70)))
        x, y = min(max(0, x), sw - 100), min(max(0, y), sh - 100)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(self.px(300), self.px(360))
        self.pinned = self.st.get("pin", True)
        self.root.attributes("-topmost", self.pinned)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        self.me = self.st.get("id") or uuid.uuid4().hex[:10]
        self.st["id"] = self.me
        self.net = self.host = None
        self.lobby, self.view, self.gid, self.last_seq = None, None, "", 0
        self.last_hi = self.last_hb = self.last_from_host = 0
        self.status = ("", SUB)
        self.room, self.mode, self.nick = "", "", ""
        self.desk = office.Office(self.root, on_click=self.desk_click)
        self.desk.anchor = self.desk_anchor
        self.desk.refocus = self.refocus
        self.desk.offer_cb = self.answer_offer
        if self.cfg.get("debug"):                           # 🔧 점검용 (이 PC config.json 에 "debug": true 일 때만)
            self.desk.diag_path = os.path.join(HERE, "diag.log")
            office.DIAG_ERR = os.path.join(HERE, "diag_error.log")
        self._desk_key = None
        self._ev_seen, self._think_t = 0, 0
        self._stop_job, self._rel = None, {}
        self.pmode = False                                 # 📝 제안 입력 중
        self.ncol = {}
        for d, k in ((-1, "Left"), (1, "Right")):
            self.root.bind_all(f"<KeyPress-{k}>", lambda e, d=d: self.key_walk(d, True, e))
            self.root.bind_all(f"<KeyRelease-{k}>", lambda e, d=d: self.key_walk(d, False, e))
        self.root.bind_all("<KeyPress-Up>", lambda e: self.key_jump())
        self.root.bind_all("<KeyPress-Down>", lambda e: self.key_down())
        self.root.bind_all("<Escape>", lambda e: self.set_pmode(False))
        self.root.bind_all("<F1>", lambda e: (self.open_help(), "break")[1])     # 📖 게임 설명서
        self.build_start()
        self.root.after(200, self.loop)

    def px(self, v):
        return int(v * self.S)

    def f(self, size, bold=False):
        return (self.FF, size, "bold" if bold else "normal")

    # ------------------------------------------------ Claude 키 (이 PC → S&B 마피아 → config.json)
    def api_key(self):
        k = self.st.get("claude_api_key")
        if k is not None and k != "":
            return boss_ai.clean_key(k), "이 PC"
        mk = read_json(os.path.join(MAFIA_DIR, "settings.json"), {}).get("claude_api_key")
        if mk and self.st.get("claude_api_key") is None:
            return boss_ai.clean_key(mk), "S&B 마피아"
        ck = self.cfg.get("claude_api_key")
        return (boss_ai.clean_key(ck), "config") if ck else ("", "")

    def model(self):
        return self.cfg.get("claude_model_big") or boss_ai.MODEL_BIG

    def ask_key(self):
        from tkinter import simpledialog
        k = simpledialog.askstring(
            "Claude API 키",
            "방장 PC에만 넣으면 사장님이 Claude(Sonnet)로 판정해요.\n"
            "비워 두면 S&B 마피아에 넣어 둔 키를 같이 써요.\n"
            "키는 이 PC 설정에만 저장되고, 게임 폴더를 공유해도 같이 가지 않아요.",
            initialvalue=self.st.get("claude_api_key", "") or "", show="*", parent=self.root)
        if k is None:
            return
        k = boss_ai.clean_key(k)
        if k:
            self.st["claude_api_key"] = k
        else:
            self.st.pop("claude_api_key", None)
        write_json(SETTINGS, self.st)
        key, _ = self.api_key()
        if key:
            self.test_key_ui(key)
        nick, room = self.e_nick.get(), self.e_room.get()
        self.build_start()
        self.e_nick.delete(0, "end")
        self.e_nick.insert(0, nick)
        self.e_room.delete(0, "end")
        self.e_room.insert(0, room)

    def test_key_ui(self, k):
        from tkinter import messagebox
        res = {}
        th = threading.Thread(target=lambda: res.__setitem__("v", boss_ai.test_key(k, self.model())), daemon=True)
        th.start()

        def wait():
            if th.is_alive():
                self.root.after(150, wait)
                return
            ok, msg = res.get("v", (False, "확인 실패"))
            (messagebox.showinfo if ok else messagebox.showwarning)("Claude 연결 확인", msg, parent=self.root)
        self.root.after(150, wait)

    # ------------------------------------------------ 시작 화면
    def clear(self):
        """화면 위젯만 지움 — 바탕화면 캐릭터·소품 창(Toplevel)은 건드리지 않음."""
        for w in self.root.winfo_children():
            if isinstance(w, self.tk.Toplevel):
                continue
            w.destroy()

    def btn(self, parent, text, cmd, color, state=True, small=False):
        fg = TXT if color in (SOFT, PANEL, BG) else "white"
        return self.tk.Button(parent, text=text, command=cmd, bg=color, fg=fg, activebackground=color,
                              activeforeground=fg, relief="flat", bd=0, cursor="hand2",
                              font=self.f(10 if small else 12, True), padx=self.px(10), pady=self.px(3 if small else 7),
                              state="normal" if state else "disabled", disabledforeground="#777")

    # ------------------------------------------------ 🧠 추리력 전적 (내 PC)
    def my_stats(self):
        if not hasattr(self, "_stats"):
            self._stats = read_json(STATS, {}) or {}
            for k, v in dict(games=0, scores=[], best=0, kings=0, accepts=0, follow=[0, 0], gids=[]).items():
                self._stats.setdefault(k, v)
        return self._stats

    def my_tier(self):
        return core.brain_tier(self.my_stats()["scores"])

    def my_rec(self):
        """방에 같이 보낼 내 추리력 요약 (다른 사람이 내 캐릭터를 눌렀을 때 보임)."""
        s = self.my_stats()
        f = s["follow"]
        return dict(g=s["games"], a=core.brain_avg(s["scores"]), b=s["best"], k=s["kings"], c=round(s["accepts"], 1),
                    f=(f[0] * 100 // f[1]) if f[1] else -1)

    def open_profile(self, nick, tier, rec=None, mine=False, boss=False):
        """🧠 장갑 · 추리력 카드 (마피아 프로필 카드처럼). 클릭하면 닫힘."""
        tk = self.tk
        old = getattr(self, "profwin", None)
        try:
            if old is not None and old.winfo_exists():
                old.destroy()
        except Exception:
            pass
        p = self.profwin = tk.Toplevel(self.root)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        names = dict([("white", "하얀 장갑 (배치 중)")] + [(t[0], t[1]) for t in core.BRAIN_TIERS])
        tier = tier if tier in names else "white"
        c = deskmod.TIER_RGB.get(tier, (180, 180, 190))
        col = "#%02x%02x%02x" % tuple(c[:3]) if not boss else BOSSC
        body = tk.Frame(p, bg=PANEL, highlightthickness=2, highlightbackground=col)
        body.pack(fill="both", expand=True)
        head = tk.Frame(body, bg=PANEL)
        head.pack(fill="x", padx=self.px(12), pady=(self.px(10), self.px(4)))
        if not boss:
            try:
                from PIL import ImageTk
                self._glove_ph = ImageTk.PhotoImage(deskmod.glove_img(tier, 40).resize((self.px(44), self.px(44))),
                                                    master=self.root)
                tk.Label(head, image=self._glove_ph, bg=PANEL).pack(side="left", padx=(0, self.px(10)))
            except Exception:
                pass
        nm = tk.Frame(head, bg=PANEL)
        nm.pack(side="left", fill="x")
        tk.Label(nm, text=nick + ("  · 나" if mine else ""), bg=PANEL, fg=TXT, font=self.f(13, True), anchor="w").pack(fill="x")
        tk.Label(nm, text="숨은 취향은 비밀" if boss else names[tier], bg=PANEL, fg=col, font=self.f(10, True),
                 anchor="w").pack(fill="x")
        lines = []
        if boss:
            lines = ["안건마다 꼭 원하는 것 2개 · 절대 싫은 것 1개가 있어요.", "반려될 때 받는 속마음 힌트로 추리해 보세요."]
        elif not rec:
            lines = ["추리력 기록이 아직 없어요 (상대가 옛 버전이면 안 보여요)."]
        elif not rec.get("g"):
            lines = ["🧠 아직 기록된 판이 없어요 — 3판 하면 장갑이 정해져요."]
        else:
            lines.append(f"🧠 추리력 평균 {rec.get('a', 0)}점 (최근 10판) · 최고 {rec.get('b', 0)}점")
            lines.append(f"🎮 {rec['g']}판 · 결재왕 {rec.get('k', 0)}번 · 채택 {rec.get('c', 0)}개")
            if rec.get("f", -1) >= 0:
                lines.append(f"🤫 힌트 반영률 {rec['f']}%")
            if mine:
                lines.append("➡ " + core.brain_next(self.my_stats()["scores"]))
        if not boss:
            lines.append("장갑: 하양(배치) → 빨강 → 노랑40 → 초록52 → 파랑64 → 보라74 → 별84")
        for i, ln in enumerate(lines):
            last = (not boss) and i == len(lines) - 1
            tk.Label(body, text=ln, bg=PANEL, fg=SUB if last else TXT, font=self.f(8 if last else 10), anchor="w",
                     justify="left", wraplength=self.px(270)).pack(fill="x", padx=self.px(14), pady=(self.px(4) if last else 0, 0))
        tk.Label(body, text="클릭하면 닫혀요", bg=PANEL, fg="#a0a6b4", font=self.f(8), anchor="e").pack(
            fill="x", padx=self.px(10), pady=(self.px(6), self.px(6)))
        p.update_idletasks()
        x = self.root.winfo_rootx() - p.winfo_reqwidth() - self.px(8)
        if x < 0:
            x = self.root.winfo_rootx() + self.root.winfo_width() + self.px(8)
        p.geometry(f"+{x}+{self.root.winfo_rooty() + self.px(120)}")
        p.bind("<Button-1>", lambda e: p.destroy())
        for w_ in p.winfo_children():
            w_.bind("<Button-1>", lambda e: p.destroy())
        p.after(10000, lambda: p.destroy() if p.winfo_exists() else None)

    def profile_of_id(self, pid):
        if pid == office.BOSS:
            return self.open_profile("사장님", None, boss=True)
        if pid == self.me:
            return self.open_profile(self.nick, self.my_tier()[0], self.my_rec(), mine=True)
        for mm in (self.lobby or {}).get("members", []):
            if mm["id"] == pid:
                return self.open_profile(mm["nick"], mm.get("tier"), mm.get("rec"))
        for q in (self.view or {}).get("players", []):
            if q["id"] == pid:
                return self.open_profile(q["n"], None, None)

    def brain_text(self):
        s = self.my_stats()
        if not s["games"]:
            return "🧠 추리력: 아직 기록 없음 — 3판 하면 장갑이 정해져요"
        key, name = self.my_tier()
        f = s["follow"]
        fl = f" · 힌트 반영 {f[0] * 100 // f[1]}%" if f[1] else ""
        return (f"🧠 추리력 평균 {core.brain_avg(s['scores'])} (최고 {s['best']}) · {name}\n"
                f"{s['games']}판 · 결재왕 {s['kings']}번{fl} · {core.brain_next(s['scores'])}")

    def record_result(self, gid, v):
        """판이 끝나면 내 추리력을 내 PC 에 기록하고 결과를 보여 줌."""
        s = self.my_stats()
        b = v.get("brain")
        if not gid or gid in s["gids"] or not isinstance(b, dict):
            return
        s["gids"] = (s["gids"] + [gid])[-50:]
        if b.get("score") is None:
            write_json(STATS, s)
            self.add_line("priv", "🧠 이번 판은 제안을 안 해서 추리력이 기록되지 않았어요.")
            return
        before = self.my_tier()
        me = next((p for p in v.get("players", []) if p["id"] == self.me), {})
        s["games"] += 1
        s["scores"] = (s["scores"] + [b["score"]])[-30:]
        s["best"] = max(s["best"], b["score"])
        s["kings"] += v.get("win") == self.me
        s["accepts"] += me.get("sc", 0)
        f = b.get("follow") or [0, 0]
        s["follow"] = [s["follow"][0] + f[0], s["follow"][1] + f[1]]
        write_json(STATS, s)
        after = self.my_tier()
        per = " · ".join(f"{x['t']} {x['sc']}" for x in b.get("per", []))
        fl = f" · 힌트 반영 {f[0]}/{f[1]}" if f[1] else ""
        self.add_line("priv", f"🧠 내 추리력 {b['score']}점 ({per}){fl}")
        self.add_line("priv", "   " + self.brain_text().replace("\n", "\n   "))
        if after[0] != before[0]:
            keys = ["white"] + [t[0] for t in core.BRAIN_TIERS]
            up = keys.index(after[0]) > keys.index(before[0])
            self.add_line("priv", ("🎉 장갑 승급! " if up else "장갑 변경: ") + f"{before[1]} → {after[1]}")
            if up:
                self.root.after(4500, lambda: (self.desk.say(self.me, f"🎉 {after[1]}!"), self.desk.fx(self.me, "dance", 4)))
        if self.host:
            self.host.members[self.me]["tier"] = after[0]
            self.host.last_lobby = 0
        self.last_hi = 0

    def build_start(self):
        tk = self.tk
        self.clear()
        self.txt = None
        fr = tk.Frame(self.root, bg=BG)
        fr.pack(fill="both", expand=True, padx=self.px(28), pady=self.px(22))
        try:
            from PIL import ImageTk
            self._logo = ImageTk.PhotoImage(deskmod.chick_icon(self.px(64)), master=self.root)
            tk.Label(fr, image=self._logo, bg=BG).pack(pady=(self.px(10), self.px(6)))
        except Exception:
            pass
        tk.Label(fr, text=APP_NAME, bg=BG, fg=TXT, font=self.f(20, True)).pack()
        tk.Label(fr, text="우리끼리 쓰는 작은 채팅방  ·  F1 설명서", bg=BG, fg=SUB, font=self.f(10)).pack(pady=(0, self.px(18)))

        def field(label, val):
            tk.Label(fr, text=label, bg=BG, fg=SUB, font=self.f(10), anchor="w").pack(fill="x")
            e = tk.Entry(fr, font=self.f(13), bg=PANEL, fg=TXT, insertbackground=TXT, relief="flat",
                         highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
            e.insert(0, val)
            e.pack(fill="x", ipady=self.px(5), pady=(self.px(2), self.px(10)))
            return e
        self.e_nick = field("닉네임", self.st.get("nick", ""))
        self.e_room = field("방 코드 (참가할 때 입력 / 만들 때 비워두면 자동 생성)", self.st.get("room", ""))
        online = bool(self.cfg.get("url") and self.cfg.get("key"))
        self.btn(fr, "방 만들기 (내가 방장)", lambda: self.enter("host"), ACCENT, state=online).pack(fill="x", pady=self.px(3))
        self.btn(fr, "참가하기", lambda: self.enter("join"), SOFT, state=online).pack(fill="x", pady=self.px(3))
        self.btn(fr, "혼자 연습", lambda: self.enter("solo"), SOFT).pack(fill="x", pady=self.px(3))
        if not online:
            tk.Label(fr, text="config.json 에 서버 정보가 없어 온라인은 꺼져 있어요.", bg=BG, fg=RED,
                     font=self.f(9)).pack(pady=self.px(6))
        key, src = self.api_key()
        llm = (f"🤖 사장님 판정: Claude 켜짐 ({src} 키 …{key[-4:]})  ·  클릭해서 변경" if key
               else "🤖 사장님 판정: 키워드  ·  클릭해서 Claude API 키 넣기 (방장만 필요)")
        lk = tk.Label(fr, text=llm, bg=BG, fg=GOLD if key else SUB, font=self.f(9), cursor="hand2")
        lk.pack(side="bottom", pady=(self.px(4), 0))
        bl = tk.Label(fr, text=self.brain_text(), bg=BG, fg=TXT, font=self.f(10), justify="center", cursor="hand2")
        bl.pack(side="bottom", pady=(0, self.px(8)))
        bl.bind("<Button-1>", lambda e: self.open_profile(self.nick or self.e_nick.get() or "나", self.my_tier()[0],
                                                          self.my_rec(), mine=True))
        lk.bind("<Button-1>", lambda e: self.ask_key())
        upd = os.environ.get("SNB_UPDATED")
        tk.Label(fr, text=(f"🌟 새 버전으로 업데이트됨 (v{BUILD})" if upd else f"v{VERSION} · 빌드 {BUILD}"),
                 bg=BG, fg=GOLD if upd else "#555b6e", font=self.f(9 if upd else 8)).pack(side="bottom")
        self.e_nick.focus_set()
        self.e_nick.bind("<Return>", lambda e: self.e_room.focus_set())

    def enter(self, mode):
        nick = self.e_nick.get().strip()[:10]
        if not nick:
            self.e_nick.configure(highlightbackground=RED)
            return
        room = "".join(ch for ch in self.e_room.get().strip().upper() if ch.isalnum())[:12]
        if mode == "join" and not room:
            self.e_room.configure(highlightbackground=RED)
            return
        if mode == "host" and not room:
            room = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(5))
        self.st.update(nick=nick, room=room if mode != "solo" else self.st.get("room", ""))
        write_json(SETTINGS, self.st)
        self.nick, self.mode = nick, mode
        self.room = room if mode != "solo" else "연습"
        self.net = Solo() if mode == "solo" else Net(self.cfg["url"], self.cfg["key"], room)
        key, _ = self.api_key()
        self.host = Host(self.me, nick, self.net, key, self.model()) if mode != "join" else None
        if self.host:
            self.host.members[self.me]["tier"] = self.my_tier()[0]
            self.host.members[self.me]["rec"] = self.my_rec()
        self.lobby, self.view, self.gid, self.last_seq = None, None, "", 0
        self.last_from_host = time.time()
        self.status = ("연결 중…", GOLD) if mode != "solo" else ("혼자 연습", SUB)
        self.build_game()

    # ------------------------------------------------ 게임 화면
    def build_game(self):
        tk = self.tk
        self.clear()
        top = tk.Frame(self.root, bg=PANEL)
        top.pack(fill="x")
        self.l_room = tk.Label(top, text="", bg=PANEL, fg=TXT, font=self.f(12, True), anchor="w", cursor="hand2")
        self.l_room.pack(side="left", padx=self.px(10), pady=self.px(7))
        self.l_room.bind("<Button-1>", lambda e: self.copy_room())
        tk.Button(top, text="✕", command=self.leave, bg=PANEL, fg=SUB, relief="flat", bd=0, font=self.f(11, True),
                  cursor="hand2", activebackground=PANEL).pack(side="right", padx=(0, self.px(8)))
        tk.Button(top, text="🧠", command=lambda: self.profile_of_id(self.me), bg=PANEL, fg=SUB, relief="flat", bd=0,
                  font=self.f(10), cursor="hand2", activebackground=PANEL).pack(side="right", padx=self.px(2))
        tk.Button(top, text="?", command=self.open_help, bg=PANEL, fg=SUB, relief="flat", bd=0, font=self.f(11, True),
                  cursor="hand2", activebackground=PANEL).pack(side="right", padx=self.px(2))
        self.b_pin = tk.Button(top, text="📌" if self.pinned else "📍", command=self.toggle_pin, bg=PANEL, fg=SUB,
                               relief="flat", bd=0, font=self.f(10), cursor="hand2", activebackground=PANEL)
        self.b_pin.pack(side="right", padx=self.px(4))
        self.l_status = tk.Label(top, text="", bg=PANEL, fg=SUB, font=self.f(9), anchor="e")
        self.l_status.pack(side="right", padx=self.px(6))
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x")
        # 안건 · 남은 시간 · 기회 · 내 상태
        info = tk.Frame(self.root, bg=BG)
        info.pack(fill="x", padx=self.px(12), pady=(self.px(8), self.px(4)))
        row = tk.Frame(info, bg=BG)
        row.pack(fill="x")
        self.l_title = tk.Label(row, text="대기실", bg=BG, fg=TXT, font=self.f(14, True), anchor="w")
        self.l_title.pack(side="left")
        self.l_timer = tk.Label(row, text="", bg=BG, fg=ACCENT, font=self.f(14, True))
        self.l_timer.pack(side="right")
        row2 = tk.Frame(info, bg=BG)
        row2.pack(fill="x", pady=(self.px(2), 0))
        self.l_state = tk.Label(row2, text="", bg=BG, fg=SUB, font=self.f(10), anchor="w")
        self.l_state.pack(side="left")
        self.l_tries = tk.Label(row2, text="", bg=BG, fg=GOLD, font=self.f(12, True))
        self.l_tries.pack(side="right")
        self.l_stress = tk.Label(info, text="", bg=BG, fg=SUB, font=self.f(9), anchor="w")
        self.l_stress.pack(fill="x")
        self.l_score = tk.Label(info, text="", bg=BG, fg=TXT, font=self.f(10), anchor="w", justify="left",
                                wraplength=self.px(370))
        self.l_score.pack(fill="x", pady=(self.px(4), 0))
        self.bar = tk.Frame(info, bg=BG)                     # 시작 · 대기실로 버튼 자리
        self.bar.pack(fill="x")
        self._bar_key = None
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x", pady=(self.px(4), 0))
        # 조작 줄
        ctl = tk.Frame(self.root, bg=BG)
        ctl.pack(side="bottom", fill="x", padx=self.px(8), pady=(0, self.px(8)))
        for t, d in (("◀", -1), ("▶", 1)):
            b = tk.Button(ctl, text=t, bg=SOFT, fg=TXT, relief="flat", bd=0, font=self.f(11, True), width=3,
                          cursor="hand2", activebackground=SOFT)
            b.pack(side="left", padx=(0, self.px(4)))
            b.bind("<ButtonPress-1>", lambda e, d=d: self.desk.walk(d))
            b.bind("<ButtonRelease-1>", lambda e: self.desk.stop())
        tk.Button(ctl, text="⤒", command=self.desk.jump, bg=SOFT, fg=TXT, relief="flat", bd=0, font=self.f(11, True),
                  width=3, cursor="hand2", activebackground=SOFT).pack(side="left")
        self.b_prop = self.btn(ctl, "📝 제안하기 (↓)", lambda: self.set_pmode(True), GOLD, small=True)
        self.b_prop.pack(side="right")
        self.b_tip = self.btn(ctl, "📨 제보", self.open_tip, SOFT, small=True)
        self.b_tip.pack(side="right", padx=(0, self.px(6)))
        self.offerbar = tk.Frame(self.root, bg="#fff6dc")      # 📨 받은 제보 수락/거절 줄
        self._offer_key = None
        # 입력 줄
        ent = tk.Frame(self.root, bg=BG)
        ent.pack(side="bottom", fill="x", padx=self.px(8), pady=(self.px(6), self.px(6)))
        self.l_mode = tk.Label(ent, text="💬", bg=BG, fg=SUB, font=self.f(11, True))
        self.l_mode.pack(side="left", padx=(0, self.px(4)))
        self.e_chat = tk.Entry(ent, font=self.f(12), bg=PANEL, fg=TXT, insertbackground=TXT, relief="flat",
                               highlightthickness=1, highlightbackground=LINE, highlightcolor=ACCENT)
        self.e_chat.pack(side="left", fill="x", expand=True, ipady=self.px(5))
        self.e_chat.bind("<Return>", lambda e: self.send_chat())
        # 채팅
        box = self.box = tk.Frame(self.root, bg=PANEL)
        box.pack(fill="both", expand=True, padx=self.px(8), pady=(self.px(6), 0))
        sb = tk.Scrollbar(box)
        sb.pack(side="right", fill="y")
        self.txt = tk.Text(box, bg=PANEL, fg=TXT, font=self.f(10), relief="flat", wrap="word", state="disabled",
                           yscrollcommand=sb.set, padx=self.px(8), pady=self.px(6), spacing1=self.px(2),
                           spacing3=self.px(2), cursor="arrow")
        self.txt.pack(fill="both", expand=True)
        sb.config(command=self.txt.yview)
        self.txt.tag_configure("sys", foreground=SUB, font=self.f(9))
        self.txt.tag_configure("priv", foreground=GOLD, font=self.f(9, True))
        self.txt.tag_configure("hint", foreground=HINTC, background="#f1ebff", font=self.f(10, True),
                               lmargin1=self.px(4), lmargin2=self.px(4))
        self.txt.tag_configure("boss_n", foreground=BOSSC, font=self.f(10, True))
        self.txt.tag_configure("boss", foreground=BOSSC)
        self.txt.tag_configure("me_n", foreground=ACCENT, font=self.f(10, True))
        for i, c in enumerate(NAME_COLORS):
            self.txt.tag_configure(f"n{i}", foreground=c, font=self.f(10, True))
        self.e_chat.focus_set()

    def open_help(self):
        """📖 F1 — 간단 설명서 (한 번 더 누르면 닫힘)."""
        tk = self.tk
        old = getattr(self, "helpwin", None)
        try:
            if old is not None and old.winfo_exists():
                old.destroy()
                self.helpwin = None
                return
        except Exception:
            pass
        w = self.helpwin = tk.Toplevel(self.root)
        w.title("설명서")
        w.configure(bg=PANEL)
        w.attributes("-topmost", True)
        w.resizable(False, True)
        W, H = self.px(380), self.px(470)
        x = max(0, self.root.winfo_rootx() - W - self.px(8))
        w.geometry(f"{W}x{H}+{x}+{self.root.winfo_rooty()}")
        head = tk.Frame(w, bg=PANEL)
        head.pack(fill="x", padx=self.px(14), pady=(self.px(10), self.px(4)))
        tk.Label(head, text="📖 사장님 설득하기", bg=PANEL, fg=TXT, font=self.f(13, True)).pack(side="left")
        tk.Label(head, text="F1 / Esc 닫기", bg=PANEL, fg=SUB, font=self.f(8)).pack(side="right")
        t = tk.Text(w, bg=PANEL, fg=TXT, font=self.f(9), relief="flat", wrap="word", padx=self.px(14),
                    pady=self.px(4), spacing1=self.px(1), spacing3=self.px(3), cursor="arrow")
        t.pack(fill="both", expand=True)
        t.tag_configure("h", font=self.f(10, True), foreground=ACCENT, spacing1=self.px(6))
        for title, body in HELP:
            t.insert("end", title + "\n", "h")
            t.insert("end", body + "\n")
        t.configure(state="disabled")
        w.bind("<Escape>", lambda e: w.destroy())
        w.bind("<F1>", lambda e: (w.destroy(), "break")[1])

    # ------------------------------------------------ 📨 제보
    def set_offer_bar(self, o):
        key = o and o["id"]
        if key == self._offer_key:
            return
        self._offer_key = key
        for w in self.offerbar.winfo_children():
            w.destroy()
        if not o:
            self.offerbar.pack_forget()
            return
        tk = self.tk
        self.offerbar.pack(fill="x", padx=self.px(8), pady=(self.px(4), 0), before=self.box)
        tk.Label(self.offerbar, text=f"📨 {o['n']}님이 제보를 주려 해요 (진짜일까 가짜일까?)", bg="#fff6dc", fg=TXT,
                 font=self.f(10, True)).pack(side="left", padx=self.px(8), pady=self.px(5))
        self.btn(self.offerbar, "거절", lambda: self.answer_offer(o["id"], False), RED, small=True).pack(
            side="right", padx=(self.px(4), self.px(6)))
        self.btn(self.offerbar, "받기", lambda: self.answer_offer(o["id"], True), "#3c9a5f", small=True).pack(side="right")

    def answer_offer(self, tid, ok):
        self.do_act("tipans", tid=tid, ok=bool(ok))
        self.desk.offer = None
        self.set_offer_bar(None)

    def open_tip(self):
        """📨 제보하기 — 누구에게 · 진짜(내가 받은 힌트) / 가짜(직접 쓰기)."""
        tk = self.tk
        v = self.view or {}
        if v.get("phase") != "open":
            self.add_line("priv", "📨 제보는 안건 진행 중에만 줄 수 있어요.")
            return
        others = [p for p in v.get("players", []) if p["id"] != self.me]
        if not others:
            self.add_line("priv", "📨 제보할 동료가 없어요. (혼자 연습)")
            return
        ag = (v.get("ag") or {}).get("id")
        hints = [h for h in ((v.get("me") or {}).get("hints") or []) if h.get("ag") == ag]
        old = getattr(self, "tipwin", None)
        try:
            if old is not None and old.winfo_exists():
                old.destroy()
        except Exception:
            pass
        w = self.tipwin = tk.Toplevel(self.root)
        w.title("제보")
        w.configure(bg=PANEL)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        pad = dict(padx=self.px(14), anchor="w")
        tk.Label(w, text="📨 제보하기", bg=PANEL, fg=TXT, font=self.f(13, True)).pack(pady=(self.px(10), self.px(2)), **pad)
        tk.Label(w, text="진짜로 받고 바로 결재 → 둘이 반반 · 가짜에 속아 반려 → 내가 +0.3\n"
                         "가짜를 간파하고 결재 → 상대 +2, 나 -1 (추리력도 깎임)",
                 bg=PANEL, fg=SUB, font=self.f(8), justify="left").pack(**pad)
        tk.Label(w, text="누구에게", bg=PANEL, fg=TXT, font=self.f(10, True)).pack(pady=(self.px(8), 0), **pad)
        to = tk.StringVar(value=others[0]["id"])
        for p in others:
            tk.Radiobutton(w, text=p["n"], variable=to, value=p["id"], bg=PANEL, font=self.f(10),
                           activebackground=PANEL).pack(padx=self.px(20), anchor="w")
        tk.Label(w, text="무엇을", bg=PANEL, fg=TXT, font=self.f(10, True)).pack(pady=(self.px(8), 0), **pad)
        mode = tk.StringVar(value="real" if hints else "fake")
        real_rb = tk.Radiobutton(w, text="✅ 진짜 — 내가 받은 사장님 속마음", variable=mode, value="real", bg=PANEL,
                                 font=self.f(10), activebackground=PANEL, state="normal" if hints else "disabled")
        real_rb.pack(padx=self.px(20), anchor="w")
        lb = tk.Listbox(w, height=min(4, max(1, len(hints))), font=self.f(9), activestyle="none", exportselection=False,
                        width=46)
        for h in hints:
            lb.insert("end", h["text"][:60] + ("…" if len(h["text"]) > 60 else ""))
        if hints:
            lb.selection_set(0)
            lb.pack(padx=self.px(34), anchor="w", pady=(0, self.px(4)))
        else:
            tk.Label(w, text="(이번 안건에서 받은 힌트가 아직 없어요 — 반려되면 생겨요)", bg=PANEL, fg=SUB,
                     font=self.f(8)).pack(padx=self.px(34), anchor="w")
        tk.Radiobutton(w, text="🤥 가짜 — 직접 쓰기", variable=mode, value="fake", bg=PANEL, font=self.f(10),
                       activebackground=PANEL).pack(padx=self.px(20), anchor="w")
        fe = tk.Entry(w, font=self.f(10), bg=BG, relief="flat", highlightthickness=1, highlightbackground=LINE, width=44)
        fe.pack(padx=self.px(34), anchor="w", ipady=self.px(3))
        fe.bind("<FocusIn>", lambda e: mode.set("fake"))
        if not hints:
            fe.focus_set()

        def send():
            if mode.get() == "real":
                sel = lb.curselection()
                if not sel:
                    return
                self.do_act("tip", to=to.get(), real=True, pick=int(sel[0]))
            else:
                txt = fe.get().strip()
                if len(txt) < 2:
                    fe.configure(highlightbackground=RED)
                    return
                self.do_act("tip", to=to.get(), real=False, pick=txt)
            w.destroy()
        row = tk.Frame(w, bg=PANEL)
        row.pack(fill="x", padx=self.px(14), pady=(self.px(10), self.px(12)))
        self.btn(row, "보내기", send, ACCENT, small=True).pack(side="right")
        self.btn(row, "닫기", w.destroy, SOFT, small=True).pack(side="right", padx=self.px(6))
        w.bind("<Escape>", lambda e: w.destroy())
        w.update_idletasks()
        x = max(0, self.root.winfo_rootx() - w.winfo_reqwidth() - self.px(8))
        w.geometry(f"+{x}+{self.root.winfo_rooty() + self.px(60)}")

    def toggle_pin(self):
        self.pinned = not self.pinned
        self.st["pin"] = self.pinned
        write_json(SETTINGS, self.st)
        self.root.attributes("-topmost", self.pinned)
        self.b_pin.configure(text="📌" if self.pinned else "📍")

    def copy_room(self):
        if self.mode == "solo":
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.room)
        self.status = ("방 코드 복사됨", ACCENT)

    # ------------------------------------------------ 채팅
    def add_line(self, kind, text, name="", mine=False):
        if not self.txt:
            return
        t = self.txt
        at_bottom = t.yview()[1] > 0.98
        t.configure(state="normal")
        if kind in ("say", "boss") and name:
            tag = "boss_n" if kind == "boss" else ("me_n" if mine else self.ncol.get(name, "n0"))
            t.insert("end", f"{name}  ", tag)
            t.insert("end", text + "\n", "boss" if kind == "boss" else ())
        else:
            t.insert("end", text + "\n", kind if kind in ("sys", "priv", "hint") else ())
        if int(t.index("end-1c").split(".")[0]) > 600:
            t.delete("1.0", "100.0")
        t.configure(state="disabled")
        if at_bottom or mine or kind in ("hint", "priv"):
            t.see("end")

    def send_chat(self):
        text = self.e_chat.get().strip()
        if not text:
            self.set_pmode(False)
            return
        if self.pmode:
            if not self.desk.near_boss():
                self.add_line("priv", "사장님 책상 앞에서만 제안할 수 있어요. ◀ 왼쪽으로 걸어가세요.")
                return
            self.e_chat.delete(0, "end")
            self.set_pmode(False)
            self.do_act("propose", text)
            return
        self.e_chat.delete(0, "end")
        if self.view:
            self.do_act("say", text)
        else:
            self.net.send(dict(t="lchat", id=self.me, nick=self.nick, x=text[:500]))
            self.add_line("say", text[:500], self.nick, True)
            self.desk.say(self.me, text[:500])

    def do_act(self, kind, text=None, **extra):
        inside = self.desk.inside() if kind == "say" else None
        if self.host:
            self.host.act(self.me, kind, text, inside, extra)
        else:
            self.net.send(dict(t="act", id=self.me, k=kind, text=text, inside=inside, **extra))

    def can_propose(self):
        v = self.view or {}
        me = v.get("me") or {}
        return (v.get("phase") == "open" and me and me.get("lock", 0) <= 0 and me.get("used", 0) < me.get("max", 5)
                and not me.get("q") and me.get("inside") and me.get("faint", 0) <= 0 and self.desk.near_boss())

    def can_knock(self):
        v = self.view or {}
        me = v.get("me") or {}
        return bool(v.get("phase") == "open" and me and not me.get("inside") and me.get("faint", 0) <= 0
                    and self.desk.at_door())

    def set_pmode(self, on):
        if on and not self.can_propose():
            v = self.view or {}
            me = v.get("me") or {}
            if v.get("phase") == "open" and me and not me.get("inside"):
                self.add_line("priv", "🚪 사장실 문 앞에서 ↓ 키로 노크하고 들어가세요.")
            elif v.get("phase") == "open" and not self.desk.near_boss():
                self.add_line("priv", "사장님 책상 앞까지 걸어가야 제안할 수 있어요 (◀ 왼쪽).")
            return
        self.pmode = bool(on)
        if not hasattr(self, "l_mode") or not self.l_mode.winfo_exists():
            return
        self.l_mode.configure(text="📝 사장님께:" if on else "💬", fg=GOLD if on else SUB)
        self.e_chat.configure(highlightbackground=GOLD if on else LINE, highlightcolor=GOLD if on else ACCENT,
                              highlightthickness=2 if on else 1)
        if on:
            self.e_chat.focus_set()

    # ------------------------------------------------ 키
    def chat_ready(self):
        return self.txt is not None and self.e_chat.winfo_exists()

    def can_move_key(self):
        if not self.chat_ready():
            return True
        return not self.e_chat.get() and not ime_busy()

    def key_walk(self, d, press, e=None):
        if not self.net:
            return
        if press:
            if not self.can_move_key():
                return
            if self._stop_job:
                self.root.after_cancel(self._stop_job)
                self._stop_job = None
            run = bool(e is not None and e.state & 0x1) or time.time() - self._rel.get(d, 0) < 0.3
            self.desk.walk(d, run)
            return "break"
        self._rel[d] = time.time()
        if self._stop_job:
            self.root.after_cancel(self._stop_job)
        self._stop_job = self.root.after(60, self._key_stop)

    def _key_stop(self):
        self._stop_job = None
        self.desk.stop()

    def key_jump(self):
        if self.net and self.can_move_key():
            self.desk.jump()
            return "break"

    def key_down(self):
        if self.net and self.can_move_key() and not self.pmode:
            if self.can_knock():
                self.do_act("knock")                       # 🚪 똑똑
            else:
                self.set_pmode(True)
            return "break"

    def desk_click(self, pid):
        """바탕화면 캐릭터 클릭 → 그 사람 장갑 · 추리력 카드 (내 캐릭터면 채팅창도 앞으로)."""
        if pid == self.me:
            try:
                self.root.deiconify()
                self.root.lift()
                self.e_chat.focus_set()
            except Exception:
                pass
        self.profile_of_id(pid)

    def refocus(self):
        try:
            if self.root.focus_get() is None and self.chat_ready():
                pass
        except Exception:
            pass

    def desk_anchor(self):
        try:
            return (self.root.winfo_rootx() - deskmod.MON["x"] + self.root.winfo_width() / 2) / deskmod.SC["v"]
        except Exception:
            return self.desk.W / 2

    # ------------------------------------------------ 루프
    def loop(self):
        try:
            self.step()
        except Exception:
            log_error("step")
        self.root.after(150, self.loop)

    def step(self):
        try:                                               # 채팅창 최소화 → 캐릭터·책상·문·화면 연출 전부 숨김
            off = self.root.state() in ("iconic", "withdrawn")
            self.desk.props_off = self.desk.muted = off
        except Exception:
            pass
        if not self.net:
            return
        now = time.time()
        while True:
            try:
                kind, m = self.net.q.get_nowait()
            except queue.Empty:
                break
            if kind == "open":
                self.status = ("연결됨", SUB)
            elif kind == "error":
                self.status = (f"연결 문제: {m}"[:36], RED)
            elif kind == "msg":
                self.on_msg(m, now)
        if now - self.last_hb > 20:
            self.last_hb = now
            self.net.heartbeat()
        if self.host:
            while self.host.notices:
                self.add_line("priv", self.host.notices.pop(0))
            self.lobby, v = self.host.tick(now)
            if v is not None:
                self.set_view(self.host.gid, v, now)
            elif self.view is not None:
                self.view, self.gid = None, ""
        else:
            if now - self.last_hi > 2:
                self.last_hi = now
                self.net.send(dict(t="hi", id=self.me, nick=self.nick, ver=VERSION, build=BUILD, tier=self.my_tier()[0],
                                   rec=self.my_rec()))
            if self.lobby and now - self.last_from_host > 10:
                self.status = ("방장 연결이 끊긴 것 같아요…", RED)
            elif not self.lobby and now - self.last_from_host > 8 and self.net.ready:
                self.status = ("이 방 코드에 방장이 없어요.", RED)
        self.sync_desk(now)
        ins = self.desk.inside()
        if getattr(self, "_was_in", False) and not ins and ((self.view or {}).get("me") or {}).get("inside"):
            self.do_act("out")                             # 사장실에서 걸어 나옴 → 다시 들어가려면 노크
        self._was_in = ins
        ps = self.desk.take_pos(now)
        if ps:
            self.net.send(dict(t="pos", ps=ps))
        self.redraw(now)

    def on_msg(self, m, now):
        t = m.get("t")
        if t == "pos":
            self.desk.on_pos(m.get("ps"))
            return
        if t == "lchat":
            if not self.view:
                self.add_line("say", str(m.get("x", ""))[:500], str(m.get("nick", "?"))[:10])
                self.desk.say(m.get("id"), str(m.get("x", ""))[:500])
            return
        if self.host:
            self.host.handle(m)
            return
        if t == "lobby":
            if self.lobby and m.get("host") != self.lobby.get("host") and now - self.last_from_host < 6:
                return
            self.lobby, self.last_from_host = m, now
            if m.get("build") is not None and m.get("build") != BUILD and not getattr(self, "_warned", False):
                self._warned = True
                self.add_line("priv", f"🚨 방장과 버전이 달라요 (방장 v{m.get('build')} / 나 v{BUILD}). 껐다 켜면 최신으로 맞춰져요.")
            if self.status[1] == RED:
                self.status = ("연결됨", SUB)
            if not m.get("started") and self.view is not None:
                self.view, self.gid = None, ""
                self.add_line("sys", "— 대기실로 돌아왔어요 —")
        elif t == "full" and m.get("to") == self.me and not getattr(self, "_full_told", False):
            self._full_told = True
            self.add_line("priv", "이미 게임이 시작된 방이에요. 다음 판에 들어갈 수 있어요." if m.get("why") == "started"
                          else f"방이 꽉 찼어요 (최대 {core.MAX_PLAYERS}명).")
        elif t == "view":
            to, gid = m.get("to"), m.get("gid")
            if to == self.me:
                self.personal = gid
            elif to != "*" or getattr(self, "personal", None) == gid:
                return
            self.last_from_host = now
            self.set_view(gid, m.get("v"), now)

    def set_view(self, gid, v, now):
        if not isinstance(v, dict):
            return
        if gid != self.gid:
            self.gid, self.last_seq = gid, 0
            if self.txt:
                self.txt.configure(state="normal")
                self.txt.delete("1.0", "end")
                self.txt.configure(state="disabled")
            self._ev_seen = max([e["id"] for e in v.get("ev", [])] + [0])
            self.desk.hidden.clear()
        first = self.last_seq == 0
        self.view = v
        tgt = now + float(v.get("rf", 0))
        key = (gid, v.get("phase"), v.get("ai"))
        if key != getattr(self, "_t_key", None) or abs(tgt - getattr(self, "_t_end", 0)) > 1.5:
            self._t_key, self._t_end = key, tgt
        self.ncol = {p["n"]: f"n{i % len(NAME_COLORS)}" for i, p in enumerate(v.get("players", []))}
        for c in v.get("chat", []):
            if c["s"] <= self.last_seq:
                continue
            self.last_seq = c["s"]
            self.add_line(c["k"], c["x"], c.get("n", ""), c.get("w") == self.me)
            if not first and c.get("w") and c["k"] in ("say", "boss"):
                self.desk.say(c["w"], c["x"])
        for e in v.get("ev", []):
            if e["id"] <= self._ev_seen:
                continue
            self._ev_seen = e["id"]
            if not first:
                self.effect(e, v)
        if v.get("phase") == "end" and v.get("brain") is not None:
            self.record_result(gid, v)
        if v.get("phase") not in ("exit", "timeout"):
            self.desk.hidden.clear()
        if v.get("phase") != "open":
            self.desk.entering.clear()
        me = v.get("me") or {}
        offers = me.get("offers") or []
        o = offers[0] if offers else None
        self.desk.offer = dict(id=o["id"], name=o["n"]) if o else None
        self.set_offer_bar(o)
        if self.pmode and (v.get("phase") != "open" or me.get("lock", 0) > 0 or me.get("q")):
            self.set_pmode(False)

    def effect(self, e, v):
        k, pid = e["k"], e.get("p")
        name = next((p["n"] for p in v.get("players", []) if p["id"] == pid), "")
        d = self.desk
        if k == "announce":
            d.banner(f"📋 안건 {e.get('n', '')}", e.get("title", ""), (255, 236, 170, 255), dim=0.35)
        elif k == "accept":
            d.fx(office.BOSS, "jump", 1.4)
            d.fx(pid, "dance", 2.0)
            d.banner("✅ 결재 완료", f"{name}님 제안 채택!", (140, 230, 150, 255), dim=0.35)
        elif k == "reject":
            d.fx(pid, "flat", 1.6)
        elif k == "score":                                 # 점수 실시간 — 머리 위로 떠오름
            dlt = float(e.get("d", 0))
            txt = (f"+{dlt:g}" if dlt > 0 else f"{dlt:g}") + ("!" if abs(dlt) >= 2 else "")
            why = e.get("why")
            if why == "lie_caught":
                txt = "거짓 " + txt
            elif why == "lie_win" and pid != self.me:
                txt = f"+{dlt:g}"                             # 남에겐 이유 없이 숫자만
            col = (70, 160, 100, 255) if dlt > 0 else (214, 70, 70, 255)
            if abs(dlt) >= 2:
                col = (226, 150, 20, 255)
            d.pop(pid, txt, col)
        elif k == "enter":
            d.entering.add(pid)                            # 🚪 문 열고 사장님 앞까지 걸어 들어감
        elif k == "knock":
            d.fx(pid, "jump", 0.35)
        elif k == "deny":
            d.fx(pid, "surprise", 1.0)
        elif k == "nag":
            d.fx(office.BOSS, "surprise", 1.4)
            d.fx(pid, "flat", 2.2)
        elif k == "faint":
            d.say(pid, "😵 꼬르륵… (스트레스)")             # 작게 말풍선으로만
        elif k == "swear":
            d.fx(pid, "surprise", 1.6)
            d.fx(office.BOSS, "jump", 0.8)
        elif k == "dup":
            d.fx(pid, "surprise", 1.2)
        elif k == "timeout":
            d.banner("⏰ 시간 초과", "다들 생각 좀 하고 와", (255, 190, 150, 255), dim=0.35)
        elif k == "end":
            d.banner("🏆 결재왕", name or "이번 판은 승자 없음", (255, 214, 90, 255), dim=0.4)
            if pid:
                d.fx(pid, "dance", 4.0)

    # ------------------------------------------------ 바탕화면 동기화
    def sync_desk(self, now):
        v, lb = self.view, self.lobby
        rows, sims = [], {self.me}
        if self.host:
            sims.add(office.BOSS)
        boss_sub = ""
        tiers = {m["id"]: m.get("tier") for m in (lb or {}).get("members", [])}
        tiers[self.me] = self.my_tier()[0]
        force, seats, fainted = {office.BOSS: "boss"}, [], set()
        if v:
            ph = v["phase"]
            for p in v["players"]:
                sub = f"✅{p['sc']:g}" if p["sc"] else ""
                if p.get("faint"):
                    sub = "😵 기절"
                elif p.get("mute"):
                    sub = "📄 시말서"
                elif p.get("lock"):
                    sub = "🤔 고민 중"
                elif p.get("q"):
                    sub = "🚶 줄"
                rows.append(dict(id=p["id"], n=p["n"], ch=p.get("ch"), ai=False, alive=True, sub=sub,
                                 tier=tiers.get(p["id"])))
                seats.append(p["id"])
                if p.get("faint"):
                    fainted.add(p["id"])                   # 쓰러지면 그 자리에 그대로
                elif ph in ("intro", "announce", "end") or p.get("lock"):
                    force[p["id"]] = "seat"
            if ph in ("exit", "timeout"):
                force[office.BOSS] = "door"
                if ph == "exit" and v.get("acc"):
                    force[v["acc"]] = "door"
            if v.get("boss", {}).get("think"):
                boss_sub = "🤔"
                if now - self._think_t > 0.45:              # 생각하는 동안 "음…" 점 깜빡임
                    self._think_t = now
                    n = int(now / 0.45) % 3 + 1
                    self.desk.say(office.BOSS, "음" + "." * n)
            elif self.can_propose():
                boss_sub = "↓ 제안"
            elif self.can_knock():
                boss_sub = "🚪 ↓ 노크"
        elif lb:
            rows = [dict(id=m["id"], n=m["nick"], ch=m.get("ch"), ai=False, alive=True, tier=tiers.get(m["id"]),
                         sub="방장" if m["id"] == lb.get("host") else "") for m in lb.get("members", [])]
            seats = [r["id"] for r in rows]
        rows.append(dict(id=office.BOSS, n="사장님", ch=office.BOSS_CH, ai=False, alive=True, sub=boss_sub))
        # 문으로 나간 캐릭터 숨기기
        d = self.desk
        door = d.lay.get("door")
        if v and v["phase"] in ("exit", "timeout") and door is not None:
            for pid, k in force.items():
                a = d.avs.get(pid)
                if k == "door" and a and abs(a.x - door) < 3:
                    d.hidden.add(pid)
        d.door_open = bool(v and v["phase"] in ("exit", "timeout"))
        d.force, d.seats, d.fainted = force, seats, fainted
        d.can_enter = (not v) or bool((v.get("me") or {}).get("inside"))
        d.hl = office.BOSS if self.can_propose() else None
        key = json.dumps([rows, sorted(sims)], sort_keys=True)
        if key != self._desk_key:
            self._desk_key = key
            d.sync(rows, self.me, sims)

    # ------------------------------------------------ 윗부분 글자
    def redraw(self, now):
        if not self.txt:
            return
        v, lb = self.view, self.lobby
        rtxt = "🐣 혼자 연습" if self.mode == "solo" else f"🐣 방 {self.room}"
        self.l_room.configure(text=rtxt)
        self.l_status.configure(text=self.status[0], fg=self.status[1])
        if not v:
            mem = (lb or {}).get("members", [])
            self.l_title.configure(text="대기실")
            self.l_timer.configure(text="")
            self.l_tries.configure(text="")
            self.l_stress.configure(text="")
            names = " · ".join(m["nick"] for m in mem) or self.nick
            self.l_score.configure(text=f"👥 {len(mem) or 1}명: {names}")
            if self.host:
                llm = "Claude 판정" if self.host.api_key else "키워드 판정 (Claude 키 없음)"
                self.l_state.configure(text=f"방 코드를 동료에게 알려 주세요 · {llm}" if self.mode != "solo"
                                       else f"혼자 연습 · {llm}")
            else:
                self.l_state.configure(text="방장이 시작하기를 기다리는 중…")
            self.set_bar("start" if self.host else None)
            return
        ph = v["phase"]
        ag = v.get("ag")
        remain = max(0, getattr(self, "_t_end", now) - now)
        if ph == "open" and ag:
            self.l_title.configure(text=f"📋 {ag['title']}  ({v['ai'] + 1}/{v['na']})")
            m, s = divmod(int(remain + 0.99), 60)
            self.l_timer.configure(text=f"{m}:{s:02d}", fg=RED if remain < 30 else ACCENT)
        else:
            t = PHASE_TXT.get(ph, "")
            if ag and ph in ("announce", "exit", "timeout"):
                t = f"{t} · {ag['title']}"
            self.l_title.configure(text=t)
            self.l_timer.configure(text="")
        me = v.get("me")
        if me:
            self.l_tries.configure(text="●" * (me["max"] - me["used"]) + "○" * me["used"] if ph == "open" else "")
            if ph != "open":
                st = {"intro": "자리에 앉아 회의를 기다려요", "announce": "사장님 말씀 듣는 중…",
                      "exit": "다음 안건 준비 중…", "timeout": "다음 안건 준비 중…", "end": "수고하셨습니다!"}.get(ph, "")
            elif me["lock"] > 0:
                st = f"🤔 자리에서 고민 중… {int(me['lock']) + 1}초"
            elif me["q"] == 1:
                st = "🗣 사장님이 듣는 중…"
            elif me["q"] > 1:
                st = f"🚶 줄 서는 중 (앞에 {me['q'] - 1}명)"
            elif me["used"] >= me["max"]:
                st = "기회를 다 썼어요 — 채팅으로 힌트를 나눠 보세요"
            elif me.get("faint", 0) > 0:
                st = f"😵 쓰러져 있어요… {int(me['faint']) + 1}초"
            elif not me.get("inside"):
                st = "🚪 사장실 문 앞에서 ↓ 노크!" if self.desk.at_door() else "◀ 사장실 문 앞으로 걸어가세요"
            elif self.desk.near_boss():
                st = "⬇ ↓ 키를 눌러 제안하세요!"
            else:
                st = "◀ 왼쪽 사장님 책상 앞으로 걸어가세요"
            if me.get("mute", 0) > 0:
                st = f"📄 시말서 {int(me['mute']) + 1}초 (채팅 금지) · " + st
            self.l_state.configure(text=st)
            sv = me.get("stress", 0)
            bar = "▰" * round(sv / 10) + "▱" * (10 - round(sv / 10))
            self.l_stress.configure(text=f"스트레스 {bar} {sv}", fg=RED if sv >= 70 else (GOLD if sv >= 40 else SUB))
        else:
            self.l_tries.configure(text="")
            self.l_state.configure(text="👀 구경 중")
            self.l_stress.configure(text="")
        ps = sorted(v["players"], key=lambda p: -p["sc"])
        self.l_score.configure(text="🏅 " + "   ".join(f"{p['n']} {p['sc']:g}" for p in ps))
        self.b_tip.configure(state="normal" if (ph == "open" and me and len(v["players"]) > 1) else "disabled")
        kn = self.can_knock()
        self.b_prop.configure(state="normal" if (self.can_propose() or kn) else "disabled",
                              text="🚪 노크 (↓)" if kn else "📝 제안하기 (↓)",
                              command=(lambda: self.do_act("knock")) if kn else (lambda: self.set_pmode(True)))
        self.set_bar("lobby" if (self.host and ph == "end") else None)

    def set_bar(self, kind):
        if kind == self._bar_key:
            return
        self._bar_key = kind
        for w in self.bar.winfo_children():
            w.destroy()
        if kind == "start":
            self.btn(self.bar, "▶ 게임 시작", self.host_start, ACCENT, small=True).pack(fill="x", pady=(self.px(6), 0))
        elif kind == "lobby":
            self.btn(self.bar, "↩ 대기실로", self.host_lobby, SOFT, small=True).pack(fill="x", pady=(self.px(6), 0))

    def host_start(self):
        if self.host and self.host.start():
            self.desk.hidden.clear()

    def host_lobby(self):
        if self.host:
            self.host.back_to_lobby()
            self.view, self.gid = None, ""
            self.add_line("sys", "— 대기실로 돌아왔어요 —")

    # ------------------------------------------------ 나가기
    def save_pos(self):
        try:
            self.st.update(x=self.root.winfo_x(), y=self.root.winfo_y())
            write_json(SETTINGS, self.st)
        except Exception:
            pass

    def leave(self):
        if self.net:
            self.net.send(dict(t="bye", id=self.me))
            self.net.close()
        self.net = self.host = None
        self.view = self.lobby = None
        self.gid = ""
        self.pmode = False
        self.desk.clear()
        self._desk_key = None
        self.save_pos()
        self.build_start()

    def quit(self):
        try:
            self.leave()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def ime_busy():
    """한글 조합 중인가 (Windows)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        u, imm, vp = ctypes.windll.user32, ctypes.windll.imm32, ctypes.c_void_p
        u.GetFocus.restype = vp
        imm.ImmGetContext.restype, imm.ImmGetContext.argtypes = vp, [vp]
        imm.ImmGetCompositionStringW.argtypes = [vp, ctypes.c_uint32, vp, ctypes.c_uint32]
        imm.ImmReleaseContext.argtypes = [vp, vp]
        h = u.GetFocus()
        c = imm.ImmGetContext(h)
        if not c:
            return False
        n = imm.ImmGetCompositionStringW(c, 0x8, None, 0)
        imm.ImmReleaseContext(h, c)
        return n > 0
    except Exception:
        return False


def dpi_aware():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


if __name__ == "__main__":
    dpi_aware()
    App().run()
