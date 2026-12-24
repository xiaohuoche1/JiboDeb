#!/usr/bin/env python3
"""
gen_icon.py —— 在 CI 里生成 JiboDeb 的 App 图标（numpy 向量化，几秒完成）

为什么不把 PNG 提交进仓库：
    二进制经 API 逐字节上传会出现「等长错字」（base64 转写时字符被替换），
    校验成本高。改成「提交生成器，CI 里现算」，仓库只有代码，可复现。

为什么必须用 numpy：
    纯 Python 逐像素画 1024×1024 加超采样要跑十分钟以上，CI 会超时。
    numpy 向量化后同样的活不到两分钟（含 Pillow 存盘）。

依赖：numpy + Pillow

用法：
    python3 tools/gen_icon.py --out assets/icons
"""

import argparse
import os
import sys

try:
    import numpy as np
    from PIL import Image
except ImportError:
    sys.stderr.write("[x] 需要 numpy 和 Pillow：pip install numpy pillow\n")
    sys.exit(2)

# Pillow 10 起 Image.LANCZOS 被移除，改成 Image.Resampling.LANCZOS；
# 旧版 Pillow 没有 Resampling，做兼容。
_Resampling = getattr(Image, "Resampling", Image)
LANCZOS = _Resampling.LANCZOS

BG_TOP = np.array([10, 24, 52], dtype=np.float64)
BG_BOT = np.array([21, 71, 155], dtype=np.float64)
ACCENT = np.array([52, 214, 255], dtype=np.float64)
CARD_HI = np.array([244, 249, 255], dtype=np.float64)
CARD_LO = np.array([186, 212, 242], dtype=np.float64)
INK = np.array([36, 86, 143], dtype=np.float64)
WHITE = np.array([255.0, 255.0, 255.0])


def round_rect_mask(u, v, x0, y0, x1, y1, r):
    """圆角矩形内部 = True"""
    inbox = (u >= x0) & (u <= x1) & (v >= y0) & (v <= y1)
    if not inbox.any():
        return inbox
    cx = np.clip(u, x0 + r, x1 - r)
    cy = np.clip(v, y0 + r, y1 - r)
    corner_zone = ((u < x0 + r) | (u > x1 - r)) & ((v < y0 + r) | (v > y1 - r))
    circ = ((u - cx) ** 2 + (v - cy) ** 2) <= r * r
    return inbox & (~corner_zone | circ)


def seg_dist(u, v, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0.0:
        return np.hypot(u - ax, v - ay)
    t = np.clip(((u - ax) * dx + (v - ay) * dy) / L2, 0.0, 1.0)
    return np.hypot(u - (ax + t * dx), v - (ay + t * dy))


def polyline_mask(u, v, pts, w):
    m = np.zeros(u.shape, dtype=bool)
    for i in range(len(pts) - 1):
        m |= seg_dist(u, v, *pts[i], *pts[i + 1]) <= w
    return m


def render(size, ss=3):
    """返回 uint8 RGBA 数组 (size, size, 4)"""
    n = size * ss
    xs = (np.arange(n) + 0.5) / n
    ys = (np.arange(n) + 0.5) / n
    u, v = np.meshgrid(xs, ys)

    # 背景竖向渐变
    t = v[:, :, None]
    rgb = BG_TOP[None, None, :] + (BG_BOT - BG_TOP)[None, None, :] * t

    # 右上光晕
    gd = np.hypot(u - 0.88, v - 0.10)
    k = np.clip(1.0 - gd / 0.45, 0.0, 1.0) ** 2 * 0.60
    rgb = rgb * (1.0 - k[:, :, None]) + ACCENT[None, None, :] * k[:, :, None]

    # 三层卡片
    layers = [
        (0.185, 0.305, 0.815, 0.735, 0.060, 0.34),
        (0.220, 0.265, 0.780, 0.680, 0.055, 0.66),
        (0.255, 0.225, 0.745, 0.615, 0.050, 1.00),
    ]
    for x0, y0, x1, y1, r, alpha in layers:
        m = round_rect_mask(u, v, x0, y0, x1, y1, r)
        if not m.any():
            continue
        tt = np.clip((v - y0) / max(1e-6, (y1 - y0)), 0.0, 1.0) * 0.75
        fill = CARD_HI[None, None, :] + (CARD_LO - CARD_HI)[None, None, :] * tt[:, :, None]
        sub = rgb[m]
        rgb[m] = sub * (1.0 - alpha) + fill[m] * alpha

    # 三条横线（control / data / md5sums）
    inker = np.zeros(u.shape, dtype=bool)
    for pts in ([(0.335, 0.335), (0.665, 0.335)],
                [(0.335, 0.398), (0.590, 0.398)],
                [(0.335, 0.461), (0.510, 0.461)]):
        inker |= polyline_mask(u, v, pts, 0.024)
    top = round_rect_mask(u, v, 0.255, 0.225, 0.745, 0.615, 0.050)
    inker &= top
    if inker.any():
        sub = rgb[inker]
        rgb[inker] = sub * 0.08 + INK[None, :] * 0.92

    # 右下角向右导出箭头
    aw = 0.030
    arrow = np.zeros(u.shape, dtype=bool)
    for pts in ([(0.398, 0.775), (0.598, 0.775)],
                [(0.598, 0.775), (0.512, 0.688)],
                [(0.598, 0.775), (0.512, 0.862)]):
        arrow |= polyline_mask(u, v, pts, aw)
    if arrow.any():
        sub = rgb[arrow]
        rgb[arrow] = sub * 0.05 + WHITE[None, :] * 0.95

    # 圆角裁切
    inside = round_rect_mask(u, v, 0.0, 0.0, 1.0, 1.0, 0.2237)

    # 降采样
    rgb = np.clip(rgb, 0, 255)
    out_rgb = rgb.reshape(size, ss, size, ss, 3).mean(axis=(1, 3))
    a = inside.astype(np.float64).reshape(size, ss, size, ss).mean(axis=(1, 3))
    res = np.dstack([out_rgb, a * 255.0])
    res[..., :3] = np.where(res[..., 3:4] > 0, res[..., :3], 0)
    return np.clip(res, 0, 255).astype(np.uint8)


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
            ss = 3 if size <= 256 else 2   # 大图 2 倍超采样，省时间内存
            cache[size] = render(size, ss)
        path = os.path.join(a.out, name)
        Image.fromarray(cache[size], "RGBA").save(path, "PNG", optimize=True)
        print("%-26s %8d B" % (name, os.path.getsize(path)))

    src = os.path.join(a.out, "AppIcon76x76@2x.png")
    if os.path.exists(src):
        import shutil
        shutil.copyfile(src, os.path.join(a.out, "AppIcon76x76@2x~ipad.png"))
        print("%-26s (alias)" % "AppIcon76x76@2x~ipad.png")

    print("%d 张生成完毕" % len(targets))
    return 0


if __name__ == "__main__":
    sys.exit(main())