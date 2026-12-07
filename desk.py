# -*- coding: utf-8 -*-
"""S&B 마피아 — 바탕화면 레이어.

플레이어마다 먼작귀 캐릭터(chars/ 폴더)를 하나씩 바탕화면 아래쪽(작업표시줄 위)에 띄운다.
- 캐릭터·이름표·말풍선은 반투명(per-pixel alpha) Windows 창 (먼작귀펫과 같은 방식)
- 내 캐릭터는 ← → (채팅 입력칸이 비었을 때) / ↑ 점프 로 조종, 가만히 두면 혼자 돌아다님
- 방장 PC는 AI 캐릭터도 움직이고, 각 PC는 자기 캐릭터 위치를 방송한다
- 죽으면 캐릭터가 땅으로 꺼지고 'RIP' 무덤이 솟아난다
- 밤: 'Night Time', 사망: '사망' 이 화면 전체에 페이드 인 · 아웃
Windows 가 아니면(점검용) 실제 창 대신 FakeWin 에 그림과 위치만 기록한다.
"""
import hashlib
import math
import os
import random
import sys
import time

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
CHAR_DIR = os.path.join(HERE, "chars")
ALL_CHARS = ["치이카와", "하치와레", "우사기", "모몽가", "쿠리만주", "랏코", "시사"]
WIN = sys.platform == "win32"

SIZE = 64                 # 캐릭터 키 (논리 px)
FPS = 30
GRAVITY = 1.0
WALK, WALK_FAST, RUN = 2.4, 6.5, 12
GAP = SIZE * 1.35
INK = (92, 64, 51, 255)
PAPER = (255, 253, 248, 255)
PINK = (255, 222, 230, 255)
GRAY_PAPER = (226, 226, 230, 255)
MAFIA_PAPER = (255, 226, 226, 255)
GHOST_PAPER = (232, 234, 244, 255)
SC = {"v": 1.0}


def available_chars():
    return [c for c in ALL_CHARS if os.path.isfile(os.path.join(CHAR_DIR, c, "서있기.png"))]


def px(v):
    return max(1, int(round(v * SC["v"])))


# ---------------------------------------------------------------- 그리기 도구

_fonts = {}
_FONT_DIRS = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
              "/usr/share/fonts/opentype/noto", "/usr/share/fonts/truetype/noto"]
_FONT_NAMES = {"bold": ["malgunbd.ttf", "NotoSansCJK-Bold.ttc"],
               "reg": ["malgun.ttf", "NotoSansCJK-Regular.ttc"],
               "emoji": ["seguiemj.ttf", "NotoColorEmoji.ttf"]}


def font(size, bold=True, emoji=False):
    kind = "emoji" if emoji else ("bold" if bold else "reg")
    k = (kind, max(6, int(size)))
    if k not in _fonts:
        _fonts[k] = None
        for d in _FONT_DIRS:
            for n in _FONT_NAMES[kind]:
                p = os.path.join(d, n)
                if os.path.isfile(p):
                    try:
                        _fonts[k] = ImageFont.truetype(p, k[1])
                        break
                    except OSError:
                        pass
            if _fonts[k]:
                break
        if _fonts[k] is None:
            _fonts[k] = font(size, bold) if emoji else ImageFont.load_default()
    return _fonts[k]


def smooth(w, h, draw):
    """4배로 그린 뒤 줄여서 가장자리를 부드럽게."""
    k = 4 * SC["v"]
    big = Image.new("RGBA", (max(1, int(w * k)), max(1, int(h * k))), (0, 0, 0, 0))
    draw(ImageDraw.Draw(big), k)
    return big.resize((px(w), px(h)), Image.LANCZOS)


def soft_shadow(im, blur=4, dy=2, alpha=70):
    p = px(blur * 2)
    out = Image.new("RGBA", (im.width + 2 * p, im.height + 2 * p), (0, 0, 0, 0))
    sh = Image.new("RGBA", im.size, (40, 30, 30, 0))
    sh.putalpha(im.getchannel("A").point(lambda v: v * alpha // 255))
    layer = Image.new("RGBA", out.size, (0, 0, 0, 0))
    layer.paste(sh, (p, p + px(dy)))
    out.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur * SC["v"])))
    out.alpha_composite(im, (p, p))
    return out


def is_emoji(ch):
    o = ord(ch)
    return o >= 0x1F000 or 0x2600 <= o < 0x27C0 or 0x2B00 <= o < 0x2C00 or 0x2300 <= o < 0x2400 \
        or o in (0x200D, 0xFE0F)


_emo = {}


def emoji_img(ch, size):
    k = (ch, int(size))
    if k not in _emo:
        im = Image.new("RGBA", (int(size * 1.5), int(size * 1.5)), (0, 0, 0, 0))
        ch2 = ch.replace("\ufe0f", "") or ch
        try:
            ImageDraw.Draw(im).text((im.width / 2, im.height / 2), ch2, font=font(size, emoji=True),
                                    embedded_color=True, anchor="mm")
        except Exception:
            ImageDraw.Draw(im).text((im.width / 2, im.height / 2), ch2, font=font(size), fill=INK, anchor="mm")
        _emo[k] = im
    return _emo[k]


def runs(text):
    """보통 글자 / 이모지 덩어리로 나눔."""
    out = []
    for ch in text:
        e = is_emoji(ch)
        if out and (out[-1][1] == e or ch in "\u200d\ufe0f"):
            out[-1] = (out[-1][0] + ch, out[-1][1] or e)
        else:
            out.append((ch, e))
    return out


def text_w(t, e, f, es):
    return len([c for c in t if c not in "\u200d\ufe0f"]) * es * 1.12 if e else f.getlength(t)


def draw_runs(im, x, y, text, f, es, fill):
    d = ImageDraw.Draw(im)
    for t, e in runs(text):
        if e:
            for c in t:
                if c in "\u200d\ufe0f":
                    continue
                em = emoji_img(c, es)
                im.alpha_composite(em, (int(x + es * 0.56 - em.width / 2), int(y - em.height / 2)))
                x += es * 1.12
        else:
            d.text((x, y), t, font=f, fill=fill, anchor="lm")
            x += f.getlength(t)


