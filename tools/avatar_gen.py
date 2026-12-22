"""The twenty ready-made faces, drawn from code.

Run it to regenerate the avatars in app/src/main/res/drawable-nodpi:

    python3 tools/avatar_gen.py            # writes a contact sheet
    python3 tools/avatar_gen.py --write    # writes the avatar PNGs into the app

One style, one set of shapes, twenty people: young, men and women, each on its own flat colour so
a face is recognisable at a glance. Images rather than in-app drawing, because they must look the
same on every phone and cost nothing to show.
"""

from PIL import Image, ImageDraw
import math

S = 4
W = 512 * S

SKIN = [(247, 214, 187), (238, 195, 160), (222, 172, 132), (198, 143, 100), (166, 111, 72), (128, 82, 52)]
HAIR = [(30, 24, 22), (46, 32, 26), (70, 48, 34), (96, 64, 42), (38, 28, 32)]
SHIRT = [(46, 148, 140), (58, 116, 176), (176, 92, 96), (120, 96, 168), (196, 138, 74), (72, 152, 104), (86, 92, 120)]
BGCOL = {"teal": (18, 62, 63), "mint": (19, 70, 61), "indigo": (30, 38, 72),
         "plum": (56, 34, 62), "sand": (62, 50, 36), "slate": (32, 48, 60),
         "olive": (44, 56, 34), "wine": (66, 30, 44), "steel": (34, 56, 72),
         "cocoa": (58, 42, 34), "forest": (24, 56, 44), "dusk": (44, 36, 70),
         "clay": (68, 44, 40), "lagoon": (20, 52, 66), "moss": (34, 52, 38),
         "berry": (58, 32, 52), "denim": (30, 44, 68), "ember": (72, 44, 32)}


def E(d, cx, cy, rx, ry, fill, outline=None, width=0):
    d.ellipse([(cx - rx) * S, (cy - ry) * S, (cx + rx) * S, (cy + ry) * S], fill=fill, outline=outline, width=width * S)


def R(d, x0, y0, x1, y1, fill, radius=0):
    d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], radius=radius * S, fill=fill)


def arc(d, x0, y0, x1, y1, start, end, fill, width):
    d.arc([x0 * S, y0 * S, x1 * S, y1 * S], start, end, fill=fill, width=int(width * S))


def shade(c, f):
    return tuple(max(0, min(255, int(v * f))) for v in c)


def torso(d, shirt, skin):
    # One smooth shape: a wide ellipse whose top edge becomes the shoulder line.
    E(d, 256, 700, 268, 300, shirt)
    R(d, 226, 330, 286, 430, shade(skin, 0.93), radius=22)
    E(d, 256, 344, 40, 16, shade(skin, 0.86))
    E(d, 256, 436, 74, 30, shade(shirt, 0.88))


def head(d, skin):
    E(d, 256, 252, 116, 130, skin)
    E(d, 142, 262, 14, 20, skin)
    E(d, 370, 262, 14, 20, skin)


def features(d, skin, hair, glasses=False, blush=True):
    eye_y = 248
    for sx in (-1, 1):
        cx = 256 + sx * 45
        E(d, cx, eye_y, 18, 20, (253, 252, 250))
        E(d, cx, eye_y + 2, 10, 11, (72, 50, 38))
        E(d, cx, eye_y + 3, 5, 6, (26, 20, 18))
        E(d, cx - 3.6, eye_y - 3, 3.0, 3.0, (255, 255, 255))
        arc(d, cx - 19, eye_y - 22, cx + 19, eye_y + 6, 195, 345, shade(hair, 1.0), 4.5)
        arc(d, cx - 22, eye_y - 44, cx + 22, eye_y - 20, 205, 335, shade(hair, 0.92), 7)
    arc(d, 249, 268, 263, 288, 25, 155, shade(skin, 0.80), 4.5)
    # A small open smile, teeth on the upper half only.
    E(d, 256, 316, 27, 18, (98, 50, 50))
    d.pieslice([(256 - 27) * S, (316 - 18) * S, (256 + 27) * S, (316 + 18) * S], 180, 360, fill=(252, 250, 248))
    E(d, 256, 326, 14, 6, (176, 92, 92))
    for sx in (-1, 1):
        arc(d, 256 + sx * 24 - 12, 300, 256 + sx * 24 + 12, 324,
            20 if sx > 0 else 160, 160 if sx > 0 else 300, shade(skin, 0.82), 3.5)
    if blush:
        for sx in (-1, 1):
            E(d, 256 + sx * 76, 296, 19, 12, shade(skin, 0.90))
    if glasses:
        for sx in (-1, 1):
            cx = 256 + sx * 45
            d.ellipse([(cx - 28) * S, (eye_y - 24) * S, (cx + 28) * S, (eye_y + 24) * S],
                      outline=(28, 30, 34), width=int(3.6 * S))
        R(d, 236, eye_y - 2, 276, eye_y + 2, (28, 30, 34))


