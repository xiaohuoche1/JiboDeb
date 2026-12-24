#!/usr/bin/env python3
"""
gen_icon.py —— 在 CI 里生成 JiboDeb 的 App 图标

为什么不把 PNG 提交进仓库：
    二进制文件经 API 逐字节上传容易出「等长错字」（base64 转写时字符被替换），
    校验成本高。改成「提交生成器，CI 里现算」，仓库里只有代码，可复现。

设计：
    深蓝渐变底 + 右上青色光晕 + 三层白色卡片（暗示多个包）
    + 三条深蓝横线（control / data / md5sums）+ 右下白色向右导出箭头

用法：
    python3 tools/gen_icon.py --out assets/icons
"""

import argparse
import math
import os
import sys

try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.stderr.write("[x] 需要 Pillow：pip install pillow\n")
    sys.exit(2)

# 颜色
BG_TOP = (10, 24, 52)
BG_BOT = (21, 71, 155)
ACCENT = (52, 214, 255)
CARD_HI = (244, 249, 255)
CARD_LO = (186, 212, 242)
INK = (36, 86, 143)
WHITE = (255, 255, 255)

SS = 3  # 超采样倍数


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def draw(size):
    """绘制一张 RGBA 图，返回 PIL Image"""
    n = size * SS
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    px = img.load()

    # ---- 背景竖向渐变 + 右上光晕 ----
    for y in range(n):
        v = y / n
        base = lerp(BG_TOP, BG_BOT, v)
        for x in range(n):
            u = x / n
            # 光晕
            gd = math.hypot(u - 0.88, v - 0.10)
            k = max(0.0, 1.0 - gd / 0.45) ** 2 * 0.60
            c = lerp(base, ACCENT, k)
            px[x, y] = (c[0], c[1], c[2], 255)

    d = ImageDraw.Draw(img)

    def rr(x0, y0, x1, y1, r, fill):
        """圆角矩形（坐标为 0..1 归一）"""
        d.rounded_rectangle(
            [int(x0 * n), int(y0 * n), int(x1 * n), int(y1 * n)],
            radius=int(r * n), fill=fill)

    # ---- 三层卡片 ----
    layers = [
        (0.185, 0.305, 0.815, 0.735, 0.060, 0.34),
        (0.220, 0.265, 0.780, 0.680, 0.055, 0.66),
        (0.255, 0.225, 0.745, 0.615, 0.050, 1.00),
    ]
    for x0, y0, x1, y1, r, alpha in layers:
        # 层内竖向渐变：先画纯色底，再用半透明覆盖
        col = lerp(CARD_HI, CARD_LO, 0.35)
        overlay = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        od.rounded_rectangle(
            [int(x0 * n), int(y0 * n), int(x1 * n), int(y1 * n)],
            radius=int(r * n),
            fill=(col[0], col[1], col[2], int(alpha * 255)))
        img = Image.alpha_composite(img, overlay)
        px = img.load()
        d = ImageDraw.Draw(img)

    # ---- 三条横线（control / data / md5sums）----
    lw = 0.024
    lines = [
        (0.335, 0.335, 0.665),
        (0.335, 0.398, 0.590),
        (0.335, 0.461, 0.510),
    ]
    for x0, y, x1 in lines:
        d.rounded_rectangle(
            [int(x0 * n), int((y - lw) * n), int(x1 * n), int((y + lw) * n)],
            radius=int(lw * n), fill=INK + (255,))

    # ---- 右下角向右导出箭头 ----
    aw = 0.030
    shaft = [(0.398, 0.775), (0.598, 0.775)]
    up = [(0.598, 0.775), (0.512, 0.688)]
    dn = [(0.598, 0.775), (0.512, 0.862)]
    for a, b in (shaft, up, dn):
        x0, y0 = a
        x1, y1 = b
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy) or 1
        # 粗线：用多边形近似
        nx, ny = -dy / L * aw, dx / L * aw
        poly = [
            (int((x0 + nx) * n), int((y0 + ny) * n)),
            (int((x1 + nx) * n), int((y1 + ny) * n)),
            (int((x1 - nx) * n), int((y1 - ny) * n)),
            (int((x0 - nx) * n), int((y0 - ny) * n)),
        ]
        d.polygon(poly, fill=WHITE + (255,))
        # 端点补圆，避免直角
        for cx, cy in ((x0, y0), (x1, y1)):
            d.ellipse([int((cx - aw) * n), int((cy - aw) * n),
                       int((cx + aw) * n), int((cy + aw) * n)],
                      fill=WHITE + (255,))

    # ---- 整体圆角裁切 ----
    mask = Image.new("L", (n, n), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, n - 1, n - 1], radius=int(0.2237 * n), fill=255)
    img.putalpha(mask)

    # ---- 降采样 ----
    return img.resize((size, size), Image.LANCZOS)


# iOS 需要的尺寸
TARGETS = [
    ("AppIcon29x29@2x.png", 58),
    ("AppIcon29x29@3x.png", 87),
    ("AppIcon40x40@2x.png", 80),
    ("AppIcon40x40@3x.png", 120),
    ("AppIcon60x60@2x.png", 120),
    ("AppIcon60x60@3x.png", 180),
    ("AppIcon76x76@2x.png", 152),
    ("AppIcon76x76@3x.png", 228),
    ("AppIcon83.5x83.5@2x.png", 167),
    ("Icon-1024.png", 1024),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--size", type=int, default=0)
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    targets = TARGETS if a.size == 0 else [("Icon-%d.png" % a.size, a.size)]

    cache = {}
    for name, size in targets:
        if size not in cache:
            cache[size] = draw(size)
        img = cache[size]
        path = os.path.join(a.out, name)
        img.save(path, "PNG", optimize=True)
        print("%-26s %8d B" % (name, os.path.getsize(path)))

    # iPad 别名（76@2x 的复制品，内容相同）
    src = os.path.join(a.out, "AppIcon76x76@2x.png")
    if os.path.exists(src):
        import shutil
        shutil.copyfile(src, os.path.join(a.out, "AppIcon76x76@2x~ipad.png"))
        print("%-26s (alias)" % "AppIcon76x76@2x~ipad.png")

    print("%d 张生成完毕" % len(targets))


if __name__ == "__main__":
    sys.exit(main())