# -*- coding: utf-8 -*-
"""S&B 사장님 설득하기 — 사무실 무대.

desk.py(마피아와 같은 바탕화면 엔진) 의 Desk 를 상속해 무대를 사무실로 바꾼다.
    [ 사장님 책상 ]   [ 문 ]   [ 사원 책상 · 사원 책상 · … ]
     왼쪽 끝          가운데         오른쪽
- 캐릭터가 혼자 돌아다니지 않음 (사람이 움직일 때만)
- force: 강제로 보내는 자리 (pid → "seat" / "boss" / "door" / "front"). 그동안 키 조작 잠김
- hidden: 문으로 나가서 안 보이는 캐릭터
- 앉기: 책상 그림이 캐릭터 앞에 겹쳐 하반신을 가림 (스프라이트는 '서있기' 그대로)
- 사장실: 문 왼쪽이 사장실. 밖에서는 노크(↓)해서 허락받아야 문을 지나갈 수 있음 (can_enter)
- 쓰러짐: fainted 에 있는 캐릭터는 옆으로 누운 자세 + 제자리
"""
import math
import time

from PIL import Image

import desk as D
from desk import SIZE, GAP, SC, INK, px, smooth, font, Win

BOSS = "boss"
BOSS_CH = "쿠리만주"

WOOD = (196, 150, 104, 255)
WOOD_DK = (150, 108, 70, 255)
BOSS_WOOD = (128, 82, 52, 255)
BOSS_WOOD_DK = (92, 56, 34, 255)
DOOR = (226, 214, 196, 255)
DOOR_DK = (60, 44, 36, 255)


# ---------------------------------------------------------------- 소품 그림
SIT = 0.08          # 앉으면 몸이 내려앉는 비율 (캐릭터 키 대비)
DESK_H = 0.26       # 책상 높이 (캐릭터 키 대비) — 얼굴(입까지 약 62%)은 가리지 않게: SIT + DESK_H ≤ 0.34


def desk_img(boss=False):
    """사원 책상 (앞에서 본 모습, 낮게 — 다리만 가림)."""
    w, h = SIZE * 1.15, SIZE * DESK_H

    def dr(g, k):
        g.rounded_rectangle((0, 0, w * k - 1, 6 * k), 2.5 * k, fill=INK)
        g.rounded_rectangle((2 * k, 1.6 * k, w * k - 3 * k, 4.6 * k), 1.5 * k, fill=WOOD)
        g.rectangle((5 * k, 5 * k, w * k - 6 * k, h * k - 1), fill=INK)
        g.rectangle((7 * k, 5 * k, w * k - 8 * k, h * k - 1), fill=WOOD_DK)
        dw = w * 0.34
        g.rounded_rectangle(((w - dw - 11) * k, 7.5 * k, (w - 11) * k, (h - 2) * k), 1.5 * k, outline=INK,
                            width=int(1.4 * k))
    return smooth(w, h, dr)


def boss_desk_img():
    """사장님 책상: 짙은 원목 + 금테 + 초록 갓 스탠드 + 서류 + 앞판 명패. 낮게 (얼굴은 안 가림).
    그림 맨 위 TOP 만큼은 상판 위로 솟은 스탠드·서류 자리."""
    TOP = 10
    w, h = SIZE * 1.9, SIZE * (DESK_H + 0.04)
    H = h + TOP
    gold = (214, 172, 72, 255)

    def dr(g, k):
        lx = w - 14                                            # 스탠드 (오른쪽 끝)
        g.line([(lx * k, 4 * k), (lx * k, (TOP + 1) * k)], fill=INK, width=int(2 * k))
        g.chord(((lx - 8) * k, -2 * k, (lx + 8) * k, 9 * k), 180, 360, fill=(58, 140, 92, 255), outline=INK,
                width=int(1.4 * k))
        for i in range(3):                                     # 서류 더미 (왼쪽 끝)
            y0 = TOP - 5 - i * 2
            g.rectangle(((4 + i) * k, y0 * k, (20 + i) * k, (y0 + 5) * k), fill=(250, 248, 240, 255),
                        outline=(150, 140, 130, 255), width=int(1 * k))
        g.rounded_rectangle((0, TOP * k, w * k - 1, (TOP + 7) * k), 3 * k, fill=INK)          # 상판
        g.rounded_rectangle((2 * k, (TOP + 1.8) * k, w * k - 3 * k, (TOP + 5) * k), 2 * k, fill=BOSS_WOOD)
        g.rectangle((4 * k, (TOP + 6) * k, w * k - 5 * k, H * k - 1), fill=INK)               # 앞판
        g.rectangle((6 * k, (TOP + 6) * k, w * k - 7 * k, H * k - 1), fill=BOSS_WOOD_DK)
        g.line([(8 * k, (TOP + 8.5) * k), (w * k - 9 * k, (TOP + 8.5) * k)], fill=gold, width=int(1.2 * k))
        g.rounded_rectangle(((w / 2 - 15) * k, (TOP + 10) * k, (w / 2 + 15) * k, (H - 1.5) * k), 2 * k, fill=gold,
                            outline=INK, width=int(1.1 * k))                         # 명패 (앞판)
    im = smooth(w, H, dr)
    from PIL import ImageDraw
    ImageDraw.Draw(im).text((im.width / 2, px((TOP + 10 + H - 1.5) / 2)), "사 장", font=font(6 * SC["v"]), fill=INK,
                            anchor="mm")
    return im