def hair_short(d, h):
    # A cap over the top of the head, with a rounded hairline instead of a straight band.
    d.pieslice([(256 - 118) * S, (252 - 148) * S, (256 + 118) * S, (252 + 14) * S], 180, 360, fill=h)
    E(d, 256, 174, 100, 26, h)
    E(d, 140, 206, 15, 40, h)
    E(d, 372, 206, 15, 40, h)
    E(d, 306, 160, 54, 26, h)


def hair_fade(d, h):
    # Short at the sides, a crisp line at the top: a fresh cut, not a bowl.
    d.pieslice([(256 - 112) * S, (252 - 140) * S, (256 + 112) * S, (252 + 10) * S], 180, 360, fill=h)
    E(d, 256, 166, 92, 22, h)
    R(d, 148, 186, 186, 226, h, radius=10)
    R(d, 326, 186, 364, 226, h, radius=10)


def hair_curly(d, h):
    for i in range(12):
        a = math.pi * (i / 11.0)
        cx = 256 - math.cos(a) * 104
        cy = 176 - math.sin(a) * 66
        E(d, cx, cy, 30, 28, h)
    E(d, 256, 140, 92, 40, h)


def hair_afro(d, h):
    for (cx, cy, r) in [(256, 126, 88), (180, 152, 52), (332, 152, 52), (152, 204, 42), (360, 204, 42), (210, 112, 48), (302, 112, 48)]:
        E(d, cx, cy, r, r, h)


def hair_bun(d, h):
    d.pieslice([(256 - 116) * S, (252 - 140) * S, (256 + 116) * S, (252 + 30) * S], 180, 360, fill=h)
    E(d, 256, 112, 40, 40, h)
    R(d, 240, 138, 272, 158, h, radius=12)


def hair_ponytail(d, h):
    d.pieslice([(256 - 116) * S, (252 - 138) * S, (256 + 116) * S, (252 + 24) * S], 180, 360, fill=h)
    E(d, 352, 180, 36, 48, h)
    E(d, 364, 244, 26, 58, h)


def hair_long_back(d, h):
    # The mass behind the head, drawn before it, so the hair falls on both sides without edges.
    E(d, 256, 300, 150, 198, h)


def hair_long(d, h):
    d.pieslice([(256 - 122) * S, (252 - 142) * S, (256 + 122) * S, (252 + 40) * S], 180, 360, fill=h)
    E(d, 256, 150, 108, 42, h)
    # a soft sweep across the forehead
    E(d, 300, 176, 62, 30, h)


def hair_wavy(d, h):
    d.pieslice([(256 - 122) * S, (252 - 146) * S, (256 + 122) * S, (252 + 30) * S], 180, 360, fill=h)
    E(d, 152, 236, 36, 62, h)
    E(d, 360, 236, 36, 62, h)
    E(d, 256, 146, 104, 42, h)
    R(d, 128, 196, 186, 262, h, radius=26)


def cap(d, col, brim):
    d.pieslice([(256 - 120) * S, (252 - 142) * S, (256 + 120) * S, (252 + 26) * S], 180, 360, fill=col)
    R(d, 136, 166, 376, 200, col, radius=14)
    # a short brim, the way a cap is worn forward
    R(d, 300, 186, 402, 206, brim, radius=10)


def hijab(d, col, skin, shirt):
    # The shirt stays visible under the drape, so the person still reads as a person.
    E(d, 256, 700, 268, 300, shirt)
    # The drape: an oval around the face, ending above the shoulders.
    E(d, 256, 296, 148, 176, col)
    R(d, 108, 296, 404, 430, col, radius=54)
    # The face inside it, then a soft cap over the forehead that follows the head's curve.
    E(d, 256, 252, 108, 122, skin)
    d.pieslice([(256 - 146) * S, (252 - 168) * S, (256 + 146) * S, (252 + 88) * S], 190, 350, fill=shade(col, 1.10))
    # A shadow where the drape meets the chin.
    E(d, 256, 372, 60, 14, shade(col, 0.9))


