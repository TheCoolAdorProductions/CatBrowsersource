#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Draw the original Cat Browser icon and export all bundled sizes."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent
SIZE = 1024
SCALE = 3
W = SIZE * SCALE

INK = (26, 20, 71, 255)
ORANGE = (255, 180, 84, 255)
ORANGE_SHADE = (241, 139, 56, 255)
CREAM = (255, 244, 220, 255)
PINK = (255, 143, 163, 255)
WHITE = (255, 255, 255, 255)
GOLD = (255, 213, 128, 255)


def s(value):
    return int(round(value * SCALE))


def box(x0, y0, x1, y1):
    return (s(x0), s(y0), s(x1), s(y1))


def line(draw, points, fill, width):
    scaled = [(s(x), s(y)) for x, y in points]
    draw.line(scaled, fill=fill, width=s(width), joint="curve")
    radius = width / 2
    for x, y in scaled:
        draw.ellipse((x - s(radius), y - s(radius), x + s(radius), y + s(radius)), fill=fill)


def polygon(draw, points, fill, outline=None, width=0):
    scaled = [(s(x), s(y)) for x, y in points]
    draw.polygon(scaled, fill=fill)
    if outline and width:
        draw.line(scaled + [scaled[0]], fill=outline, width=s(width), joint="curve")
        radius = width / 2
        for x, y in scaled:
            draw.ellipse(
                (x - s(radius), y - s(radius), x + s(radius), y + s(radius)), fill=outline
            )


def build_master():
    # Rounded-square background with a diagonal indigo-to-violet gradient.
    bg = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    grad = Image.new("RGBA", (W, W))
    gd = ImageDraw.Draw(grad)
    top = (104, 78, 255)
    bottom = (27, 19, 77)
    for y in range(W):
        t = y / max(1, W - 1)
        # Warm the upper-left by blending toward the violet top colour.
        r = int(top[0] * (1 - t) + bottom[0] * t)
        g = int(top[1] * (1 - t) + bottom[1] * t)
        b = int(top[2] * (1 - t) + bottom[2] * t)
        gd.line([(0, y), (W, y)], fill=(r, g, b, 255))
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, W - 1), radius=s(228), fill=255)
    bg.paste(grad, (0, 0), mask)

    # Soft glow behind the cat.
    glow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse(box(120, 60, 904, 880), fill=(255, 180, 84, 66))
    glow = glow.filter(ImageFilter.GaussianBlur(s(70)))
    bg.alpha_composite(Image.composite(glow, Image.new("RGBA", (W, W)), mask))

    # Browser-tab motif behind the ears: a frosted rounded tab.
    tab = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    td = ImageDraw.Draw(tab)
    td.rounded_rectangle(box(138, 118, 886, 892), radius=s(150), fill=(255, 255, 255, 24))
    td.rounded_rectangle(
        box(138, 118, 886, 892), radius=s(150), outline=(255, 255, 255, 74), width=s(12)
    )
    td.line([(s(260), s(882)), (s(764), s(882))], fill=(255, 255, 255, 58), width=s(12))
    bg.alpha_composite(tab)

    d = ImageDraw.Draw(bg)

    # Ears (ink outline first, then orange fill, then pink inner ear).
    left_ear = [(188, 450), (244, 138), (470, 318)]
    right_ear = [(554, 318), (780, 138), (836, 450)]
    for ear in (left_ear, right_ear):
        polygon(d, ear, ORANGE, INK, 34)
    polygon(d, [(250, 366), (270, 228), (396, 326)], PINK)
    polygon(d, [(628, 326), (754, 228), (774, 366)], PINK)

    # Head with a thick, friendly ink outline.
    d.ellipse(box(148, 286, 876, 874), fill=INK)
    d.ellipse(box(178, 316, 846, 844), fill=ORANGE)

    # Forehead stripes in a darker orange.
    for x0, x1, y0, y1 in ((438, 470, 332, 408), (494, 526, 322, 398), (550, 582, 332, 408)):
        d.rounded_rectangle(box(x0, y0, x1, y1), radius=s(16), fill=ORANGE_SHADE)

    # Cream muzzle and cheeks.
    d.ellipse(box(294, 594, 730, 836), fill=CREAM)
    d.ellipse(box(390, 606, 634, 786), fill=(255, 250, 236, 255))

    # Eyes: large dark ovals with warm and white catchlights.
    for cx in (365, 659):
        d.ellipse(box(cx - 64, 498, cx + 64, 646), fill=INK)
        d.ellipse(box(cx - 42, 528, cx + 42, 620), fill=(55, 37, 120, 255))
        d.ellipse(box(cx - 30, 540, cx + 26, 596), fill=GOLD)
        d.ellipse(box(cx - 12, 548, cx + 22, 582), fill=INK)
        d.ellipse(box(cx - 30, 526, cx - 4, 552), fill=WHITE)

    # Nose and mouth.
    polygon(d, [(470, 650), (554, 650), (512, 704)], PINK, INK, 18)
    line(d, [(512, 704), (512, 742)], INK, 20)
    d.arc(box(432, 692, 514, 778), start=358, end=92, fill=INK, width=s(20))
    d.arc(box(510, 692, 592, 778), start=88, end=182, fill=INK, width=s(20))

    # Whiskers.
    for y, dx in ((682, 0), (730, 10)):
        line(d, [(316, y), (196, y - 28 + dx)], INK, 18)
        line(d, [(708, y), (828, y - 28 + dx)], INK, 18)

    # Restore the outer rounded-square alpha mask.
    final_mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(final_mask).rounded_rectangle((0, 0, W - 1, W - 1), radius=s(228), fill=255)
    bg.putalpha(final_mask)
    return bg.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    master = build_master()
    master.save(ROOT / "icon-master.png", optimize=True)

    icon_dir = ROOT / "icons"
    icon_dir.mkdir(exist_ok=True)
    for size in (16, 22, 24, 32, 48, 64, 96, 128, 256, 512, 1024):
        master.resize((size, size), Image.Resampling.LANCZOS).save(
            icon_dir / f"catbrowser-{size}.png", optimize=True
        )

    for extension in ("cat-start", "cat-tools"):
        extension_icons = ROOT.parent / "extensions" / extension / "icons"
        extension_icons.mkdir(parents=True, exist_ok=True)
        for size in (48, 96):
            master.resize((size, size), Image.Resampling.LANCZOS).save(
                extension_icons / f"icon-{size}.png", optimize=True
            )


if __name__ == "__main__":
    main()