def dr_shift(g, k, dr):
    """그림을 아래로 10 만큼 내려 그림 (스탠드 갓이 위로 삐져나오게)."""
    class G:
        def __getattr__(_, name):
            fn = getattr(g, name)

            def call(xy, *a, **kw):
                return fn(_sh(xy, k), *a, **kw)
            return call
    G.line = lambda _, xy, **kw: g.line(_sh(xy, k), **kw)
    dr(G(), k)


def _sh(xy, k):
    off = 10 * k
    if isinstance(xy, (list, tuple)) and xy and isinstance(xy[0], (list, tuple)):
        return [(x, y + off) for x, y in xy]
    x0, y0, x1, y1 = xy
    return (x0, y0 + off, x1, y1 + off)


def chair_img():
    """사장님 의자: 높은 등받이 가죽 의자 (캐릭터 뒤)."""
    w, h = SIZE * 1.05, SIZE * 1.25
    leather, dark = (120, 40, 44, 255), (84, 24, 28, 255)

    def dr(g, k):
        g.rounded_rectangle((0, 0, w * k - 1, h * k - 1), 16 * k, fill=INK)
        g.rounded_rectangle((3 * k, 3 * k, w * k - 4 * k, h * k - 4 * k), 14 * k, fill=leather)
        g.rounded_rectangle((9 * k, 9 * k, w * k - 10 * k, h * k * .72), 10 * k, fill=dark)
        for i in range(2):                                    # 단추 (체스터필드)
            for j in range(3):
                cx, cy = (w * (.3 + .2 * j)) * k, (h * (.22 + .2 * i)) * k
                g.ellipse((cx - 2 * k, cy - 2 * k, cx + 2 * k, cy + 2 * k), fill=(200, 160, 90, 255))
    return smooth(w, h, dr)


def door_img(t=0.0):
    """문. t: 0 닫힘 ~ 1 활짝 (문짝이 왼쪽 경첩을 축으로 안쪽으로 젖혀지며 좁아짐)."""
    w, h = SIZE * 1.0, SIZE * 1.55
    t = max(0.0, min(1.0, t))

    def dr(g, k):
        g.rectangle((0, 0, w * k - 1, h * k - 1), fill=INK)
        g.rectangle((3 * k, 3 * k, w * k - 4 * k, h * k - 1), fill=DOOR_DK)     # 문 안쪽 (어두운 사장실)
        if t > 0:                                                               # 안쪽 바닥 빛
            g.polygon([(3 * k, h * k - 1), ((w - 4) * k, h * k - 1), ((w - 4) * k, (h - 6) * k), (3 * k, (h - 3) * k)],
                      fill=(110, 84, 66, 255))
        pw = (w - 7) * (1 - 0.86 * t)                                           # 문짝 폭 (원근)
        skew = 6 * t                                                            # 젖혀질수록 위아래가 기울어 보임
        x0, x1 = 3, 3 + pw
        g.polygon([(x0 * k, 3 * k), (x1 * k, (3 + skew) * k), (x1 * k, (h - skew * .6) * k), (x0 * k, h * k - 1)],
                  fill=DOOR, outline=INK)
        if pw > 18:                                                             # 패널 두 칸 + 손잡이
            for y0, y1 in ((10, h * .45), (h * .52, h - 8)):
                g.rounded_rectangle(((x0 + 6) * k, (y0 + skew * .5) * k, (x1 - 6) * k, (y1 - skew * .3) * k), 3 * k,
                                    outline=(180, 160, 136, 255), width=int(1.8 * k))
            g.ellipse(((x1 - 7) * k, (h * .5 - 3) * k, (x1 - 1) * k, (h * .5 + 3) * k), fill=(214, 168, 60, 255),
                      outline=INK, width=int(1.2 * k))
    return smooth(w, h, dr)