def build(spec):
    img = Image.new("RGB", (W, W), spec["bg"])
    d = ImageDraw.Draw(img)
    top, bottom = spec["bg"], shade(spec["bg"], 1.18)
    for y in range(512):
        f = y / 511.0
        col = tuple(int(top[i] + (bottom[i] - top[i]) * f) for i in range(3))
        d.rectangle([0, y * S, W, (y + 1) * S], fill=col)

    skin, hair, shirt = spec["skin"], spec["hair"], spec["shirt"]
    style = spec["hair_style"]

    if style == "hijab":
        hijab(d, spec["hijab"], skin, shirt)
        features(d, skin, spec["hijab"], glasses=spec.get("glasses", False))
        return img.resize((512, 512), Image.LANCZOS)

    torso(d, shirt, skin)
    if style == "long":
        hair_long_back(d, hair)
    head(d, skin)
    if style == "short":
        hair_short(d, hair)
    elif style == "fade":
        hair_fade(d, hair)
    elif style == "curly":
        hair_curly(d, hair)
    elif style == "afro":
        hair_afro(d, hair)
    elif style == "bun":
        hair_bun(d, hair)
    elif style == "ponytail":
        hair_ponytail(d, hair)
    elif style == "long":
        hair_long(d, hair)
    elif style == "wavy":
        hair_wavy(d, hair)
    elif style == "cap":
        cap(d, spec["cap"], shade(spec["cap"], 0.78))
    features(d, skin, hair, glasses=spec.get("glasses", False))
    return img.resize((512, 512), Image.LANCZOS)


SPECS = [
    dict(bg=BGCOL["teal"], skin=SKIN[1], hair=HAIR[0], shirt=SHIRT[0], hair_style="short"),
    dict(bg=BGCOL["indigo"], skin=SKIN[3], hair=HAIR[1], shirt=SHIRT[1], hair_style="curly"),
    dict(bg=BGCOL["sand"], skin=SKIN[2], hair=HAIR[2], shirt=SHIRT[4], hair_style="cap", cap=(40, 152, 144)),
    dict(bg=BGCOL["plum"], skin=SKIN[0], hair=HAIR[3], shirt=SHIRT[2], hair_style="long"),
    dict(bg=BGCOL["mint"], skin=SKIN[2], hair=HAIR[0], shirt=SHIRT[5], hair_style="bun"),
    dict(bg=BGCOL["slate"], skin=SKIN[3], hair=HAIR[0], shirt=SHIRT[3], hair_style="hijab", hijab=(32, 92, 102)),
    dict(bg=BGCOL["steel"], skin=SKIN[4], hair=HAIR[0], shirt=SHIRT[6], hair_style="fade"),
    dict(bg=BGCOL["wine"], skin=SKIN[1], hair=HAIR[2], shirt=SHIRT[0], hair_style="ponytail"),
    dict(bg=BGCOL["forest"], skin=SKIN[5], hair=HAIR[4], shirt=SHIRT[4], hair_style="afro"),
    dict(bg=BGCOL["cocoa"], skin=SKIN[2], hair=HAIR[1], shirt=SHIRT[1], hair_style="hijab", hijab=(108, 76, 116)),
    dict(bg=BGCOL["olive"], skin=SKIN[1], hair=HAIR[1], shirt=SHIRT[3], hair_style="short", glasses=True),
    dict(bg=BGCOL["dusk"], skin=SKIN[4], hair=HAIR[0], shirt=SHIRT[5], hair_style="wavy"),
    dict(bg=BGCOL["clay"], skin=SKIN[2], hair=HAIR[0], shirt=SHIRT[2], hair_style="short"),
    dict(bg=BGCOL["lagoon"], skin=SKIN[0], hair=HAIR[2], shirt=SHIRT[6], hair_style="long"),
    dict(bg=BGCOL["moss"], skin=SKIN[3], hair=HAIR[4], shirt=SHIRT[1], hair_style="curly", glasses=True),
    dict(bg=BGCOL["berry"], skin=SKIN[2], hair=HAIR[0], shirt=SHIRT[4], hair_style="hijab", hijab=(38, 74, 96)),
    dict(bg=BGCOL["denim"], skin=SKIN[5], hair=HAIR[0], shirt=SHIRT[0], hair_style="fade"),
    dict(bg=BGCOL["ember"], skin=SKIN[1], hair=HAIR[3], shirt=SHIRT[3], hair_style="bun"),
    dict(bg=BGCOL["teal"], skin=SKIN[4], hair=HAIR[1], shirt=SHIRT[5], hair_style="short"),
    dict(bg=BGCOL["plum"], skin=SKIN[0], hair=HAIR[4], shirt=SHIRT[2], hair_style="ponytail"),
]

if __name__ == "__main__":
    import sys
    if "--write" in sys.argv:
        import os
        target = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app", "src", "main", "res", "drawable-nodpi")
        for i, spec in enumerate(SPECS, start=1):
            build(spec).save(os.path.join(target, "avatar_%d.png" % i), optimize=True)
        print("wrote", len(SPECS), "avatars to", target)
        raise SystemExit(0)
    out = "/downloads/avatar_sheet.png"
    imgs = [build(s) for s in SPECS]
    cols = 5
    rows = (len(imgs) + cols - 1) // cols
    sheet = Image.new("RGB", (512 * cols, 512 * rows), (18, 18, 22))
    for i, im in enumerate(imgs):
        sheet.paste(im, ((i % cols) * 512, (i // cols) * 512))
    sheet.resize((1200, int(1200 * rows / cols)), Image.LANCZOS).save(out)
    print("wrote", out)