def bubble_img(text, kind="say", tier=None):
    """말풍선. kind: say(흰) / mafia(붉은) / dead(회청 · 유령). say 는 티어 스킨 (테두리·바탕·무늬)."""
    f, es = font(12.5 * SC["v"], bold=False), 14 * SC["v"]
    maxw = (190 if len(text) <= 60 else 300) * SC["v"]       # 긴 말은 말풍선을 넓게
    paper = {"mafia": MAFIA_PAPER, "dead": GHOST_PAPER}.get(kind, PAPER)
    prefix = {"mafia": "🔪 ", "dead": "👻 "}.get(kind, "")
    text = prefix + text
    lines, cur, cw = [], "", 0.0
    for t, e in runs(text):
        units = [t] if e else list(t)
        for u in units:
            uw = text_w(u, e, f, es)
            if cur and cw + uw > maxw:
                lines.append(cur)
                cur, cw = ("", 0.0) if u == " " else (u, uw)
            else:
                cur, cw = cur + u, cw + uw
    lines = lines + [cur]
    if len(lines) > 16:                                       # 아주 길면 … 로
        lines = lines[:16]
        lines[-1] = lines[-1][:-1] + "…"
    lw = [sum(text_w(t, e, f, es) for t, e in runs(l)) for l in lines]
    tw = max(lw + [0]) / SC["v"]
    lh = 18
    lvl = TIER_ORDER.index(tier) if (kind == "say" and tier in TIER_ORDER) else -1
    deco = 14 if lvl >= 5 else 0                               # 보라·별: 양옆 무늬 자리
    w, h, tail = max(tw + 26 + deco * 2, 40), len(lines) * lh + 14, 8
    edge, bw_ = INK, 2.2
    if lvl >= 1:
        c_ = TIER_RGB[tier]
        edge = tuple(int(v * .62) for v in c_) + (255,)
        if tier == "star":
            edge = (214, 150, 0, 255)
        if lvl >= 2:
            paper = tuple(min(255, int(v + (255 - v) * .88)) for v in c_) + (255,)
        bw_ = 2.6 if lvl >= 4 else 2.2

    def dr(g, k):
        c, b = w * k / 2, bw_ * k
        g.rounded_rectangle((0, 0, w * k - 1, h * k - 1), 13 * k, fill=edge)
        g.polygon([(c - 8 * k, h * k - 3 * k), (c + 8 * k, h * k - 3 * k), (c, (h + tail) * k - 1)], fill=edge)
        g.rounded_rectangle((b, b, w * k - 1 - b, h * k - 1 - b), 13 * k - b, fill=paper)
        g.polygon([(c - 8 * k + b * 1.3, h * k - 3 * k - b), (c + 8 * k - b * 1.3, h * k - 3 * k - b),
                   (c, (h + tail) * k - 1 - b * 1.8)], fill=paper)
        if deco:
            for fx in (9, w - 9):
                X, Y, R = fx * k, h * k / 2, 4 * k
                if tier == "purple":
                    heart(g, X, Y, R, TIER_RGB["purple"] + (255,))
                else:
                    sparkle(g, X, Y, R * 1.3, (255, 196, 30, 255))
    im = smooth(w, h + tail, dr)
    for i, l in enumerate(lines):
        draw_runs(im, px(w / 2) - lw[i] / 2, px(7 + lh / 2 + i * lh), l, f, es, INK)
    if tier == "star" and kind == "say":                       # 별: 은은한 금빛
        pad = px(10)
        glow = Image.new("RGBA", (im.width + pad * 2, im.height + pad * 2), (0, 0, 0, 0))
        gl = Image.new("RGBA", im.size, (255, 196, 40, 0))
        gl.putalpha(im.getchannel("A").point(lambda v: v * 150 // 255))
        glow.alpha_composite(gl, (pad, pad))
        glow = glow.filter(ImageFilter.GaussianBlur(px(5)))
        glow.alpha_composite(im, (pad, pad))
        return glow
    return soft_shadow(im, blur=4, dy=2, alpha=60)


def heart(g, X, Y, R, fill):
    g.ellipse((X - R, Y - R * .8, X, Y + R * .2), fill=fill)
    g.ellipse((X, Y - R * .8, X + R, Y + R * .2), fill=fill)
    g.polygon([(X - R * .98, Y - R * .15), (X + R * .98, Y - R * .15), (X, Y + R * 1.15)], fill=fill)


def sparkle(g, X, Y, R, fill):
    g.polygon([(X, Y - R), (X + R * .28, Y - R * .28), (X + R, Y), (X + R * .28, Y + R * .28), (X, Y + R),
               (X - R * .28, Y + R * .28), (X - R, Y), (X - R * .28, Y - R * .28)], fill=fill)


def snow(g, X, Y, R, fill, w):
    for a in range(3):
        an = a * math.pi / 3
        g.line((X - R * math.cos(an), Y - R * math.sin(an), X + R * math.cos(an), Y + R * math.sin(an)), fill=fill, width=w)



def chick_icon(size=64):
    """🐣 창 아이콘 (아기새 채팅방): 노란 병아리 + 말풍선 꼬리."""
    k = 4
    S = size * k
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    g = ImageDraw.Draw(im)
    g.rounded_rectangle((S * .04, S * .04, S * .96, S * .86), radius=S * .26, fill=(255, 214, 72, 255))   # 말풍선 몸
    g.polygon([(S * .26, S * .78), (S * .2, S * .98), (S * .44, S * .82)], fill=(255, 214, 72, 255))       # 꼬리
    g.ellipse((S * .52, S * .3, S * .64, S * .42), fill=(45, 40, 40, 255))                                  # 눈
    g.ellipse((S * .56, S * .31, S * .6, S * .35), fill=(255, 255, 255, 255))
    g.polygon([(S * .68, S * .44), (S * .86, S * .5), (S * .68, S * .56)], fill=(255, 140, 40, 255))      # 부리
    g.ellipse((S * .26, S * .46, S * .5, S * .66), fill=(255, 190, 40, 255))                                # 날개
    g.ellipse((S * .4, S * .48, S * .5, S * .56), fill=(255, 160, 150, 160))                                # 볼터치
    return im.resize((size, size), Image.LANCZOS)


# ---------------------------------------------------------------- 👻 유령 · 🌟 기억 조각
def ghost_img(src, face_right, glow=True):
    """내 캐릭터를 반투명 하늘색 유령으로 (아래쪽이 흐려지며 사라짐)."""
    im = src.copy().convert("RGBA")
    if face_right:
        im = im.transpose(Image.FLIP_LEFT_RIGHT)
    w, h = im.size
    tint = Image.new("RGBA", im.size, (170, 210, 255, 255))
    im = Image.blend(im, tint, .35)
    a = im.getchannel("A")
    fade = Image.linear_gradient("L").resize((w, h)).point(lambda v: 255 - int(v * .85))   # 아래로 갈수록 투명
    a = Image.composite(a, Image.new("L", a.size, 0), fade).point(lambda v: int(v * .72))
    im.putalpha(a)
    pad = px(14)
    out = Image.new("RGBA", (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    if glow:
        halo = Image.new("RGBA", out.size, (0, 0, 0, 0))
        hb = Image.new("RGBA", im.size, (150, 200, 255, 0))
        hb.putalpha(a.point(lambda v: int(v * .8)))
        halo.paste(hb, (pad, pad), hb)
        out.alpha_composite(halo.filter(ImageFilter.GaussianBlur(pad * .5)))
    out.alpha_composite(im, (pad, pad))
    return out


_FRAG = {}


def frag_img(ph):
    """반짝이는 기억 조각 (ph 0~7 깜빡임 단계)."""
    if ph in _FRAG:
        return _FRAG[ph]
    R = px(22)
    k = 3
    big = Image.new("RGBA", (R * 2 * k, R * 2 * k), (0, 0, 0, 0))
    g = ImageDraw.Draw(big)
    c = R * k
    glow = .55 + .45 * math.sin(ph / 8 * math.pi * 2)
    g.ellipse((c - R * k * .95, c - R * k * .95, c + R * k * .95, c + R * k * .95), fill=(150, 200, 255, int(90 * glow)))
    _star(g, c, c, R * k * .78, (255, 244, 190, 255), n=4, inner=.32)
    _star(g, c, c, R * k * .45, (255, 255, 255, 255), n=4, inner=.4)
    im = big.filter(ImageFilter.GaussianBlur(k * .6)).resize((R * 2, R * 2), Image.LANCZOS)
    _FRAG[ph] = im
    return im


# ---------------------------------------------------------------- 🃏 직업 카드 (직접 그림)
CARD_TEAM = {"mafia": ((214, 56, 72), (120, 18, 34)), "town": ((70, 130, 230), (28, 58, 128)),
             "jester": ((160, 100, 230), (80, 40, 140))}


def _star(g, cx, cy, r, fill, n=5, inner=.45):
    pts = []
    for i in range(n * 2):
        rr = r if i % 2 == 0 else r * inner
        a = -math.pi / 2 + i * math.pi / n
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    g.polygon(pts, fill=fill)


def role_emblem(g, role, cx, cy, R):
    """직업 상징 그림 (흰 원 안). R = 원 반지름 (이미 k 배율 적용된 좌표)."""
    ink = (52, 40, 36, 255)
    lw = max(2, int(R * .06))
    if role == "마피아":                                       # 중절모
        g.ellipse((cx - R * .78, cy + R * .05, cx + R * .78, cy + R * .38), fill=(40, 36, 44, 255))
        g.rounded_rectangle((cx - R * .45, cy - R * .5, cx + R * .45, cy + R * .2), int(R * .18), fill=(40, 36, 44, 255))
        g.rectangle((cx - R * .45, cy - R * .02, cx + R * .45, cy + R * .1), fill=(200, 40, 56, 255))
    elif role == "스파이":                                     # 선글라스
        for sx in (-1, 1):
            g.rounded_rectangle((cx + sx * R * .08 - (R * .62 if sx < 0 else 0), cy - R * .22,
                                 cx + sx * R * .08 + (R * .62 if sx > 0 else 0), cy + R * .22), int(R * .14), fill=(30, 30, 38, 255))
        g.line((cx - R * .1, cy - R * .08, cx + R * .1, cy - R * .08), fill=(30, 30, 38, 255), width=lw)
        g.line((cx - R * .7, cy - R * .12, cx - R * .9, cy - R * .2), fill=(30, 30, 38, 255), width=lw)
        g.line((cx + R * .7, cy - R * .12, cx + R * .9, cy - R * .2), fill=(30, 30, 38, 255), width=lw)
    elif role == "마담":                                       # 입술
        red = (220, 40, 80, 255)
        g.chord((cx - R * .7, cy - R * .4, cx, cy + R * .2), 180, 360, fill=red)
        g.chord((cx, cy - R * .4, cx + R * .7, cy + R * .2), 180, 360, fill=red)
        g.chord((cx - R * .7, cy - R * .45, cx + R * .7, cy + R * .55), 0, 180, fill=(200, 30, 70, 255))
        g.line((cx - R * .65, cy - R * .08, cx + R * .65, cy - R * .08), fill=(130, 10, 40, 255), width=lw)
    elif role == "사기꾼":                                     # 반반 가면
        g.ellipse((cx - R * .6, cy - R * .7, cx + R * .6, cy + R * .7), fill=(250, 250, 250, 255), outline=ink, width=lw)
        g.pieslice((cx - R * .6, cy - R * .7, cx + R * .6, cy + R * .7), 90, 270, fill=(40, 36, 44, 255))
        g.ellipse((cx - R * .38, cy - R * .25, cx - R * .14, cy - R * .05), fill=(250, 250, 250, 255))
        g.ellipse((cx + R * .14, cy - R * .25, cx + R * .38, cy - R * .05), fill=(40, 36, 44, 255))
        g.arc((cx - R * .3, cy + R * .05, cx + R * .3, cy + R * .4), 20, 160, fill=(200, 40, 56, 255), width=lw)
    elif role == "인사팀":                                     # 확성기
        o = (240, 120, 40, 255)
        g.polygon([(cx - R * .55, cy - R * .2), (cx + R * .45, cy - R * .6), (cx + R * .45, cy + R * .6), (cx - R * .55, cy + R * .2)], fill=o)
        g.rectangle((cx - R * .75, cy - R * .22, cx - R * .5, cy + R * .22), fill=(60, 60, 70, 255))
        g.rounded_rectangle((cx - R * .45, cy + R * .15, cx - R * .25, cy + R * .6), int(R * .06), fill=(60, 60, 70, 255))
        for i in range(3):
            g.arc((cx + R * (.35 + i * .12), cy - R * (.35 + i * .1), cx + R * (.75 + i * .12), cy + R * (.35 + i * .1)),
                  -45, 45, fill=o, width=lw)
    elif role == "경찰":                                       # 배지
        gold = (236, 180, 40, 255)
        _star(g, cx, cy, R * .78, (150, 100, 10, 255), n=6, inner=.62)
        _star(g, cx, cy, R * .68, gold, n=6, inner=.62)
        g.ellipse((cx - R * .32, cy - R * .32, cx + R * .32, cy + R * .32), fill=(40, 70, 150, 255))
        _star(g, cx, cy, R * .2, (255, 255, 255, 255))
    elif role == "의사":                                       # 십자
        red = (226, 60, 70, 255)
        g.rounded_rectangle((cx - R * .2, cy - R * .62, cx + R * .2, cy + R * .62), int(R * .08), fill=red)
        g.rounded_rectangle((cx - R * .62, cy - R * .2, cx + R * .62, cy + R * .2), int(R * .08), fill=red)
    elif role == "기자":                                       # 신문
        g.rounded_rectangle((cx - R * .6, cy - R * .5, cx + R * .6, cy + R * .55), int(R * .06), fill=(250, 248, 240, 255), outline=ink, width=lw)
        g.rectangle((cx - R * .48, cy - R * .4, cx + R * .48, cy - R * .2), fill=(52, 40, 36, 255))
        g.rectangle((cx - R * .48, cy - R * .08, cx - R * .05, cy + R * .3), fill=(160, 170, 190, 255))
        for i in range(4):
            yy = cy - R * .05 + i * R * .11
            g.line((cx + R * .05, yy, cx + R * .48, yy), fill=ink, width=max(1, lw // 2))
    elif role == "군인":                                       # 헬멧
        gr = (90, 120, 70, 255)
        g.chord((cx - R * .65, cy - R * .55, cx + R * .65, cy + R * .55), 180, 360, fill=gr)
        g.rounded_rectangle((cx - R * .8, cy - R * .05, cx + R * .8, cy + R * .12), int(R * .06), fill=(70, 95, 55, 255))
        _star(g, cx, cy - R * .25, R * .16, (240, 210, 80, 255))
    elif role == "성직자":                                     # 후광 + 십자가
        g.ellipse((cx - R * .5, cy - R * .82, cx + R * .5, cy - R * .52), outline=(236, 190, 50, 255), width=lw + 1)
        gold = (220, 170, 40, 255)
        g.rectangle((cx - R * .1, cy - R * .45, cx + R * .1, cy + R * .7), fill=gold)
        g.rectangle((cx - R * .42, cy - R * .2, cx + R * .42, cy), fill=gold)
    elif role == "정치인":                                     # 의사당
        st = (120, 110, 150, 255)
        g.polygon([(cx - R * .7, cy - R * .25), (cx, cy - R * .7), (cx + R * .7, cy - R * .25)], fill=st)
        for i in range(4):
            x0 = cx - R * .55 + i * R * .34
            g.rectangle((x0, cy - R * .2, x0 + R * .14, cy + R * .45), fill=st)
        g.rectangle((cx - R * .75, cy + R * .45, cx + R * .75, cy + R * .6), fill=st)
    elif role == "영매":                                       # 수정 구슬
        g.ellipse((cx - R * .55, cy - R * .7, cx + R * .55, cy + R * .4), fill=(150, 110, 230, 255))
        g.ellipse((cx - R * .32, cy - R * .52, cx - R * .08, cy - R * .3), fill=(230, 215, 255, 255))
        g.polygon([(cx - R * .5, cy + R * .65), (cx - R * .3, cy + R * .35), (cx + R * .3, cy + R * .35), (cx + R * .5, cy + R * .65)],
                  fill=(110, 80, 60, 255))
    elif role == "연인":                                       # 하트 두 개
        heart(g, cx - R * .22, cy - R * .12, R * .42, (236, 80, 120, 255))
        heart(g, cx + R * .25, cy + R * .1, R * .34, (255, 140, 170, 255))
    elif role == "월급루팡":                                   # 광대 모자
        cols = [(230, 70, 90, 255), (250, 200, 50, 255), (110, 150, 240, 255)]
        tips = [(cx - R * .75, cy - R * .5), (cx, cy - R * .8), (cx + R * .75, cy - R * .5)]
        for i, (tx, ty) in enumerate(tips):
            g.polygon([(cx - R * .55 + i * R * .37, cy + R * .25), (tx, ty), (cx - R * .18 + i * R * .37, cy + R * .25)], fill=cols[i])
            g.ellipse((tx - R * .1, ty - R * .1, tx + R * .1, ty + R * .1), fill=(250, 220, 60, 255), outline=ink, width=max(1, lw // 2))
        g.rounded_rectangle((cx - R * .65, cy + R * .2, cx + R * .65, cy + R * .45), int(R * .1), fill=(250, 250, 250, 255), outline=ink, width=lw)
    else:                                                      # 시민: 웃는 얼굴
        g.ellipse((cx - R * .6, cy - R * .6, cx + R * .6, cy + R * .6), fill=(255, 214, 120, 255), outline=ink, width=lw)
        g.ellipse((cx - R * .28, cy - R * .2, cx - R * .14, cy - R * .02), fill=ink)
        g.ellipse((cx + R * .14, cy - R * .2, cx + R * .28, cy - R * .02), fill=ink)
        g.arc((cx - R * .3, cy - R * .05, cx + R * .3, cy + R * .35), 20, 160, fill=ink, width=lw)


def role_card_img(role, team, w=200, desc=""):
    """직업 카드 앞면: 팀 색 테두리 · 상징 그림 · 직업 이름 · 팀 칩."""
    h = w * 1.45
    c1, c2 = CARD_TEAM.get(team, CARD_TEAM["town"])

    def dr(g, k):
        W, H = w * k, h * k
        g.rounded_rectangle((0, 0, W - 1, H - 1), int(16 * k), fill=c2 + (255,))
        g.rounded_rectangle((5 * k, 5 * k, W - 5 * k, H - 5 * k), int(12 * k), fill=c1 + (255,))
        g.rounded_rectangle((11 * k, 11 * k, W - 11 * k, H - 11 * k), int(9 * k), fill=(255, 251, 242, 255))
        for i in range(6):                                     # 안쪽 은은한 무늬
            g.ellipse((W * (.1 + i * .16) - 3 * k, H * .08 - 3 * k, W * (.1 + i * .16) + 3 * k, H * .08 + 3 * k),
                      fill=c1 + (60,))
        R = W * .3
        cx, cy = W / 2, H * .4
        g.ellipse((cx - R * 1.08, cy - R * 1.08, cx + R * 1.08, cy + R * 1.08), fill=c1 + (70,))
        g.ellipse((cx - R, cy - R, cx + R, cy + R), fill=(255, 255, 255, 255), outline=c2 + (255,), width=int(3 * k))
        role_emblem(g, role, cx, cy, R * .86)
        g.rounded_rectangle((W * .18, H * .79, W * .82, H * .9), int(10 * k), fill=c1 + (255,))
    im = smooth(w, h, dr)
    d = ImageDraw.Draw(im)
    d.text((px(w / 2), px(h * .69)), role, font=font(w * .13), fill=(52, 40, 36, 255), anchor="mm")
    tl = {"mafia": "마피아 팀", "town": "시민 팀", "jester": "중립"}.get(team, "")
    d.text((px(w / 2), px(h * .845)), tl, font=font(w * .075), fill=(255, 255, 255, 255), anchor="mm")
    return im


def card_back_img(w=200):
    """카드 뒷면: 네이비 + 금색 별 무늬 + 물음표."""
    h = w * 1.45

    def dr(g, k):
        W, H = w * k, h * k
        g.rounded_rectangle((0, 0, W - 1, H - 1), int(16 * k), fill=(24, 28, 52, 255))
        g.rounded_rectangle((6 * k, 6 * k, W - 6 * k, H - 6 * k), int(12 * k), outline=(214, 170, 60, 255), width=int(2.5 * k))
        for yy in range(6):
            for xx in range(4):
                X, Y = W * (.17 + xx * .22), H * (.12 + yy * .155)
                if (xx + yy) % 2 == 0:
                    _star(g, X, Y, 4 * k, (214, 170, 60, 110))
        g.ellipse((W * .25, H * .32, W * .75, H * .67), fill=(214, 170, 60, 255))
        g.ellipse((W * .29, H * .345, W * .71, H * .645), fill=(24, 28, 52, 255))
    im = smooth(w, h, dr)
    ImageDraw.Draw(im).text((px(w / 2), px(h * .495)), "?", font=font(w * .26), fill=(214, 170, 60, 255), anchor="mm")
    return im

_GLOW = {}


def aura_img(tier, frame=0, burst=-1):
    """C. 캐릭터 연출: 발밑 링 + (파랑) 눈송이 · (보라) 하트 오라 · (별) 금빛 후광 + 반짝이. frame 은 0~23 (3초 한 바퀴).
    burst 0~5: 말할 때 한 번 '팡' 퍼지는 하트/별."""
    ring = ground_shadow(tier)
    lvl = TIER_ORDER.index(tier) if tier in TIER_ORDER else -1
    if lvl < 4 and burst < 0:
        return ring
    W, H = SIZE * 1.7, SIZE * 1.6
    out = Image.new("RGBA", (px(W), px(H)), (0, 0, 0, 0))
    c = TIER_RGB.get(tier, (210, 212, 222))
    cy = H - SIZE * .55
    if lvl >= 4:
        if tier not in _GLOW:
            gl = Image.new("RGBA", out.size, (0, 0, 0, 0))
            a = 95 if tier == "star" else 60
            ImageDraw.Draw(gl).ellipse((px(W / 2 - SIZE * .55), px(cy - SIZE * .62), px(W / 2 + SIZE * .55), px(cy + SIZE * .55)),
                                       fill=(255, 205, 70, a) if tier == "star" else c + (a,))
            _GLOW[tier] = gl.filter(ImageFilter.GaussianBlur(px(11)))
        out.alpha_composite(_GLOW[tier])
    t = frame / 24

    def dr(g, k):
        X0, Y0 = W / 2 * k, cy * k
        if tier == "blue":                                     # 눈송이가 천천히 내려옴
            for i, bx in enumerate((-.62, .55, -.35, .68)):
                yy = ((t + i * .27) % 1)
                snow(g, X0 + bx * SIZE * k, (cy - SIZE * .75 + yy * SIZE * 1.1) * k, 3.6 * k, (255, 255, 255, 235), int(1.6 * k))
        elif tier == "purple":                                 # 하트가 살랑살랑 올라감
            for i, bx in enumerate((-.6, .58, .2)):
                yy = 1 - ((t + i * .33) % 1)
                al = int(235 * min(1, yy * 2.5))
                heart(g, X0 + (bx * SIZE + math.sin((t + i) * 6.28) * 4) * k, (cy - SIZE * .8 + yy * SIZE) * k, 4.2 * k, c + (al,))
        elif tier == "star":                                   # 반짝이가 빙글빙글
            for i in range(5):
                an = (t + i / 5) * 2 * math.pi
                r_ = (.62 + .08 * math.sin(an * 2)) * SIZE
                sz = (3 + 2.5 * abs(math.sin(an * 1.5 + i))) * k
                sparkle(g, X0 + math.cos(an) * r_ * k, Y0 + math.sin(an) * r_ * .7 * k, sz, (255, 226, 96, 255))
        if burst >= 0:                                         # 말할 때 팡
            rr = (.35 + burst * .12) * SIZE
            al = int(255 * (1 - burst / 6))
            for i in range(8):
                an = i / 8 * 2 * math.pi
                X, Y = X0 + math.cos(an) * rr * k, Y0 + math.sin(an) * rr * .8 * k
                if tier == "purple":
                    heart(g, X, Y, 4 * k, c + (al,))
                else:
                    sparkle(g, X, Y, 5 * k, (255, 220, 80, al))
    out.alpha_composite(smooth(W, H, dr))
    out.alpha_composite(ring, ((out.width - ring.width) // 2, out.height - ring.height))
    return out



def name_tag(nick, sub="", mine=False, dead=False, ai=False, mafia=False, tier=None, shine=-1):
    """이름표: 둥근 알약 + (티어 장갑) + 닉네임 (+ AI 칩, + 작은 부가 글자: 아는 직업 등)."""
    f, fs = font(11.5 * SC["v"]), font(9 * SC["v"])
    gl = 17 if tier in TIER_RGB else 0
    tw = f.getlength(nick) / SC["v"] + gl
    chips = ([("AI", (205, 214, 255, 255))] if ai else []) + ([(sub, (255, 214, 214, 255) if mafia else (255, 236, 196, 255))] if sub else [])
    cws = [fs.getlength(l) / SC["v"] + 12 for l, _ in chips]
    w, h = tw + 20 + sum(c + 4 for c in cws), 22
    paper = GRAY_PAPER if dead else (PINK if mine else PAPER)

    edge = (120, 120, 128, 255) if dead else (tuple(int(v * .7) for v in TIER_RGB[tier]) + (255,) if gl and tier != "white" else INK)

    def dr(g, k):
        g.rounded_rectangle((0, 0, w * k - 1, h * k - 1), h * k / 2, fill=edge)
        b = 2 * k
        g.rounded_rectangle((b, b, w * k - 1 - b, h * k - 1 - b), h * k / 2 - b, fill=paper)
    im = smooth(w, h, dr)
    if gl and not dead and tier in ("blue", "purple", "star"):
        c_ = TIER_RGB[tier]
        ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        for x in range(im.width):                             # 왼→오 은은한 그라데이션
            od.line((x, 0, x, im.height), fill=c_ + (int(18 + 46 * x / im.width),))
        if shine >= 0:                                        # 빛줄기가 스윽 지나감
            sx = int(-px(16) + (im.width + px(32)) * shine / 7)
            od.polygon([(sx, 0), (sx + px(9), 0), (sx - px(4), im.height), (sx - px(13), im.height)], fill=(255, 255, 255, 150))
        inner = Image.new("L", im.size, 0)
        ImageDraw.Draw(inner).rounded_rectangle((px(2), px(2), im.width - px(2) - 1, im.height - px(2) - 1), px(h / 2 - 2), fill=255)
        ov.putalpha(Image.composite(ov.getchannel("A"), Image.new("L", im.size, 0), inner))
        im = Image.alpha_composite(im, ov)
    if gl:
        im.alpha_composite(glove_img(tier, 15), (px(7), px((h - 15) / 2)))
    ImageDraw.Draw(im).text((px(10 + gl), px(h / 2)), nick, font=f, fill=(110, 110, 118, 255) if dead else INK, anchor="lm")
    x = 10 + tw + 5
    for (label, col), cw in zip(chips, cws):
        chip = smooth(cw, 15, lambda g, k, col=col, cw=cw: g.rounded_rectangle((0, 0, cw * k - 1, 15 * k - 1),
                                                                               7.5 * k, fill=col))
        im.alpha_composite(chip, (px(x), px((h - 15) / 2)))
        ImageDraw.Draw(im).text((px(x + cw / 2), px(h / 2)), label, font=fs, fill=INK, anchor="mm")
        x += cw + 4
    return soft_shadow(im, blur=3, dy=1.5, alpha=55)


def tomb_img():
    """RIP 무덤 (직접 그림)."""
    w, h = SIZE * 0.95, SIZE * 1.0

    def dr(g, k):
        W, H = w * k, h * k
        sx0, sx1, top, base = W * .14, W * .86, H * .04, H * .9
        r = (sx1 - sx0) / 2
        g.ellipse((sx0, top, sx1, top + 2 * r), fill=(96, 100, 112, 255))
        g.rectangle((sx0, top + r, sx1, base), fill=(96, 100, 112, 255))
        b = 2.4 * k
        g.ellipse((sx0 + b, top + b, sx1 - b, top + 2 * r - b), fill=(178, 182, 192, 255))
        g.rectangle((sx0 + b, top + r, sx1 - b, base - b), fill=(178, 182, 192, 255))
        g.rounded_rectangle((W * .04, base - 2 * k, W * .96, H - 1), 5 * k, fill=(126, 98, 76, 255))
        for gx in (0.1, 0.27, 0.73, 0.9):                     # 풀
            cx = W * gx
            g.polygon([(cx - 4 * k, base + 1 * k), (cx + 4 * k, base + 1 * k), (cx, base - 9 * k)], fill=(104, 168, 92, 255))
    im = smooth(w, h, dr)
    ImageDraw.Draw(im).text((px(w / 2), px(h * .44)), "RIP", font=font(15 * SC["v"]), fill=(70, 72, 82, 255), anchor="mm")
    return im


def bomb_img(spark=True, big=1.0):
    """💣 심지 달린 폭탄 (불꽃 깜빡임은 spark 로)."""
    w, h = 40 * big, 44 * big

    def dr(g, k):
        W, H = w * k, h * k
        r_ = W * .36
        cx, cy = W * .44, H * .6
        g.ellipse((cx - r_, cy - r_, cx + r_, cy + r_), fill=(34, 34, 42, 255))
        g.ellipse((cx - r_ * .55, cy - r_ * .6, cx - r_ * .1, cy - r_ * .2), fill=(110, 110, 124, 255))
        g.rectangle((cx + r_ * .35, cy - r_ * 1.05, cx + r_ * .75, cy - r_ * .7), fill=(70, 70, 80, 255))
        g.line((cx + r_ * .6, cy - r_ * 1.0, W * .82, H * .16), fill=(150, 112, 70, 255), width=int(2.6 * k))
        if spark:
            sx, sy = W * .84, H * .13
            for rr, col in ((7.5, (255, 140, 40, 235)), (4.5, (255, 220, 90, 255)), (2.2, (255, 255, 230, 255))):
                g.ellipse((sx - rr * k * big, sy - rr * k * big, sx + rr * k * big, sy + rr * k * big), fill=col)
    return soft_shadow(smooth(w, h, dr), blur=3, dy=1.5, alpha=70)


def cage_img(w, h):
    """감옥 창살."""
    def dr(g, k):
        W, H = w * k, h * k
        g.rounded_rectangle((0, 0, W - 1, 7 * k), 3 * k, fill=(80, 84, 96, 255))
        g.rectangle((0, H - 6 * k, W - 1, H - 1), fill=(80, 84, 96, 255))
        n = max(3, int(w / 14))
        for i in range(n + 1):
            x = i * (W - 4 * k) / n + 2 * k
            g.rectangle((x - 1.6 * k, 4 * k, x + 1.6 * k, H - 4 * k), fill=(96, 100, 114, 235))
    im = smooth(w, h, dr)
    ImageDraw.Draw(im).text((px(w / 2), px(16)), "🔒", font=font(12 * SC["v"]), fill=INK, anchor="mm")
    return im


def ring_img():
    """건넬 수 있는 대상 강조 (발밑 고리)."""
    w, h = SIZE * 1.0, 16
    def dr(g, k):
        g.ellipse((0, 0, w * k - 1, h * k - 1), outline=(255, 120, 60, 255), width=int(3 * k))
    return smooth(w, h, dr)


_WHEEL = {}
WHEEL_COLS = [(118, 196, 120), (120, 160, 230), (240, 170, 80), (130, 130, 150), (200, 90, 110)]


def wheel_img(slots, angle, label=""):
    """룰렛판 (칸 크기 = 확률). angle: 도(시계 방향 회전)."""
    D = 230
    key = tuple((sl[0], sl[2]) for sl in slots)
    base = _WHEEL.get(key)
    if base is None:
        k = 2
        base = Image.new("RGBA", (D * k, D * k), (0, 0, 0, 0))
        g = ImageDraw.Draw(base)
        tot = sum(sl[2] for sl in slots)
        a0 = -90
        for i, (key_, lab, w_, *_) in enumerate(slots):
            a1 = a0 + 360 * w_ / tot
            g.pieslice((4, 4, D * k - 4, D * k - 4), a0, a1, fill=WHEEL_COLS[i % 5] + (255,), outline=(255, 255, 255, 255), width=4)
            mid = math.radians((a0 + a1) / 2)
            tx, ty = D * k / 2 + math.cos(mid) * D * k * .32, D * k / 2 + math.sin(mid) * D * k * .32
            g.text((tx, ty), (slots[i][3] if len(slots[i]) > 3 else lab), font=font(26), fill=(255, 255, 255, 255), anchor="mm")
            a0 = a1
        g.ellipse((D * k / 2 - 22, D * k / 2 - 22, D * k / 2 + 22, D * k / 2 + 22), fill=(255, 255, 255, 255))
        base = base.resize((px(D), px(D)), Image.LANCZOS)
        _WHEEL[key] = base
    rot = base.rotate(-angle, resample=Image.BICUBIC)
    W, H = rot.width, rot.height + px(54)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.alpha_composite(rot, (0, px(14)))
    d = ImageDraw.Draw(out)
    c = W / 2
    d.polygon([(c - px(11), 0), (c + px(11), 0), (c, px(26))], fill=(40, 40, 48, 255))   # 바늘 (위)
    if label:
        f = font(14 * SC["v"])
        tw = f.getlength(label)
        d.rounded_rectangle((c - tw / 2 - px(10), H - px(34), c + tw / 2 + px(10), H - px(6)), px(12), fill=(255, 255, 255, 235))
        d.text((c, H - px(20)), label, font=f, fill=INK, anchor="mm")
    return out


def ground_shadow(tier=None):
    """발밑 그림자. 티어가 있으면 그 색으로 빛나는 링 (별 장갑은 반짝이 점)."""
    if not tier or tier not in TIER_RGB:
        w, h = SIZE * 0.7, 9
        return smooth(w, h, lambda g, k: g.ellipse((0, 0, w * k - 1, h * k - 1), fill=(40, 30, 30, 60)))
    c = TIER_RGB[tier]
    w, h = SIZE * 0.86, 14

    def dr(g, k):
        W, H = w * k, h * k
        g.ellipse((0, 0, W - 1, H - 1), fill=c + (70,))
        g.ellipse((3 * k, 2 * k, W - 3 * k, H - 2 * k), outline=c + (230,), width=int(2.2 * k))
        g.ellipse((W * .2, H * .3, W * .8, H * .75), fill=(40, 30, 30, 55))
        if tier == "star":
            for fx in (.08, .5, .92):
                cx, cy = W * fx, H * (.5 if fx != .5 else .1)
                g.polygon([(cx, cy - 4 * k), (cx + 1.3 * k, cy - 1.3 * k), (cx + 4 * k, cy), (cx + 1.3 * k, cy + 1.3 * k),
                           (cx, cy + 4 * k), (cx - 1.3 * k, cy + 1.3 * k), (cx - 4 * k, cy), (cx - 1.3 * k, cy - 1.3 * k)],
                          fill=(255, 248, 200, 255))
    return smooth(w, h, dr)


TIER_ORDER = ["white", "red", "yellow", "green", "blue", "purple", "star"]
TIER_RGB = {"white": (210, 212, 222), "red": (232, 84, 76), "yellow": (246, 196, 48), "green": (78, 186, 106),
            "blue": (74, 143, 231), "purple": (155, 107, 227), "star": (255, 180, 0)}


def glove_img(tier, size=15):
    """🧤 귀여운 벙어리장갑 (티어 색 + 티어별 무늬, 직접 그림 — 이모지 글꼴 문제 없음)."""
    c = TIER_RGB.get(tier, (210, 212, 222))
    dark = tuple(max(0, int(v * .62)) for v in c) + (255,)
    light = tuple(min(255, int(v + (255 - v) * .55)) for v in c) + (255,)
    w = h = size

    def dr(g, k):
        W, H = w * k, h * k
        lw = max(1, int(W * .07))
        # 몸통 (위가 둥근 주머니) + 엄지
        g.rounded_rectangle((W * .30, H * .06, W * .90, H * .80), int(W * .28), fill=c + (255,), outline=dark, width=lw)
        g.ellipse((W * .08, H * .30, W * .46, H * .62), fill=c + (255,), outline=dark, width=lw)
        g.rounded_rectangle((W * .30, H * .30, W * .52, H * .66), int(W * .08), fill=c + (255,))      # 엄지 이음새 가리기
        g.ellipse((W * .42, H * .14, W * .62, H * .30), fill=light)                                   # 반짝 하이라이트
        # 소매 (흰 털 + 줄무늬)
        g.rounded_rectangle((W * .24, H * .70, W * .96, H * .97), int(W * .12), fill=(255, 255, 255, 255), outline=dark, width=lw)
        for fx in (.40, .56, .72, .86):
            g.line((W * fx, H * .74, W * fx, H * .93), fill=light, width=max(1, int(W * .05)))
        # 티어 무늬
        cx, cy = W * .64, H * .46
        if tier == "yellow":
            for ox, oy in ((-.1, -.06), (.1, .04), (-.04, .14)):
                g.ellipse((cx + W * ox - W * .04, cy + H * oy - H * .04, cx + W * ox + W * .04, cy + H * oy + H * .04), fill=light)
        elif tier == "green":
            g.line((W * .36, H * .52, W * .86, H * .40), fill=light, width=max(1, int(W * .08)))
        elif tier == "blue":
            r = W * .12
            for a in range(3):
                import math as _m
                ang = a * _m.pi / 3
                g.line((cx - r * _m.cos(ang), cy - r * _m.sin(ang), cx + r * _m.cos(ang), cy + r * _m.sin(ang)),
                       fill=(255, 255, 255, 255), width=max(1, int(W * .05)))
        elif tier == "purple":
            r = W * .09
            g.ellipse((cx - r * 1.9, cy - r * 1.2, cx, cy + r * .5), fill=(255, 255, 255, 255))
            g.ellipse((cx, cy - r * 1.2, cx + r * 1.9, cy + r * .5), fill=(255, 255, 255, 255))
            g.polygon([(cx - r * 1.85, cy - r * .1), (cx + r * 1.85, cy - r * .1), (cx, cy + r * 2.1)], fill=(255, 255, 255, 255))
        elif tier == "star":
            r = W * .17
            pts = []
            import math as _m
            for i in range(10):
                rr = r if i % 2 == 0 else r * .45
                a = -_m.pi / 2 + i * _m.pi / 5
                pts.append((cx + rr * _m.cos(a), cy + rr * _m.sin(a)))
            g.polygon(pts, fill=(255, 255, 255, 255))
            for sx, sy, sr in ((.1, .12, .06), (.95, .08, .05)):                                    # 반짝이
                X, Y, R_ = W * sx, H * sy, W * sr
                g.polygon([(X, Y - R_), (X + R_ * .3, Y - R_ * .3), (X + R_, Y), (X + R_ * .3, Y + R_ * .3),
                           (X, Y + R_), (X - R_ * .3, Y + R_ * .3), (X - R_, Y), (X - R_ * .3, Y - R_ * .3)], fill=(255, 214, 64, 255))
    return smooth(w, h, dr)


def banner_img(title, sub, color):
    """화면 가운데 큰 글자 (어두운 빛 번짐)."""
    ft, fs = font(96 * SC["v"]), font(26 * SC["v"])
    tw = ft.getlength(title)
    sw = fs.getlength(sub) if sub else 0
    W = int(max(tw, sw) + px(160))
    H = int(px(150) + (px(60) if sub else 0) + px(60))
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    ty = px(30) + px(75)
    gd.text((W / 2, ty), title, font=ft, fill=(0, 0, 0, 200), anchor="mm")
    if sub:
        gd.text((W / 2, ty + px(95)), sub, font=fs, fill=(0, 0, 0, 200), anchor="mm")
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(px(14))))
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(px(4))))
    d = ImageDraw.Draw(im)
    d.text((W / 2, ty), title, font=ft, fill=color, anchor="mm")
    if sub:
        d.text((W / 2, ty + px(95)), sub, font=fs, fill=(240, 240, 245, 255), anchor="mm")
    return im


# ---------------------------------------------------------------- 캐릭터 그림

_sprites = {}


def placeholder(ch):
    """캐릭터 그림이 없을 때: 색 동그라미."""
    hcol = int(hashlib.md5(ch.encode("utf-8")).hexdigest()[:6], 16)
    col = (120 + hcol % 120, 120 + (hcol >> 8) % 120, 120 + (hcol >> 16) % 120, 255)
    s = SIZE

    def dr(g, k):
        g.ellipse((2 * k, 6 * k, (s - 2) * k, (s - 1) * k), fill=INK)
        g.ellipse((4.5 * k, 8.5 * k, (s - 4.5) * k, (s - 3.5) * k), fill=col)
        g.ellipse((s * .32 * k, s * .42 * k, s * .4 * k, s * .52 * k), fill=INK)
        g.ellipse((s * .6 * k, s * .42 * k, s * .68 * k, s * .52 * k), fill=INK)
    im = smooth(s, s, dr)
    return {"서있기": im}


def load(ch):
    if ch not in _sprites:
        out = {}
        d = os.path.join(CHAR_DIR, ch or "")
        h = px(SIZE)
        if ch and os.path.isdir(d):
            for f in os.listdir(d):
                if f.lower().endswith(".png"):
                    try:
                        im = Image.open(os.path.join(d, f)).convert("RGBA")
                        out[f[:-4]] = im.resize((max(1, im.width * h // im.height), h), Image.LANCZOS)
                    except Exception:
                        pass
        _sprites[ch] = out if "서있기" in out else placeholder(ch or "?")
    return _sprites[ch]


def transform(im, flip=False, sx=1.0, sy=1.0, angle=0):
    if flip:
        im = im.transpose(Image.FLIP_LEFT_RIGHT)
    if (sx, sy) != (1.0, 1.0):
        im = im.resize((max(1, int(im.width * sx)), max(1, int(im.height * sy))), Image.BILINEAR)
    if angle:
        im = im.rotate(angle, expand=True, resample=Image.BICUBIC)
    return im


# ---------------------------------------------------------------- 창 (Windows 반투명 창 / 점검용 가짜)

MON = {"x": 0, "y": 0, "w": 0, "h": 0}                    # 채팅창이 있는 모니터 (실제 px). 다른 모니터로 옮기면 따라감


def monitor_of(root):
    """채팅창이 올라가 있는 모니터의 (전체 영역, 작업 영역) — Windows 만."""
    if not WIN:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class MI(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]
        u = ctypes.windll.user32
        u.GetAncestor.restype, u.GetAncestor.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_uint]
        u.MonitorFromWindow.restype, u.MonitorFromWindow.argtypes = ctypes.c_void_p, [ctypes.c_void_p, wintypes.DWORD]
        hw = u.GetAncestor(root.winfo_id(), 2)
        hm = u.MonitorFromWindow(hw, 2)                                   # 가장 가까운 모니터
        mi = MI()
        mi.cbSize = ctypes.sizeof(MI)
        if not u.GetMonitorInfoW(ctypes.c_void_p(hm), ctypes.byref(mi)):
            return None
        m, w = mi.rcMonitor, mi.rcWork
        return (m.left, m.top, m.right - m.left, m.bottom - m.top), (w.left, w.top, w.right - w.left, w.bottom - w.top)
    except Exception:
        return None


def work_area_of(root):
    """채팅창이 있는 모니터의 작업 영역 (x, y, w, h) — Windows 만, 아니면 None."""
    got = monitor_of(root)
    return got[1] if got else None


class LayeredWin:
    """PIL RGBA 그림 한 장을 보여주는 테두리 없는 반투명 창 (먼작귀펫 Layered 와 같음)."""
    _api = None

    @classmethod
    def api(cls):
        if cls._api is None:
            import ctypes
            from ctypes import wintypes as wt
            u, g, vp = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.c_void_p
            u.GetDC.restype, u.GetDC.argtypes = vp, [vp]
            u.ReleaseDC.argtypes = [vp, vp]
            u.GetAncestor.restype, u.GetAncestor.argtypes = vp, [vp, wt.UINT]
            u.GetWindowLongPtrW.restype, u.GetWindowLongPtrW.argtypes = ctypes.c_ssize_t, [vp, ctypes.c_int]
            u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetWindowLongPtrW.argtypes = [vp, ctypes.c_int, ctypes.c_ssize_t]
            u.UpdateLayeredWindow.argtypes = [vp, vp, vp, vp, vp, vp, wt.DWORD, vp, wt.DWORD]
            u.SetWindowPos.argtypes = [vp, vp, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
            u.IsWindowVisible.argtypes = [vp]
            g.CreateCompatibleDC.restype, g.CreateCompatibleDC.argtypes = vp, [vp]
            g.CreateDIBSection.restype = vp
            g.CreateDIBSection.argtypes = [vp, vp, wt.UINT, ctypes.POINTER(vp), vp, wt.DWORD]
            g.SelectObject.restype, g.SelectObject.argtypes = vp, [vp, vp]
            g.DeleteObject.argtypes, g.DeleteDC.argtypes = [vp], [vp]

            class BIH(ctypes.Structure):
                _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                            ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                            ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                            ("biClrImportant", wt.DWORD)]

            class BLEND(ctypes.Structure):
                _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                            ("fmt", ctypes.c_ubyte)]
            cls._api = (ctypes, wt, u, g, BIH, BLEND)
        return cls._api

    def __init__(self, root, cursor="hand2", clickthrough=False):
        import tkinter as tk
        ctypes, wt, u, g, BIH, BLEND = self.api()
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.geometry("1x1+-4000+-4000")
        self.win.attributes("-topmost", True)
        if cursor:
            self.win.config(cursor=cursor)
        self.win.update_idletasks()
        self.hwnd = u.GetAncestor(self.win.winfo_id(), 2)
        ex = u.GetWindowLongPtrW(self.hwnd, -20) | 0x80000 | 0x80 | 0x08000000   # LAYERED | TOOLWINDOW | NOACTIVATE
        if clickthrough:
            ex |= 0x20
        u.SetWindowLongPtrW(self.hwnd, -20, ex)
        self.key, self.size, self.pos, self.alpha, self.im = None, (1, 1), None, 255, None
        self.show(Image.new("RGBA", (1, 1), (0, 0, 0, 0)))

    def show(self, im):
        ctypes, wt, u, g, BIH, BLEND = self.api()
        self.im = im
        w, h = im.size
        r, gg, b, a = im.convert("RGBa").split()
        data = Image.merge("RGBA", (b, gg, r, a)).tobytes()
        hdc = u.GetDC(None)
        mem = g.CreateCompatibleDC(hdc)
        bi = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        hb = g.CreateDIBSection(mem, ctypes.addressof(bi), 0, ctypes.byref(bits), None, 0)
        ctypes.memmove(bits, data, len(data))
        old = g.SelectObject(mem, hb)
        sz, src, bl = wt.SIZE(w, h), wt.POINT(0, 0), BLEND(0, 0, max(0, min(255, int(self.alpha))), 1)
        u.UpdateLayeredWindow(self.hwnd, hdc, None, ctypes.addressof(sz), mem, ctypes.addressof(src), 0,
                              ctypes.addressof(bl), 2)
        g.SelectObject(mem, old)
        g.DeleteObject(hb)
        g.DeleteDC(mem)
        u.ReleaseDC(None, hdc)
        self.size = (w, h)

    def image(self, key, make):
        if key != self.key:
            self.key = key
            self.show(make())

    def set_alpha(self, a):
        a = max(0, min(255, int(a)))
        if a != self.alpha and self.im is not None:
            self.alpha = a
            self.show(self.im)

    def place(self, x, y):
        pos = (int(x) + MON["x"], int(y) + MON["y"])           # 지금 모니터 기준 → 실제 화면 좌표
        if pos != self.pos:
            self.pos = pos
            self.api()[2].SetWindowPos(self.hwnd, None, pos[0], pos[1], 0, 0, 0x1 | 0x4 | 0x10)

    def bind(self, seq, fn):
        self.win.bind(seq, fn)

    def raise_top(self):
        try:
            ctypes, wt, u = self.api()[:3]
            if u.IsWindowVisible(self.hwnd):
                u.SetWindowPos(self.hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)
        except Exception:
            pass

    def destroy(self):
        try:
            self.win.destroy()
        except Exception:
            pass


class FakeWin:
    """Windows 가 아닐 때(점검): 그림·위치·투명도만 기억한다. FakeWin.all 로 바탕화면을 합성해 볼 수 있다."""
    all = []

    def __init__(self, root=None, cursor="", clickthrough=False):
        self.key, self.size, self.pos, self.alpha, self.im = None, (1, 1), None, 255, None
        self.dead = False
        FakeWin.all.append(self)

    def show(self, im):
        self.im, self.size = im, im.size

    def image(self, key, make):
        if key != self.key:
            self.key = key
            self.show(make())

    def set_alpha(self, a):
        self.alpha = max(0, min(255, int(a)))

    def place(self, x, y):
        self.pos = (int(x), int(y))

    def bind(self, seq, fn):
        pass

    def raise_top(self):
        pass

    def destroy(self):
        self.dead = True
        if self in FakeWin.all:
            FakeWin.all.remove(self)


Win = LayeredWin if WIN else FakeWin


class Dim:
    """화면 전체를 살짝 어둡게 (클릭은 통과). Windows: 반투명 tk 창 / 그 외: 기록만."""

    def __init__(self, root, w, h, color):
        self.alpha, self.color, self.size = 0.0, color, (w, h)
        self.win = None
        if WIN:
            import tkinter as tk
            import ctypes
            self.win = tk.Toplevel(root)
            self.win.overrideredirect(True)
            self.win.configure(bg=color)
            self.win.geometry(f"{w}x{h}+{MON['x']}+{MON['y']}")
            self.win.attributes("-alpha", 0.0)
            self.win.attributes("-topmost", True)
            self.win.update_idletasks()
            u, vp = ctypes.windll.user32, ctypes.c_void_p
            u.GetAncestor.restype, u.GetAncestor.argtypes = vp, [vp, ctypes.c_uint]
            u.GetWindowLongPtrW.restype, u.GetWindowLongPtrW.argtypes = ctypes.c_ssize_t, [vp, ctypes.c_int]
            u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetWindowLongPtrW.argtypes = [vp, ctypes.c_int, ctypes.c_ssize_t]
            hw = u.GetAncestor(self.win.winfo_id(), 2)
            ex = u.GetWindowLongPtrW(hw, -20) | 0x80000 | 0x20 | 0x80 | 0x08000000
            u.SetWindowLongPtrW(hw, -20, ex)
            self.win.attributes("-alpha", 0.0)
        else:
            FakeWin.all.insert(0, self)

    def set_alpha(self, a):
        self.alpha = a
        if self.win:
            try:
                self.win.attributes("-alpha", max(0.0, min(1.0, a)))
            except Exception:
                pass

    def destroy(self):
        if self.win:
            try:
                self.win.destroy()
            except Exception:
                pass
        elif self in FakeWin.all:
            FakeWin.all.remove(self)


def work_bottom(default):
    if WIN:
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0) and r.bottom > 0:
                return r.bottom
        except Exception:
            pass
    return default


# ---------------------------------------------------------------- 캐릭터 한 명

class Avatar:
    def __init__(self, pid, nick, ch, x, sim=False, mine=False):
        self.id, self.nick, self.ch, self.x, self.y = pid, nick, ch, x, 0.0
        self.sim, self.mine = sim, mine          # sim: 이 PC가 움직이는 캐릭터 (나 / 방장의 AI)
        self.imgs = load(ch)
        self.vx = self.vy = 0.0
        self.face = random.choice((-1, 1))      # 원본 그림은 왼쪽을 본다
        self.state, self.t, self.tick = "idle", random.randint(20, 90), 0
        self.manual = 0                          # 사람이 누르고 있는 방향
        self.run = False
        self.rest_until = 0.0
        self.rx = self.ry = None                 # 남의 캐릭터: 받은 위치
        self.moving = False
        self.die_t = None                        # 죽은 뒤 지난 프레임 (None = 살아있음)
        self.bubble, self.bubble_kind, self.bubble_until = "", "say", 0.0
        self.sub, self.ai, self.mafia = "", False, False
        self.tier = None
        self.hop_t = -99                         # 말할 때 톡 튀는 시작 tick
        self.rfx = None                          # 남의 캐릭터: 받은 위치 (무대 안 비율 0~1)
        self.grave_x = None
        self.fx, self.fx_until = None, 0.0       # 연출 포즈: surprise 놀람 / flat 납작 / jump 점프 / dance 춤
        self.drive = None                        # (방장) AI 이동 지시: (종류, 목표 x)
        self.jail_x = None                       # 감옥 안 자리 (갇혔으면)

    @property
    def alive(self):
        return self.die_t is None

    def frames(self, prefix):
        keys = sorted(k for k in self.imgs if k.startswith(prefix))
        return keys or ["서있기"]

    def say(self, text, kind="say", sec=6.0):
        self.bubble, self.bubble_kind = text[:500], kind
        self.say_t = time.time()
        if self.alive:
            self.hop_t = self.tick
        self.bubble_until = time.time() + min(20.0, sec + len(text) * 0.06)

    def jump(self):
        if self.alive and self.y == 0 and self.state != "jump":
            self.vy, self.vx = 15, self.face * 2.5 if self.manual == 0 else self.manual * WALK_FAST
            self.state = "jump"

    def update(self, lo, hi, others, target=None, freeze=False, center=None):
        """lo~hi: 무대 안 움직일 수 있는 범위. target: 대형 자리(있으면 그리로). freeze: 밤(제자리)."""
        self.tick += 1
        if self.die_t is not None:
            self.die_t += 1
            if self.y > 0:
                self.y = max(0.0, self.y - 4)
            if self.grave_x is not None and self.die_t >= Desk.TOMB_START:
                self.x = self.grave_x                # 꺼진 뒤 무덤은 묘지로
            return
        if self.jail_x is not None:                # 감옥: 안으로 걸어 들어가 꼼짝 못 함
            self.manual = 0
            d = self.jail_x - self.x
            if abs(d) > 1.2:
                self.x += max(-WALK_FAST, min(WALK_FAST, d))
                self.face, self.state, self.moving = (1 if d > 0 else -1), "walk", True
            else:
                self.x, self.state, self.moving = self.jail_x, "idle", False
            return
        if target is not None and not self.manual and self.state != "jump":
            return self.go_to(target, center)
        if self.sim and self.drive and not self.manual and self.state != "jump":
            kind, tx = self.drive                    # 폭탄: 쫓기 / 도망 / 다가가기
            d = tx - self.x
            if kind == "flee":
                step = (-1 if d > 0 else 1) * WALK_FAST * 1.1
            else:
                sp = RUN if (kind == "chase" and abs(d) > 160) else WALK_FAST
                step = max(-sp, min(sp, d)) if abs(d) > 8 else 0
            self.x += step
            if step:
                self.face, self.state = (1 if step > 0 else -1), "walk"
                self.run = abs(step) > WALK_FAST
            else:
                self.state = "idle"
            self.x = max(lo, min(hi, self.x))
            return
        if not self.sim:
            if self.rfx is not None:
                self.rx = lo + self.rfx * (hi - lo)
            return self.follow()
        if freeze and not self.manual and self.state != "jump":
            self.state = "idle"
            return
        s = self.state
        if s == "jump":
            self.x += self.vx
            self.y += self.vy
            self.vy -= GRAVITY
            if self.y <= 0:
                self.y, self.vx, self.vy = 0.0, 0.0, 0.0
                self.state, self.t = ("walk", 10 ** 6) if self.manual else ("idle", 20)
        elif self.manual:
            self.face, self.state = self.manual, "walk"
            self.x += self.manual * (RUN if self.run else WALK_FAST)
        else:
            self.t -= 1
            if s == "walk":
                self.x += self.face * WALK
            if self.t <= 0:
                if s == "idle" and time.time() > self.rest_until:
                    nxt = random.choices(["walk", "jump", "idle"], [55, 8, 37])[0]
                    if nxt == "walk":
                        self.face = random.choice((-1, 1))
                        self.state, self.t = "walk", random.randint(60, 200)
                    elif nxt == "jump":
                        self.jump()
                    else:
                        self.t = random.randint(40, 140)
                else:
                    self.state, self.t = "idle", random.randint(40, 160)
        if self.y == 0 and self.state != "jump":
            for o in others:                     # 땅 위에서 겹치면 살짝 밀어냄
                if o is self or not o.alive or o.y > 0:
                    continue
                d = self.x - o.x
                if abs(d) < GAP:
                    side = (1 if d > 0 else -1) if d else (1 if self.id > o.id else -1)
                    self.x += side * min(3.0, (GAP - abs(d)) * 0.25)
                    if self.state == "walk" and not self.manual and self.face != side:
                        self.face = side
        if self.x < lo:
            self.x, self.face = lo, 1
            if self.manual:
                self.face = self.manual
        elif self.x > hi:
            self.x, self.face = hi, -1
            if self.manual:
                self.face = self.manual

    def go_to(self, tx, center=None):
        """대형 자리로 걸어가서 멈추고, 무대 가운데를 바라봄."""
        d = tx - self.x
        if abs(d) > 1.2:
            step = min(abs(d), WALK_FAST * 0.8)
            self.x += step if d > 0 else -step
            self.face = 1 if d > 0 else -1
            self.state, self.moving = "walk", True
        else:
            self.x, self.state, self.moving = tx, "idle", False
            if center is not None and abs(center - self.x) > 4:
                self.face = 1 if center > self.x else -1

    def follow(self):
        if self.rx is None:
            return
        d = self.rx - self.x
        if abs(d) > 400:
            self.x = self.rx
        elif abs(d) > 0.8:
            step = max(min(abs(d) * 0.2, WALK_FAST * 1.4), 0.8)
            self.x += step if d > 0 else -step
        self.moving = abs(d) > 1.5
        if self.moving and abs(d) > 4:
            self.face = 1 if d > 0 else -1
        if self.ry is not None:
            self.y += (self.ry - self.y) * 0.5
            if abs(self.y - self.ry) < 1:
                self.y = self.ry

    def pose(self):
        """→ (프레임 이름, 좌우반전, 가로배율, 세로배율, 각도, y 들썩임)"""
        k, flip = self.tick, self.face > 0
        if self.jail_x is not None and abs(self.x - self.jail_x) < 2:
            return "서있기", flip, 1.25, 0.62, 0, 0          # 감옥: 납작
        if self.fx and time.time() < self.fx_until:
            f = self.fx
            if f == "flat":
                return "서있기", flip, 1.35, 0.55, 0, 0
            if f == "surprise":
                fr = "놀람" if "놀람" in self.imgs else ("점프" if "점프" in self.imgs else "서있기")
                return fr, flip, 1, 1, 0, abs(math.sin(k / 3)) * 10
            if f == "dance":
                fr = "점프" if "점프" in self.imgs else "서있기"
                return (fr if k // 6 % 2 else "서있기"), (k // 6 % 2 == 0), 1, 1, 8 * math.sin(k / 4), abs(math.sin(k / 3)) * 14
            if f == "jump":
                return ("점프" if "점프" in self.imgs else "서있기"), flip, 1, 1, 0, abs(math.sin(k / 4)) * 22
        if self.y > 0:
            return "점프", flip, 1, 1, 0, 0
        walking = (self.state == "walk") if self.sim else self.moving
        if walking:
            f = self.frames("걷기")
            if self.run and self.manual:
                return f[k // 3 % len(f)], flip, 1, 1, -9 * self.face, abs(math.sin(k / 1.8)) * 6
            fast = self.manual != 0 or not self.sim
            return f[k // (4 if fast else 6) % len(f)], flip, 1, 1, 0, abs(math.sin(k / (2.5 if fast else 3.5))) * 3
        hop = self.tick - self.hop_t
        if 0 <= hop < 12:                         # 말할 때 톡
            return "점프" if "점프" in self.imgs else "서있기", flip, 1, 1, 0, math.sin(hop / 12 * math.pi) * 14
        return "서있기", flip, 1, round(1 + 0.02 * math.sin(k / 12), 2), 0, 0

    def state_msg(self, lo, hi):
        """무대 안 비율로 보냄 (PC마다 무대 위치·폭이 달라도 같은 자리)."""
        return [self.id, round((self.x - lo) / max(1, hi - lo), 4), self.face,
                1 if (self.state == "walk" and self.y == 0) else 0, round(self.y, 1)]


# ---------------------------------------------------------------- 바탕화면 전체

class Desk:
    DIE_JUMP, DIE_SINK, TOMB_START, TOMB_RISE = 10, 32, 33, 14

    def __init__(self, root, on_click=None):
        self.root, self.on_click = root, on_click
        try:
            SC["v"] = max(1.0, root.winfo_fpixels("1i") / 96)
        except Exception:
            SC["v"] = 1.0
        self.WP, self.HP = root.winfo_screenwidth(), root.winfo_screenheight()
        self.W = self.WP / SC["v"]
        self.ground = work_bottom(self.HP - 48 * SC["v"]) / SC["v"]
        MON.update(x=0, y=0, w=self.WP, h=self.HP)
        self._mon_t, self._mon = 0.0, None
        self.avs, self.views = {}, {}
        self.me, self.sims = None, set()
        self.banners, self.cur = [], None
        self.last_send, self.sent = 0.0, {}
        self.outbox = []
        self.last_top = 0.0
        self.alive_flag = True
        self.refocus = None                      # 새 창이 포커스를 가져가면 돌려받을 함수
        self.anchor = None                       # 무대 중심 x (논리 px) 를 돌려주는 함수 — 보통 채팅창 가운데
        self.mode, self.focus, self.order = "free", None, []
        self.zc = None                           # 무대 중심 (부드럽게 따라감)
        self.zone = (0.0, self.W, 0.0, self.W)   # (무대 왼쪽, 오른쪽, 생존자 구역 왼쪽, 오른쪽)
        self.dead_order = []
        self._shadow = None
        self.bomb = None                         # (holder, 진행도 0~1)
        self.jail_ids = set()
        self.hl = None                           # 건넬 수 있는 대상 강조
        self.roul = None                         # (룰렛 정보, 이 PC 기준 회전 시작 시각)
        self.reach = SIZE * 1.1                  # 건넬 수 있는 거리 (논리 px)
        self.extra = {}                          # 폭탄·감옥·고리·룰렛 창
        self.ghost = None                        # 👻 내 유령 {x, y, keys, face} (논리 px)
        self.frags, self.frag_cb, self._frag_sent = [], None, set()
        self.root.after(1000 // FPS, self.loop)

    # ------------------------------------------------ 외부에서 부르는 것
    def sync(self, rows, me, sims):
        """rows: [{id, n, ch, ai, alive, sub, mafia}] — 화면에 있어야 할 캐릭터들."""
        self.me, self.sims = me, set(sims)
        ids = set()
        for r in rows:
            pid = r["id"]
            ids.add(pid)
            a = self.avs.get(pid)
            if a is None or a.ch != r.get("ch"):
                x = a.x if a else self.spawn_x(pid)
                a = Avatar(pid, r["n"], r.get("ch"), x, sim=pid in self.sims, mine=pid == me)
                if not r.get("alive", True):
                    a.die_t = 999
                self.avs[pid] = a
            a.nick, a.sub, a.ai, a.mafia = r["n"], r.get("sub", ""), r.get("ai", False), r.get("mafia", False)
            a.tier = r.get("tier")
            a.sim, a.mine = pid in self.sims, pid == me
            alive = r.get("alive", True)
            if a.alive and not alive:
                a.die_t, a.manual = 0, 0
            elif not a.alive and alive:
                a.die_t, a.y = None, 0.0
        for pid in [p for p in self.avs if p not in ids]:
            self.remove(pid)

    def spawn_x(self, pid):
        h = int(hashlib.md5(str(pid).encode()).hexdigest()[:8], 16)
        _, _, lo, hi = self.zone
        return lo + SIZE / 2 + (h % 10000) / 10000 * max(1, hi - lo - SIZE)

    def set_mode(self, mode, focus=None, order=None):
        """free(자유) · line(한 줄 정렬) · stage(focus 가 가운데) · night(제자리)."""
        self.mode, self.focus = mode, focus
        if order is not None:
            self.order = list(order)

    def compute_zone(self):
        """무대: 채팅창 근처, 인원에 맞는 폭. 왼쪽 끝은 묘지."""
        avs = list(self.avs.values())
        n_alive = sum(a.alive for a in avs)
        self.dead_order = [p for p in self.dead_order if p in self.avs and not self.avs[p].alive]
        for a in avs:
            if not a.alive and a.id not in self.dead_order:
                self.dead_order.append(a.id)
        grave_w = len(self.dead_order) * SIZE * 0.95 + (SIZE * 0.4 if self.dead_order else 0)
        jails = [p for p in self.order if p in self.jail_ids and p in self.avs and self.avs[p].alive] + \
                [p for p in self.jail_ids if p not in self.order and p in self.avs and self.avs[p].alive]
        jail_w = len(jails) * SIZE * 0.95 + SIZE * 0.5 if jails else 0
        live_w = max(SIZE * 3, (n_alive - len(jails)) * GAP * 1.1 + SIZE)
        zw = min(self.W, grave_w + live_w + jail_w)
        want = self.anchor() if self.anchor else self.W / 2
        self.zc = want if self.zc is None else self.zc + (want - self.zc) * 0.08
        x0 = min(max(0.0, self.zc - zw / 2), self.W - zw)
        self.zone = (x0, x0 + zw, x0 + grave_w, x0 + zw - jail_w)
        self.jail_box = (x0 + zw - jail_w, x0 + zw) if jails else None
        for i, pid in enumerate(self.dead_order):
            self.avs[pid].grave_x = x0 + SIZE * 0.5 + i * SIZE * 0.95
        for a in self.avs.values():
            a.jail_x = None
        for i, pid in enumerate(jails):               # 감옥: 묘지 반대편 오른쪽 구석
            self.avs[pid].jail_x = x0 + zw - jail_w + SIZE * 0.5 + SIZE * 0.25 + i * SIZE * 0.95

    def targets(self):
        """대형 모드일 때 생존자별 자리."""
        if self.mode not in ("line", "stage"):
            return {}
        _, _, lo, hi = self.zone
        ids = [p for p in self.order if p in self.avs and self.avs[p].alive and p not in self.jail_ids]
        ids += [p for p in self.avs if p not in ids and self.avs[p].alive and p not in self.jail_ids]
        if not ids:
            return {}
        lo, hi = lo + SIZE * 0.6, hi - SIZE * 0.6
        if self.mode == "stage" and self.focus in ids:
            rest = [p for p in ids if p != self.focus]
            mid = (lo + hi) / 2
            out = {self.focus: mid}
            left, right = rest[:len(rest) // 2], rest[len(rest) // 2:]
            gap_c = GAP * 1.4                      # 가운데 사람 둘레는 넓게
            for side, grp in ((-1, left), (1, right)):
                span = (mid - lo - gap_c) if side < 0 else (hi - mid - gap_c)
                for i, p in enumerate(reversed(grp) if side < 0 else grp):
                    step = min(GAP * 1.05, span / max(1, len(grp)))
                    out[p] = mid + side * (gap_c + i * step)
            return out
        n = len(ids)
        if n == 1:
            return {ids[0]: (lo + hi) / 2}
        step = (hi - lo) / (n - 1)
        return {p: lo + i * step for i, p in enumerate(ids)}

    def remove(self, pid):
        self.avs.pop(pid, None)
        v = self.views.pop(pid, None)
        if v:
            for w in v.values():
                w.destroy()

    def on_pos(self, ps):
        for item in ps or ():
            try:
                pid, xn, face, walk, y = item[:5]
            except Exception:
                continue
            a = self.avs.get(pid)
            if a and pid not in self.sims:
                a.rfx, a.ry = min(1.0, max(0.0, float(xn))), float(y)
                if not walk:
                    a.face = 1 if face > 0 else -1

    def say(self, pid, text, kind="say"):
        a = self.avs.get(pid)
        if a and text:
            a.say(text, kind)

    # ---- 💣 폭탄 이벤트 (밖에서 부름)
    def fx(self, pid, kind, sec=2.5):
        a = self.avs.get(pid)
        if a:
            a.fx, a.fx_until = kind, time.time() + sec

    def drive(self, moves):
        """(방장) AI 이동 지시: pid → (종류, 대상 pid, 기한)."""
        for a in self.avs.values():
            m = moves.get(a.id) if a.sim and a.id != self.me else None
            t = self.avs.get(m[1]) if m else None
            a.drive = (m[0], t.x) if (m and t) else None

    def positions(self):
        return {p: a.x for p, a in self.avs.items() if a.alive}

    def nearest(self, pid, cands, slack=1.3):
        a = self.avs.get(pid)
        if not a:
            return None
        near = [(abs(self.avs[c].x - a.x), c) for c in cands if c in self.avs and self.avs[c].alive]
        near = [n for n in near if n[0] <= self.reach * slack]
        return min(near)[1] if near else None

    def walk(self, d, run=False):
        a = self.avs.get(self.me)
        if a and a.alive and a.jail_x is None:
            a.manual, a.run = d, run
            if a.state != "jump":
                a.state, a.t = "walk", 10 ** 6
            a.face = d

    def stop(self):
        a = self.avs.get(self.me)
        if a and a.manual:
            a.manual, a.run = 0, False
            if a.state == "walk":
                a.state, a.t = "idle", 60
            a.rest_until = time.time() + 20      # 조종한 뒤 잠시는 제자리

    def jump(self):
        a = self.avs.get(self.me)
        if a:
            a.jump()

    def banner(self, title, sub="", color=(255, 255, 255, 255), tint="#000814", dim=0.45, shake=False):
        if getattr(self, "muted", False):                 # ─ 간소화 모드: 화면 연출 없음
            return
        self.banners.append(dict(title=title, sub=sub, color=color, tint=tint, dimv=dim, shake=shake))

    def take_pos(self, now):
        """방송할 내 캐릭터(들) 위치 — 움직이면 0.25초, 가만히 있으면 2초마다."""
        mine = [self.avs[i] for i in self.sims if i in self.avs and self.avs[i].alive]
        if not mine:
            return None
        _, _, lo, hi = self.zone
        msgs = [a.state_msg(lo + SIZE / 2, hi - SIZE / 2) for a in mine]
        changed = any(self.sent.get(m[0]) != tuple(m[1:]) for m in msgs)
        moving = any(m[3] or m[4] for m in msgs)
        gap = 0.25 if moving else 2.0
        if (changed and now - self.last_send > 0.25) or now - self.last_send > gap * (1 if changed else 1.5):
            self.last_send = now
            for m in msgs:
                self.sent[m[0]] = tuple(m[1:])
            return msgs
        return None

    def clear(self):
        for pid in list(self.avs):
            self.remove(pid)
        if self.cur:
            self.cur["dimw"].destroy()
            self.cur["text"].destroy()
            self.cur = None
        self.banners = []

    # ------------------------------------------------ 그리기
    def loop(self):
        try:
            self.frame()
        except Exception:
            import traceback
            traceback.print_exc()
        self.root.after(1000 // FPS, self.loop)

    def check_monitor(self, now):
        """채팅창을 다른 모니터로 옮기면 캐릭터·효과도 그 모니터로."""
        if now - self._mon_t < .5:
            return
        self._mon_t = now
        got = monitor_of(self.root)
        if not got or got == self._mon:
            return
        first = self._mon is None
        self._mon = got
        (mx, my, mw, mh), (wx, wy, ww, wh) = got
        oldW = self.W
        MON.update(x=mx, y=my, w=mw, h=mh)
        self.WP, self.HP = mw, mh
        self.W = mw / SC["v"]
        self.ground = (wy + wh - my) / SC["v"]
        if not first:
            for a in self.avs.values():                         # 같은 비율 자리로
                a.x = max(SIZE / 2, min(self.W - SIZE / 2, a.x * self.W / max(1, oldW)))
            self.zc = None
            if self.ghost:
                self.ghost["x"] = min(self.ghost["x"], self.W - SIZE / 2)
            if self.cur:                                        # 떠 있던 연출은 새 모니터에서 다시
                self.cur["dimw"].destroy()
                self.cur["text"].destroy()
                self.cur = None

    def frame(self, now=None):
        now = now or time.time()
        self.check_monitor(now)
        avs = list(self.avs.values())
        self.compute_zone()
        _, _, lo, hi = self.zone
        tg = self.targets()
        center = (lo + hi) / 2
        for a in avs:
            a.update(lo + SIZE / 2, hi - SIZE / 2, avs, target=tg.get(a.id), freeze=self.mode == "night",
                     center=center)
        for a in avs:
            self.draw(a, now)
        if getattr(self, "muted", False):                 # ─ 간소화: 폭탄·룰렛·감옥·유령 등 바탕화면 효과 전부 숨김
            for k in list(self.extra):
                self._xhide(k)
        else:
            self.draw_extra(now)
            self.draw_ghost(now)
        if getattr(self, "muted", False):
            self.banners.clear()                                # 간소화 전에 줄 서 있던 연출도 버림
            if self.cur:
                self.cur["dimw"].destroy()
                self.cur["text"].destroy()
                self.cur = None
        self.step_banner(now)
        if WIN and now - self.last_top > 1.5 and not self.cur:
            self.last_top = now
            for v in self.views.values():
                for w in v.values():
                    w.raise_top()

    def views_of(self, a):
        v = self.views.get(a.id)
        if v is None:
            v = self.views[a.id] = dict(shadow=Win(self.root, cursor="", clickthrough=True),
                                        body=Win(self.root), label=Win(self.root, cursor="", clickthrough=True))
            v["body"].bind("<Button-1>", lambda e, pid=a.id: self.on_click and self.on_click(pid))
            self._refocus_soon()
        return v

    def _refocus_soon(self):
        if self.refocus:
            self.root.after(30, self.refocus)
            self.root.after(250, self.refocus)

    def body_image(self, a):
        """(키, 그림 만드는 함수)"""
        if a.die_t is None:
            name, flip, sx, sy, ang, dy = a.pose()
            if name not in a.imgs:
                name = "서있기"
            return ("live", a.ch, name, flip, sx, sy, ang), (lambda: transform(a.imgs[name], flip, sx, sy, ang)), dy
        t = a.die_t
        # 1) 놀라서 톡 튀어 오름 → 2) 땅 속으로 꺼짐(세로로 줄며 흐려짐) → 3) 무덤이 솟아남
        if t < self.DIE_JUMP:
            hop = math.sin(t / self.DIE_JUMP * math.pi) * 18
        else:
            hop = 0
        sink = 0.0 if t < self.DIE_JUMP else min(1.0, (t - self.DIE_JUMP) / (self.DIE_SINK - self.DIE_JUMP))
        rise = 0.0 if t < self.TOMB_START else min(1.0, (t - self.TOMB_START) / self.TOMB_RISE)
        if rise < 1:
            rise_s = rise * 1.12 if rise < .8 else 1.12 - (rise - .8) / .2 * .12   # 살짝 튀어 오름
        else:
            rise_s = 1.0
        if t >= self.TOMB_START:
            sink = 1.0
        key = ("dead", a.ch, a.face > 0, round(sink, 2), round(rise_s, 2))

        def make():
            parts = []
            if sink < 1:
                fr = "놀람" if "놀람" in a.imgs else "서있기"
                c = transform(a.imgs[fr], a.face > 0, 1, max(0.02, 1 - sink))
                if sink > 0:
                    al = c.getchannel("A").point(lambda v: int(v * (1 - sink * 0.85)))
                    c.putalpha(al)
                parts.append(c)
            if rise_s > 0:
                tb = tomb_img()
                parts.append(tb.resize((tb.width, max(1, int(tb.height * rise_s))), Image.BILINEAR))
            if not parts:
                return Image.new("RGBA", (1, 1), (0, 0, 0, 0))
            w = max(p.width for p in parts)
            h = max(p.height for p in parts)
            out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            for p in reversed(parts):           # 무덤이 뒤, 꺼지는 캐릭터가 앞
                out.alpha_composite(p, ((w - p.width) // 2, h - p.height))
            return out
        return key, make, hop

    def draw(self, a, now):
        v = self.views_of(a)
        key, make, dy = self.body_image(a)
        v["body"].image(key, make)
        bw, bh = v["body"].size
        S = SC["v"]
        cx, bottom = a.x * S, (self.ground - a.y - dy) * S
        v["body"].place(cx - bw / 2, bottom - bh + px(2))
        if not isinstance(self._shadow, dict):
            self._shadow = {}
        lvl = TIER_ORDER.index(a.tier) if a.tier in TIER_ORDER else -1
        frame = int(now * 8) % 24 if lvl >= 4 else 0
        bt = now - getattr(a, "say_t", -99)
        burst = int(bt / .1) if (lvl >= 5 and bt < .6) else -1
        skey = (a.tier, frame, burst)
        if skey not in self._shadow:
            if len(self._shadow) > 300:
                self._shadow.clear()
            self._shadow[skey] = aura_img(a.tier, frame, burst)
        if a.alive:
            v["shadow"].image(("s",) + skey, lambda: self._shadow[skey])
            sw, sh = v["shadow"].size
            ring_h = ground_shadow(a.tier).height if (lvl >= 4 or burst >= 0) else sh
            v["shadow"].place(cx - sw / 2, self.ground * S - sh + ring_h / 2 - px(3))
        else:
            v["shadow"].image("none", lambda: Image.new("RGBA", (1, 1), (0, 0, 0, 0)))
        bub = a.bubble if now < a.bubble_until else ""
        ph_ = (now + (hash(a.id) % 7) * .5) % 4.5                 # 4.5초마다 이름표에 빛줄기
        shine = int(ph_ / .7 * 7) if (ph_ < .7 and a.tier in ("blue", "purple", "star") and a.alive) else -1
        lkey = (a.nick, a.sub, a.mine, a.alive, a.ai, a.mafia, bub, a.bubble_kind if bub else "", a.tier, shine)

        def mk():
            parts = ([bubble_img(bub, a.bubble_kind, a.tier)] if bub else []) + \
                    [name_tag(a.nick, a.sub, a.mine, not a.alive, a.ai, a.mafia, a.tier, shine)]
            w = max(i.width for i in parts)
            h = sum(i.height for i in parts) - px(6) * (len(parts) - 1)
            out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            y = 0
            for i in parts:
                out.alpha_composite(i, ((w - i.width) // 2, y))
                y += i.height - px(6)
            return out
        v["label"].image(lkey, mk)
        lw, lh = v["label"].size
        top = (self.ground - a.y - dy) * S - (bh if a.alive else px(SIZE)) + px(14)
        v["label"].place(min(max(0, cx - lw / 2), self.WP - lw), top - lh)

    # ------------------------------------------------ 👻 유령 놀이
    def set_ghost(self, on, frags=()):
        """on: 내가 죽었고 게임 중. frags: [{id, x, y}] (0~1 비율)."""
        if not on:
            if self.ghost:
                self.ghost = None
                self._xhide("ghost")
            for k in [k for k in self.extra if k.startswith("frag")]:
                self._xhide(k)
            self.frags = []
            return
        if self.ghost is None:
            a = self.avs.get(self.me)
            lo, hi = self.zone[0], self.zone[1]
            self.ghost = dict(x=(a.x if a else (lo + hi) / 2), y=self.ground - SIZE * 1.6, keys=set(), face=1,
                              t0=time.time())
        self.frags = list(frags)

    def ghost_key(self, k, press):
        """k: left/right/up/down."""
        if not self.ghost:
            return False
        (self.ghost["keys"].add if press else self.ghost["keys"].discard)(k)
        if k in ("left", "right"):
            self.ghost["face"] = 1 if k == "right" else -1
        return True

    def frag_pos(self, f):
        top = 70
        return f["x"] * self.W, top + f["y"] * max(100, self.ground - SIZE * 1.2 - top)

    def draw_ghost(self, now):
        gh = self.ghost
        if not gh:
            return
        S = SC["v"]
        ks = gh["keys"]
        sp = 7.5
        gh["x"] = max(SIZE / 2, min(self.W - SIZE / 2, gh["x"] + sp * (("right" in ks) - ("left" in ks))))
        gh["y"] = max(SIZE, min(self.ground - SIZE * .4, gh["y"] + sp * (("down" in ks) - ("up" in ks))))
        a = self.avs.get(self.me)
        if not a or "서있기" not in a.imgs:
            return
        w = self._xwin("ghost")
        w.image(("ghost", a.ch, gh["face"] > 0), lambda: ghost_img(a.imgs["서있기"], gh["face"] > 0))
        gw, gh_ = w.size
        bob = math.sin((now - gh["t0"]) * 2.4) * 6
        w.place(gh["x"] * S - gw / 2, (gh["y"] + bob) * S - gh_ / 2)
        w.set_alpha(200 + 40 * math.sin(now * 3))
        live = set()
        for f in self.frags:
            k = f"frag{f['id']}"
            live.add(k)
            fx, fy = self.frag_pos(f)
            if f["id"] not in self._frag_sent and math.hypot(fx - gh["x"], fy - gh["y"]) < SIZE * .55:
                self._frag_sent.add(f["id"])
                if self.frag_cb:
                    self.frag_cb(f["id"])
            if f["id"] in self._frag_sent:
                self._xhide(k)
                continue
            fw = self._xwin(k)
            ph = int(now * 6 + f["id"]) % 8
            fw.image(("frag", ph), lambda ph=ph: frag_img(ph))
            iw, ih = fw.size
            fw.place(fx * S - iw / 2, (fy + math.sin(now * 2 + f["id"]) * 4) * S - ih / 2)
        for k in [k for k in self.extra if k.startswith("frag") and k not in live]:
            self._xhide(k)

    def _xwin(self, key, click=True):
        w = self.extra.get(key)
        if w is None:
            w = self.extra[key] = Win(self.root, cursor="", clickthrough=click)
            self._refocus_soon()
        return w

    def _xhide(self, key):
        w = self.extra.pop(key, None)
        if w:
            w.destroy()

    def draw_extra(self, now):
        S = SC["v"]
        # 폭탄: 든 사람 머리 위, 불꽃 깜빡임이 점점 빨라짐
        b = self.bomb
        a = self.avs.get(b[0]) if b else None
        if a and a.alive:
            fz = b[1]
            period = max(0.07, 0.5 - 0.43 * fz)
            on = int(now / period) % 2 == 0
            w = self._xwin("bomb")
            w.image(("bomb", on), lambda: bomb_img(on))
            bw, bh = w.size
            top = (self.ground - a.y - SIZE - 6) * S
            jig = (math.sin(now * 40) * 1.5 * fz) * S
            w.place(a.x * S - bw / 2 + jig, top - bh - px(20))
        else:
            self._xhide("bomb")
        # 건넬 수 있는 대상 강조
        h = self.avs.get(self.hl) if self.hl else None
        if h and h.alive:
            w = self._xwin("ring")
            w.image("ring", ring_img)
            rw, rh = w.size
            w.place(h.x * S - rw / 2, self.ground * S - rh / 2 - px(2))
            w.set_alpha(150 + 100 * abs(math.sin(now * 6)))
        else:
            self._xhide("ring")
        # 감옥 창살
        jb = getattr(self, "jail_box", None)
        if jb:
            w = self._xwin("cage")
            cw, ch = jb[1] - jb[0], SIZE * 1.2
            w.image(("cage", round(cw)), lambda: cage_img(cw, ch))
            w.place(jb[0] * S, (self.ground - ch) * S + px(2))
            w.raise_top()
        else:
            self._xhide("cage")
        # 룰렛: 모든 PC 가 같은 칸에서 멈춤 (방장이 정한 결과 + 회전 시작 시각)
        if self.roul:
            info, t0 = self.roul
            slots = info["slots"]
            tot = sum(s_[2] for s_ in slots)
            if t0 is None:
                ang, lab = (now * 40) % 360, info.get("label", "룰렛")
            else:
                i = info["res"]
                start = sum(s_[2] for s_ in slots[:i]) / tot * 360
                mid = start + slots[i][2] / tot * 180
                final = 360 * 6 - mid                       # 결과 칸이 바늘(위)에 오도록
                e = min(1.0, (now - t0) / 4.0)
                ang = final * (1 - (1 - e) ** 3)
                lab = slots[i][1] if e >= 1 else "두구두구…"
            w = self._xwin("roul")
            w.image(("roul", round(ang / 2) * 2, lab), lambda: wheel_img(slots, ang, lab))
            ww, wh = w.size
            lo, hi = self.zone[0], self.zone[1]
            w.place((lo + hi) / 2 * S - ww / 2, (self.ground - SIZE) * S - wh - px(60))
            w.raise_top()
        else:
            self._xhide("roul")

    # ------------------------------------------------ 전체 화면 글자
    IN, HOLD, OUT = 0.7, 1.6, 0.8

    def step_banner(self, now):
        if self.cur is None and self.banners:
            b = self.banners.pop(0)
            text = Win(self.root, cursor="", clickthrough=True)
            text.alpha = 0
            text.show(banner_img(b["title"], b["sub"], b["color"]))
            tw, th = text.size
            text.place((self.WP - tw) / 2, (self.HP - th) / 2 - self.HP * 0.08)
            dim = Dim(self.root, self.WP, self.HP, b["tint"])
            text.raise_top()
            self._refocus_soon()
            self.cur = dict(b, text=text, dimw=dim, t0=now)
        c = self.cur
        if not c:
            return
        t = now - c["t0"]
        if t < self.IN:
            e = t / self.IN
        elif t < self.IN + self.HOLD:
            e = 1.0
        elif t < self.IN + self.HOLD + self.OUT:
            e = 1 - (t - self.IN - self.HOLD) / self.OUT
        else:
            c["text"].destroy()
            c["dimw"].destroy()
            self.cur = None
            return
        e = e * e * (3 - 2 * e)                  # 부드럽게
        c["dimw"].set_alpha(e * c["dimv"])
        c["text"].set_alpha(e * 255)
        if c.get("shake"):                       # 💥 짧은 흔들림
            tw, th = c["text"].size
            amp = max(0.0, 1 - t / 0.9) * 18
            c["text"].place((self.WP - tw) / 2 + random.uniform(-amp, amp),
                            (self.HP - th) / 2 - self.HP * 0.08 + random.uniform(-amp, amp))


def composite(desk, bg=(58, 92, 120), w=None, h=None):
    """점검용: FakeWin 들을 바탕화면 그림 한 장으로 합친다."""
    W, H = w or desk.WP, h or desk.HP
    out = Image.new("RGBA", (W, H), bg + (255,))
    d = ImageDraw.Draw(out)
    gy = int(desk.ground * SC["v"])
    d.rectangle((0, gy, W, H), fill=(28, 30, 38, 255))          # 작업표시줄
    for w_ in FakeWin.all:
        if isinstance(w_, Dim):
            if w_.alpha > 0:
                col = tuple(int(w_.color[i:i + 2], 16) for i in (1, 3, 5))
                layer = Image.new("RGBA", (W, H), col + (int(255 * w_.alpha),))
                out.alpha_composite(layer)
            continue
        if w_.im is None or w_.pos is None:
            continue
        im = w_.im
        if w_.alpha < 255:
            im = im.copy()
            im.putalpha(im.getchannel("A").point(lambda v, a=w_.alpha: v * a // 255))
        x, y = w_.pos
        if x > W or y > H or x + im.width < 0 or y + im.height < 0:
            continue
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        layer.paste(im, (x, y))
        out.alpha_composite(layer)
    return out