def sign_img(text):
    """문 위 작은 표지판."""
    f = font(9 * SC["v"])
    tw = f.getlength(text) / SC["v"]
    w, h = tw + 14, 16

    def dr(g, k):
        g.rounded_rectangle((0, 0, w * k - 1, h * k - 1), 4 * k, fill=INK)
        g.rounded_rectangle((1.6 * k, 1.6 * k, w * k - 2.6 * k, h * k - 2.6 * k), 3 * k, fill=(120, 190, 120, 255))
    im = smooth(w, h, dr)
    from PIL import ImageDraw
    ImageDraw.Draw(im).text((im.width / 2, im.height / 2), text, font=f, fill=(255, 255, 255, 255), anchor="mm")
    return im


def pop_img(text, color):
    """머리 위로 떠오르는 점수 (+0.5 / +2! / -1)."""
    f = font(15 * SC["v"])
    tw = f.getlength(text) / SC["v"]
    w, h = tw + 20, 26

    def dr(g, k):
        g.rounded_rectangle((0, 0, w * k - 1, h * k - 1), 12 * k, fill=INK)
        g.rounded_rectangle((2 * k, 2 * k, w * k - 3 * k, h * k - 3 * k), 10 * k, fill=color)
    im = smooth(w, h, dr)
    from PIL import ImageDraw
    ImageDraw.Draw(im).text((im.width / 2, im.height / 2), text, font=f, fill=(255, 255, 255, 255), anchor="mm")
    return im


def offer_img(name):
    """📨 제보 받기 팝업 — 왼쪽 반 [수락] · 오른쪽 반 [거절]."""
    f, fb = font(10 * SC["v"], bold=False), font(10.5 * SC["v"])
    title = f"{name}님이 제보를 주려 해요"
    tw = f.getlength(title) / SC["v"]
    w, h = max(tw + 24, 150), 52

    def dr(g, k):
        g.rounded_rectangle((0, 0, w * k - 1, h * k - 1), 9 * k, fill=INK)
        g.rounded_rectangle((2 * k, 2 * k, w * k - 3 * k, h * k - 3 * k), 7.5 * k, fill=(255, 252, 238, 255))
        g.rounded_rectangle((8 * k, 26 * k, (w / 2 - 4) * k, (h - 7) * k), 5 * k, fill=(70, 160, 100, 255))
        g.rounded_rectangle(((w / 2 + 4) * k, 26 * k, (w - 8) * k, (h - 7) * k), 5 * k, fill=(200, 90, 90, 255))
    im = smooth(w, h, dr)
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    d.text((im.width / 2, px(14)), title, font=f, fill=INK, anchor="mm")
    d.text((px((8 + w / 2 - 4) / 2), px((26 + h - 7) / 2)), "받기", font=fb, fill=(255, 255, 255, 255), anchor="mm")
    d.text((px((w / 2 + 4 + w - 8) / 2), px((26 + h - 7) / 2)), "거절", font=fb, fill=(255, 255, 255, 255), anchor="mm")
    return im


# ---------------------------------------------------------------- 무대
class Office(D.Desk):
    def __init__(self, root, on_click=None):
        self.force, self.hidden, self.seats = {}, set(), []
        self.fainted = set()                                   # 😵 쓰러진 캐릭터
        self.can_enter = False                                 # 내가 사장실에 들어갈 수 있나 (노크 허락)
        self.door_open = False
        self.door_t = 0.0                                       # 문 열림 정도 (0~1, 부드럽게)
        self.entering = set()                                   # 🚪 "들어와" 듣고 걸어 들어가는 중
        self.pops = []                                          # 머리 위 점수 [{pid, text, color, t0, n}]
        self._pop_n = 0
        self.offer = None                                       # 📨 받은 제보 {id, name} → 내 머리 위 수락/거절
        self.offer_cb = None
        self.props_off = False                                  # 채팅창을 최소화하면 캐릭터·책상·문 전부 숨김
        self.lay = {}
        self._top_seen = 0.0
        super().__init__(root, on_click)
        self.reach = SIZE * 1.6

    # ------------------------------------------------ 배치
    def compute_zone(self):
        seats = [p for p in self.seats if p in self.avs] or [p for p in self.avs if p != BOSS]
        n = max(3, len(seats))
        # 자연 폭(논리 px): 사장님 구역 · 문 · 사원 자리
        boss_w = SIZE * 1.9 + GAP * 2.3                           # 사장실: 책상 + 제안 자리 + 줄 설 자리
        door_w = SIZE * 1.9
        seat_w = n * GAP * 1.2
        nat = boss_w + door_w + seat_w + SIZE * 0.3
        zw = min(self.W - 8, nat)
        k = zw / nat
        want = self.anchor() if self.anchor else self.W / 2
        self.zc = want if self.zc is None else self.zc + (want - self.zc) * 0.08
        x0 = min(max(0.0, self.zc - zw / 2), self.W - zw)
        self.zone = (x0, x0 + zw, x0, x0 + zw)
        lay = dict(boss=x0 + SIZE * 0.95 * k, door=x0 + (boss_w + door_w / 2) * k)
        lay["front"] = lay["boss"] + GAP * 1.25 * k
        s0 = x0 + (boss_w + door_w + GAP * 0.6) * k
        lay["seat"] = {p: s0 + i * GAP * 1.2 * k for i, p in enumerate(seats)}
        self.lay = lay
        for a in self.avs.values():
            a.grave_x = a.jail_x = None

    def spot(self, pid, key):
        if key == "seat":
            return self.lay.get("seat", {}).get(pid)
        return self.lay.get(key)

    def targets(self):
        out = {}
        force = dict(self.force)
        for pid in self.entering:
            force.setdefault(pid, "front")
        for pid, key in force.items():
            x = self.spot(pid, key)
            if x is not None and pid in self.avs:
                out[pid] = x
        return out

    def near_boss(self, pid=None):
        """제안할 수 있는 거리인가 (사장님 책상 앞)."""
        a = self.avs.get(pid or self.me)
        if not a or not self.lay or pid in self.hidden:
            return False
        return self.lay["boss"] + SIZE * 0.5 < a.x < min(self.lay["front"] + self.reach, self.lay["door"] - SIZE * 0.3)

    def inside(self, pid=None):
        """사장실 안(문 왼쪽)에 있나."""
        a = self.avs.get(pid or self.me)
        return bool(a and self.lay and a.x < self.lay["door"])

    def at_door(self, pid=None):
        """문 바로 바깥 (노크할 수 있는 자리)."""
        a = self.avs.get(pid or self.me)
        if not a or not self.lay:
            return False
        return self.lay["door"] <= a.x < self.lay["door"] + SIZE * 1.3

    # ------------------------------------------------ 조작
    def walk(self, d, run=False):
        if self.me in self.force or self.me in self.fainted or self.me in self.entering:                               # 고민 중 · 강제 이동 중엔 못 움직임
            return
        super().walk(d, run)

    def jump(self):
        if self.me in self.force or self.me in self.fainted:
            return
        super().jump()

    # ------------------------------------------------ 그리기
    def frame(self, now=None):
        now = now or time.time()
        for a in self.avs.values():                             # 혼자 돌아다니지 않음
            a.rest_until = now + 60
            if a.sim and not a.manual and a.state == "walk" and a.id not in self.force:
                a.state, a.t = "idle", 60
        for pid in self.fainted:                                # 쓰러진 캐릭터: 제자리
            a = self.avs.get(pid)
            if a:
                a.manual, a.fx, a.fx_until = 0, "faint", now + 1
        for pid in list(self.entering):                         # 문 지나 사장님 앞까지 들어왔으면 끝
            a = self.avs.get(pid)
            if not a or (self.lay and abs(a.x - self.lay["front"]) < 3):
                self.entering.discard(pid)
        if D.WIN and not self.cur:
            fg = _foreground()
            if fg != getattr(self, "_fg", None) or getattr(self, "_restack_soon", False) or now - self.last_top > 5:
                self._fg, self._restack_soon = fg, False         # 다른 창이 앞으로 올 때만 (깜빡임 방지)
                self.restack()
            self.last_top = now                                 # Desk 기본 올리기는 끔
        super().frame(now)
        self.door_gate()
        self.draw_props(now)
        self.draw_pops(now)

    def seated(self, a):
        """책상 자리에 가만히 있으면 앉은 자세 (사장님은 사장 책상, 사원은 자기 책상).
        네트워크 위치가 살짝 흔들려도 앉았다 섰다 하지 않게: 자리 근처(6px)면 앉음, 그 밖으로 나가야 일어남."""
        if not self.lay or a.id in self.fainted or a.id in self.hidden or a.y > 0 or (a.sim and a.manual):
            return False
        if a.fx and time.time() < a.fx_until:
            return False
        x = self.lay["boss"] if a.id == BOSS else self.lay.get("seat", {}).get(a.id)
        if x is None:
            return False
        was = getattr(a, "_sit", False)
        a._sit = abs(a.x - x) < (6 if was else 2.5)
        return a._sit

    def body_image(self, a):
        key, make, dy = super().body_image(a)
        if a.die_t is None and self.seated(a):
            def sit(make=make):
                im = make()
                cut = int(im.height * SIT)                      # 살짝만 내려앉음 (책상이 다리를 가림)
                return im.crop((0, 0, im.width, im.height - cut))
            return ("sit",) + tuple(key), sit, dy
        return key, make, dy

    # ------------------------------------------------ 점수 · 제보 팝업
    def pop(self, pid, text, color=(70, 160, 100, 255)):
        self._pop_n += 1
        self.pops.append(dict(pid=pid, text=text, color=color, t0=time.time(), n=self._pop_n))

    def _head_top(self, a):
        """캐릭터 이름표(말풍선 포함) 위쪽 y (화면 px)."""
        v = self.views.get(a.id)
        S = SC["v"]
        top = (self.ground - a.y - SIZE) * S
        if v and v["label"].pos:
            top = min(top, v["label"].pos[1] - D.MON["y"])
        return top

    def draw_pops(self, now):
        S = SC["v"]
        live = set()
        off = getattr(self, "muted", False) or self.props_off
        for p_ in list(self.pops):
            t = now - p_["t0"]
            a = self.avs.get(p_["pid"])
            if t > 2.6 or not a or off or a.id in self.hidden:
                if t > 2.6 or not a:
                    self.pops.remove(p_)
                continue
            k = f"pop{p_['n']}"
            live.add(k)
            new = k not in self.extra
            w = self._xwin(k)
            w.image(("pop", p_["text"]), lambda p_=p_: pop_img(p_["text"], p_["color"]))
            if new:
                w.raise_top()
            pw, ph = w.size
            rise = min(1.0, t / 0.5) * 18 + t * 10
            w.place(a.x * S - pw / 2, self._head_top(a) - ph - px(4) - rise * S)
            w.set_alpha(255 if t < 1.9 else max(0, 255 * (2.6 - t) / 0.7))
        for k in [k for k in self.extra if k.startswith("pop") and k not in live]:
            self._xhide(k)
        # 📨 내 머리 위 제보 팝업
        a = self.avs.get(self.me)
        if self.offer and a and not off:
            new = "offer" not in self.extra
            w = self._xwin("offer", click=False)
            w.image(("offer", self.offer["id"]), lambda: offer_img(self.offer["name"]))
            if new:
                w.bind("<Button-1>", self._offer_click)
                w.raise_top()
            ow, oh = w.size
            bob = math.sin(now * 3) * 2
            w.place(min(max(0, a.x * S - ow / 2), self.WP - ow), self._head_top(a) - oh - px(6) + bob)
        else:
            self._xhide("offer")

    def _offer_click(self, e):
        w = self.extra.get("offer")
        if not self.offer or not w:
            return
        accept = e.x < w.size[0] / 2
        if self.offer_cb:
            self.offer_cb(self.offer["id"], accept)
        self.offer = None

    def door_gate(self):
        """🚪 허락 없이 문을 지나 사장실로 들어가지 못하게 (내 캐릭터만 — 남의 캐릭터는 그 사람 PC 가 막음)."""
        a = self.avs.get(self.me)
        if not a or not self.lay or self.me in self.force or self.me in self.entering:
            return
        if self.can_enter and a.manual < 0:                     # 허락받고 내가 직접 걸어 들어가는 중
            return
        door = self.lay["door"]
        edge = door + SIZE * 0.45
        if door - SIZE * 0.2 < a.x < edge:                       # 문 앞에서 멈춤 — 옆 사람에게 밀려서 들어가지도 않게
            a.x = edge

    def draw(self, a, now):
        super().draw(a, now)
        v = self.views.get(a.id)
        if v:
            al = 0 if (a.id in self.hidden or self.props_off) else 255
            for w in v.values():
                w.set_alpha(al)

    def _xwin(self, key, click=True):
        """소품 창 — 누가 창을 없앴으면(파괴됨) 새로 만듦."""
        w = self.extra.get(key)
        if w is not None and hasattr(w, "win"):
            try:
                alive = bool(w.win.winfo_exists())
            except Exception:
                alive = False
            if not alive:
                self.extra.pop(key, None)
                if key == "door":
                    self._restack_soon = True
        return super()._xwin(key, click)

    def raise_avatars(self):
        self.restack()

    def restack(self):
        """맨 위로 다시 쌓기 (아래 → 위): 문 · 표지판 · 의자 → 캐릭터 → 책상.
        다른 '항상 위' 창(메신저 등)이 위로 올라와도 1.5초마다 우리 소품이 다시 보이게."""
        for k in ("door", "sign", "chair"):
            if k in self.extra:
                self.extra[k].raise_top()
        for v in self.views.values():
            for w in v.values():
                w.raise_top()
        self.raise_desks()
        for k, w in list(self.extra.items()):
            if k == "offer" or k.startswith("pop"):
                w.raise_top()

    def raise_desks(self):
        for k, w in self.extra.items():
            if k.startswith("desk"):
                w.raise_top()

    def draw_props(self, now):
        if getattr(self, "muted", False) or self.props_off or not self.lay or not self.avs:   # 시작 화면엔 소품 없음
            for k in [k for k in self.extra if k.startswith(("desk", "door", "sign", "chair"))]:
                self._xhide(k)
            return
        S = SC["v"]
        g = self.ground * S
        # 문 (캐릭터 뒤)
        door = self.lay["door"]
        near = any(av.id not in self.hidden and (
            abs(av.x - door) < SIZE * 0.3 or                     # 문간에 서 있음 (노크 자리는 바깥이라 안 열림)
            (abs(av.x - door) < SIZE * 0.95 and (av.id in self.force or av.id in self.entering or
                                                 (av.id == self.me and self.can_enter and av.manual))))
            for av in self.avs.values())
        want = 1.0 if (self.door_open or near) else 0.0
        self.door_t += max(-0.09, min(0.12, want - self.door_t))              # 열 땐 조금 빨리, 닫을 땐 천천히
        dt_ = round(self.door_t * 10) / 10
        new_door = "door" not in self.extra
        w = self._xwin("door")
        w.image(("door", dt_), lambda: door_img(dt_))
        if new_door:
            self._restack_soon = True
        dw, dh = w.size
        w.place(self.lay["door"] * S - dw / 2, g - dh)
        s = self._xwin("sign")
        s.image("sign", lambda: sign_img("사장실"))
        sw, sh = s.size
        s.place(self.lay["door"] * S - sw / 2, g - dh - sh - px(2))
        # 책상 (캐릭터 앞 — 하반신을 가려 앉은 것처럼)
        live = {"desk_boss"}
        c = self._xwin("chair")                                 # 의자 (캐릭터 뒤)
        if c.key is None:
            c.image("chair", chair_img)
            self._restack_soon = True
        cw_, ch_ = c.size
        c.place(self.lay["boss"] * S - cw_ / 2, g - ch_ + px(2))
        w = self._xwin("desk_boss")
        new = w.key is None
        w.image("boss2", boss_desk_img)
        bw, bh = w.size
        w.place((self.lay["boss"] + SIZE * 0.1) * S - bw / 2, g - bh + px(2))
        if new:
            w.raise_top()
        for pid, x in self.lay.get("seat", {}).items():
            k = f"desk_{pid}"
            live.add(k)
            w = self._xwin(k)
            new = w.key is None
            w.image("staff", lambda: desk_img(False))
            ww, wh = w.size
            w.place((x - SIZE * 0.1) * S - ww / 2, g - wh + px(2))
            if new:
                w.raise_top()
        for k in [k for k in self.extra if k.startswith("desk") and k not in live]:
            self._xhide(k)

    def diag(self, now):
        """config.json 의 debug 가 켜진 PC 에서만: 5초마다 소품 창 상태를 게임 폴더 diag.log 에 남김."""
        if not getattr(self, "diag_path", None) or now - getattr(self, "_diag_t", 0) < 5:
            return
        self._diag_t = now
        try:
            vis = None
            if D.WIN:
                try:
                    u = D.LayeredWin.api()[2]
                    vis = lambda w: bool(u.IsWindowVisible(w.hwnd)) if hasattr(w, "hwnd") else None
                except Exception:
                    vis = None
            rows = [f"[{time.strftime('%H:%M:%S')}] W={self.W:.0f} ground={self.ground:.0f} SC={SC['v']} MON={dict(D.MON)} "
                    f"muted={getattr(self, 'muted', None)} off={self.props_off} cur={bool(self.cur)} lay="
                    + str({k: (round(v) if isinstance(v, (int, float)) else {p: round(x) for p, x in v.items()})
                           for k, v in self.lay.items()})]
            for k, w in sorted(self.extra.items()):
                rows.append(f"   {k}: key={w.key} pos={w.pos} size={w.size} alpha={w.alpha} vis={vis(w) if vis else '-'}")
            for pid, a in self.avs.items():
                rows.append(f"   av {a.nick}: x={a.x:.0f} state={a.state} fx={a.fx}")
            with open(self.diag_path, "a", encoding="utf-8") as f:
                f.write("\n".join(rows) + "\n")
        except Exception:
            _log_once()

    def loop(self):
        """Desk.loop 과 같되, 오류를 %APPDATA%\\SnBBoss\\error.log 에 남김 (창 없이 켜면 안 보이니까)."""
        try:
            self.frame()
        except Exception:
            _log_once()
        try:
            self.diag(time.time())
        except Exception:
            pass
        self.root.after(1000 // D.FPS, self.loop)

    def clear(self):
        super().clear()
        for k in list(self.extra):
            self._xhide(k)
        self.force, self.hidden, self.fainted, self.entering = {}, set(), set(), set()


# ---------------------------------------------------------------- 😵 쓰러짐 자세 (desk.Avatar.pose 에 덧붙임)
_pose = D.Avatar.pose


def _pose_faint(self):
    if self.fx == "faint" and time.time() < self.fx_until:
        fr = "놀람" if "놀람" in self.imgs else "서있기"
        return fr, self.face > 0, 1, 1, (90 if self.face > 0 else -90), -2 + math.sin(self.tick / 6) * 1.5
    return _pose(self)


D.Avatar.pose = _pose_faint


_logged = set()


def _log_once():
    import os, traceback
    tb = traceback.format_exc()
    key = tb.strip().splitlines()[-1][:200]
    if key in _logged:
        return
    _logged.add(key)
    try:
        dp = globals().get("DIAG_ERR")
        if dp:
            with open(dp, "a", encoding="utf-8") as f:
                f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] office.frame\n{tb}")
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "SnBBoss")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "error.log"), "a", encoding="utf-8") as f:
            f.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] office.frame\n{tb}")
    except Exception:
        pass


def _foreground():
    """지금 맨 앞 창 (Windows). 바뀌었을 때만 소품을 다시 쌓기 위해."""
    try:
        import ctypes
        return ctypes.windll.user32.GetForegroundWindow()
    except Exception:
        return None
