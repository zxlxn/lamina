#!/usr/bin/env python3
"""Generate crisp transparent PNG logo (frontend/public/lamina-logo.png),
refined favicon.svg, and Tauri v2 desktop icon suite (macOS .icns, Windows .ico, PNGs).

Pure Python + NumPy + stdlib zlib/struct + macOS sips/iconutil (zero external image deps).
"""
from __future__ import annotations

import argparse
import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[1]
FRONTEND_PUBLIC = ROOT_DIR / "frontend" / "public"
TAURI_ICONS = ROOT_DIR / "src-tauri" / "icons"


def _cubic(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float], steps: int = 40) -> list[tuple[float, float]]:
    ts = np.linspace(0.0, 1.0, steps + 1)[1:]
    pts: list[tuple[float, float]] = []
    for t in ts:
        u = 1.0 - float(t)
        x = (u**3) * p0[0] + 3 * (u**2) * t * p1[0] + 3 * u * (t**2) * p2[0] + (t**3) * p3[0]
        y = (u**3) * p0[1] + 3 * (u**2) * t * p1[1] + 3 * u * (t**2) * p2[1] + (t**3) * p3[1]
        pts.append((float(x), float(y)))
    return pts


def _quarter_rest_polygon(canvas_size: int, target_fill_ratio: float = 0.84) -> np.ndarray:
    """Build subdivided contour of the Quarter Rest mark tightly centered in [0, canvas_size]."""
    raw: list[tuple[float, float]] = []
    # Non-self-intersecting, optically bold Quarter Rest silhouette
    p0 = (28.2, 7.2)
    raw.append(p0)
    raw.append((42.2, 21.4))
    raw.append((30.2, 31.6))
    raw.extend(_cubic((30.2, 31.6), (33.6, 34.8), (37.2, 38.0), (40.8, 40.9)))
    raw.extend(_cubic((40.8, 40.9), (34.4, 41.3), (30.1, 43.9), (29.7, 47.6)))
    raw.extend(_cubic((29.7, 47.6), (29.3, 51.4), (32.8, 54.4), (38.8, 56.6)))
    raw.extend(_cubic((38.8, 56.6), (26.0, 55.6), (18.6, 49.8), (19.5, 43.0)))
    raw.extend(_cubic((19.5, 43.0), (20.1, 38.4), (22.6, 35.4), (26.2, 34.0)))
    raw.append((20.2, 26.2))
    raw.append((32.4, 17.8))
    raw.append((22.8, 11.2))
    raw.append(p0)

    pts = np.asarray(raw, dtype=np.float64)
    min_xy = pts.min(axis=0)
    max_xy = pts.max(axis=0)
    span = max_xy - min_xy
    scale = (canvas_size * target_fill_ratio) / max(span[0], span[1])

    centered = (pts - (min_xy + max_xy) * 0.5) * scale + (canvas_size * 0.5)
    return centered


def _rasterize_polygon_mask(poly: np.ndarray, size: int) -> np.ndarray:
    """Fast scanline polygon fill returning float32 mask in [0, 1] on size x size grid."""
    x0 = poly[:-1, 0]
    y0 = poly[:-1, 1]
    x1 = poly[1:, 0]
    y1 = poly[1:, 1]
    dy = y1 - y0
    valid = dy != 0.0
    x0, y0, x1, y1, dy = x0[valid], y0[valid], x1[valid], y1[valid], dy[valid]
    ymin_e = np.minimum(y0, y1)
    ymax_e = np.maximum(y0, y1)

    mask = np.zeros((size, size), dtype=np.float32)
    for row in range(size):
        yc = row + 0.5
        active = (ymin_e <= yc) & (ymax_e > yc)
        if not np.any(active):
            continue
        xs = x0[active] + (yc - y0[active]) * (x1[active] - x0[active]) / dy[active]
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            c_start = max(0, int(np.floor(xs[k])))
            c_end = min(size, int(np.ceil(xs[k + 1])))
            if c_end > c_start:
                mask[row, c_start:c_end] = 1.0
    return mask


def _aurora_rgb_grid(size: int) -> np.ndarray:
    """Compute diagonal Pastel Aurora RGB gradient (shape size x size x 3, float32 0..255)."""
    # Crisp, vivid-pastel stops tuned for white & frosted glass legibility:
    # 0%: #2FD9C1 (47, 217, 193) -> 50%: #54BEFA (84, 190, 250) -> 100%: #8194F8 (129, 148, 248)
    coords = (np.arange(size, dtype=np.float32) + 0.5) / float(size)
    gx = coords[None, :]
    gy = coords[:, None]
    t = np.clip(0.35 * (gx - 0.25) / 0.50 + 0.65 * (gy - 0.08) / 0.84, 0.0, 1.0)

    c0 = np.array([47.0, 217.0, 193.0], dtype=np.float32)
    c1 = np.array([84.0, 190.0, 250.0], dtype=np.float32)
    c2 = np.array([129.0, 148.0, 248.0], dtype=np.float32)

    low = t <= 0.50
    tl = np.where(low, t / 0.50, 0.0)[..., None]
    th = np.where(~low, (t - 0.50) / 0.50, 0.0)[..., None]
    rgb = np.where(low[..., None], c0 + (c1 - c0) * tl, c1 + (c2 - c1) * th)
    return rgb


def render_transparent_logo(
    out_size: int = 1024, supersample: int = 4, target_fill_ratio: float = 0.84
) -> np.ndarray:
    """Render tight-cropped transparent RGBA logo array (out_size x out_size x 4, uint8)."""
    hi = out_size * supersample
    poly = _quarter_rest_polygon(hi, target_fill_ratio=target_fill_ratio)
    mask_hi = _rasterize_polygon_mask(poly, hi)
    mask = mask_hi.reshape(out_size, supersample, out_size, supersample).mean(axis=(1, 3))

    rgb = _aurora_rgb_grid(out_size)
    alpha_u8 = np.clip(np.round(mask * 255.0), 0, 255).astype(np.uint8)
    rgb_u8 = np.clip(np.round(rgb), 0, 255).astype(np.uint8)

    rgba = np.zeros((out_size, out_size, 4), dtype=np.uint8)
    # Zero out RGB where alpha == 0 for clean PNG compression while keeping unpremultiplied RGB on alpha > 0
    visible = alpha_u8 > 0
    rgba[visible, :3] = rgb_u8[visible]
    rgba[..., 3] = alpha_u8
    return rgba


def render_app_tile_icon(logo_rgba: np.ndarray, size: int = 1024) -> np.ndarray:
    """Composite logo onto a refined macOS/Windows squircle tile for native app icon."""
    ss = 2
    hi = size * ss
    coords = (np.arange(hi, dtype=np.float32) + 0.5) / float(hi)
    dx = np.abs(coords - 0.5)[None, :]
    dy = np.abs(coords - 0.5)[:, None]

    # macOS-style inset tile: 82% width/height squircle-rounded box
    half = 0.42
    rad = 0.11
    qx = np.maximum(dx - (half - rad), 0.0)
    qy = np.maximum(dy - (half - rad), 0.0)
    sdf = np.sqrt(qx * qx + qy * qy) - rad

    px = 1.0 / float(hi)
    tile_alpha_hi = np.clip(0.5 - sdf / px, 0.0, 1.0)
    tile_alpha = tile_alpha_hi.reshape(size, ss, size, ss).mean(axis=(1, 3))

    # Subtle 1.5px hairline border inside tile edge
    border_band_hi = np.clip(1.0 - np.abs(sdf + 1.5 * px) / (1.8 * px), 0.0, 1.0)
    border_band = border_band_hi.reshape(size, ss, size, ss).mean(axis=(1, 3))

    # Soft drop shadow under tile
    dy_shadow = np.abs(coords - 0.515)[:, None]
    qys = np.maximum(dy_shadow - (half - rad), 0.0)
    sdf_s = np.sqrt(qx * qx + qys * qys) - rad
    shadow_alpha_hi = np.where(sdf_s > 0.0, np.exp(-sdf_s * 55.0) * 0.16, 0.16)
    shadow_alpha = shadow_alpha_hi.reshape(size, ss, size, ss).mean(axis=(1, 3))

    canvas = np.zeros((size, size, 4), dtype=np.float32)
    # Shadow layer (#0F172A)
    canvas[..., 0] = 15.0
    canvas[..., 1] = 23.0
    canvas[..., 2] = 42.0
    canvas[..., 3] = shadow_alpha

    # Pure white-pearl tile (#FFFFFF with #E2E8F0 hairline border)
    tile_rgb = np.full((size, size, 3), 255.0, dtype=np.float32)
    tile_rgb[..., 0] -= border_band * (255.0 - 226.0)
    tile_rgb[..., 1] -= border_band * (255.0 - 232.0)
    tile_rgb[..., 2] -= border_band * (255.0 - 240.0)

    out_a = tile_alpha + canvas[..., 3] * (1.0 - tile_alpha)
    safe_a = np.maximum(out_a, 1e-6)
    canvas[..., :3] = (
        tile_rgb * tile_alpha[..., None]
        + canvas[..., :3] * canvas[..., 3:4] * (1.0 - tile_alpha[..., None])
    ) / safe_a[..., None]
    canvas[..., 3] = out_a

    # Downscale centered logo_rgba to ~64% inside tile using clean 2x block average (1024 -> 512 -> 640 via bilinear)
    small = _resize_rgba(logo_rgba, 620)
    off = (size - 620) // 2
    sub = canvas[off : off + 620, off : off + 620]
    fg_a = small[..., 3:4].astype(np.float32) / 255.0
    fg_rgb = small[..., :3].astype(np.float32)
    comb_a = fg_a[..., 0] + sub[..., 3] * (1.0 - fg_a[..., 0])
    safe_c = np.maximum(comb_a, 1e-6)
    sub[..., :3] = (
        fg_rgb * fg_a + sub[..., :3] * sub[..., 3:4] * (1.0 - fg_a)
    ) / safe_c[..., None]
    sub[..., 3] = comb_a
    canvas[off : off + 620, off : off + 620] = sub

    out = np.zeros((size, size, 4), dtype=np.uint8)
    out[..., :3] = np.clip(np.round(canvas[..., :3]), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.round(canvas[..., 3] * 255.0), 0, 255).astype(np.uint8)
    return out


def _resize_rgba(src: np.ndarray, target_size: int) -> np.ndarray:
    """High-quality area/bilinear resize for square RGBA uint8 arrays."""
    h, w, _ = src.shape
    if h == target_size and w == target_size:
        return src
    # Premultiply alpha before interpolation to prevent dark fringes
    f = src.astype(np.float32)
    alpha = f[..., 3:4] / 255.0
    premul = np.concatenate([f[..., :3] * alpha, f[..., 3:4]], axis=-1)

    grid = (np.arange(target_size, dtype=np.float32) + 0.5) * (h / float(target_size)) - 0.5
    grid = np.clip(grid, 0.0, h - 1.0)
    i0 = np.floor(grid).astype(np.int32)
    i1 = np.minimum(i0 + 1, h - 1)
    frac = (grid - i0)[:, None, None]

    # Separable bilinear
    vert = premul[i0, :, :] * (1.0 - frac) + premul[i1, :, :] * frac
    frac_x = (grid - i0)[None, :, None]
    horiz = vert[:, i0, :] * (1.0 - frac_x) + vert[:, i1, :] * frac_x

    out_a = np.clip(horiz[..., 3:4], 0.0, 255.0)
    safe_a = np.maximum(out_a / 255.0, 1e-6)
    rgb = np.where(out_a > 0.5, horiz[..., :3] / safe_a, 0.0)
    res = np.zeros((target_size, target_size, 4), dtype=np.uint8)
    res[..., :3] = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
    res[..., 3] = np.clip(np.round(out_a[..., 0]), 0, 255).astype(np.uint8)
    return res


def encode_png(rgba: np.ndarray) -> bytes:
    """Encode HxWx4 RGBA numpy array to standard PNG bytes."""
    h, w, _ = rgba.shape
    raw_rows = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))
    compressed = zlib.compress(raw_rows, level=9)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", compressed)
        + chunk(b"IEND", b"")
    )


def write_png(path: Path, rgba: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_png(rgba))


def write_ico(path: Path, master_rgba: np.ndarray) -> None:
    """Write multi-size Windows ICO wrapping PNG payloads (modern Vista+ ICO standard)."""
    sizes = [16, 24, 32, 48, 64, 128, 256]
    images = [encode_png(_resize_rgba(master_rgba, s)) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries = []
    for s, data in zip(sizes, images):
        w_byte = 0 if s >= 256 else s
        h_byte = 0 if s >= 256 else s
        entries.append(
            struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(data), offset)
        )
        offset += len(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + b"".join(entries) + b"".join(images))


def write_icns(path: Path, master_rgba: np.ndarray) -> None:
    """Write macOS .icns using native iconutil (falling back cleanly if unavailable)."""
    iconutil = shutil.which("iconutil")
    if iconutil is None:
        raise RuntimeError("macOS iconutil is required to build icon.icns")
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "lamina.iconset"
        iconset.mkdir()
        specs = [
            ("icon_16x16.png", 16),
            ("icon_16x16@2x.png", 32),
            ("icon_32x32.png", 32),
            ("icon_32x32@2x.png", 64),
            ("icon_128x128.png", 128),
            ("icon_128x128@2x.png", 256),
            ("icon_256x256.png", 256),
            ("icon_256x256@2x.png", 512),
            ("icon_512x512.png", 512),
            ("icon_512x512@2x.png", 1024),
        ]
        for filename, sz in specs:
            write_png(iconset / filename, _resize_rgba(master_rgba, sz))
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [iconutil, "-c", "icns", str(iconset), "-o", str(path)],
            check=True,
        )


def write_refined_favicon_svg(path: Path) -> None:
    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none">
  <defs>
    <linearGradient id="lamina-quarter-rest-favicon" x1="16" y1="5.12" x2="48" y2="58.88" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#2FD9C1" />
      <stop offset="50%" stop-color="#54BEFA" />
      <stop offset="100%" stop-color="#8194F8" />
    </linearGradient>
  </defs>
  <g transform="translate(0.11, 0.37) scale(1.088)">
    <path
      d="M28.2 7.2L42.2 21.4L30.2 31.6C33.6 34.8 37.2 38.0 40.8 40.9C34.4 41.3 30.1 43.9 29.7 47.6C29.3 51.4 32.8 54.4 38.8 56.6C26.0 55.6 18.6 49.8 19.5 43.0C20.1 38.4 22.6 35.4 26.2 34.0L20.2 26.2L32.4 17.8L22.8 11.2L28.2 7.2Z"
      fill="url(#lamina-quarter-rest-favicon)"
    />
  </g>
</svg>
"""
    path.write_text(svg, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Lamina brand logo and icon assets.")
    parser.add_argument(
        "--logo-only",
        action="store_true",
        help="Only regenerate frontend/public/lamina-logo.png and frontend/public/favicon.svg",
    )
    args = parser.parse_args()

    print("Rendering 1024x1024 transparent RGBA logo (4x supersampled)...")
    logo_rgba = render_transparent_logo(out_size=1024, supersample=4, target_fill_ratio=0.84)
    logo_path = FRONTEND_PUBLIC / "lamina-logo.png"
    write_png(logo_path, logo_rgba)
    write_refined_favicon_svg(FRONTEND_PUBLIC / "favicon.svg")

    if args.logo_only:
        print("Generated lamina-logo.png and favicon.svg successfully.")
        return

    print("Compositing native squircle app icon suite...")
    tile_rgba = render_app_tile_icon(logo_rgba, size=1024)
    write_png(TAURI_ICONS / "icon.png", tile_rgba)
    for name, sz in (
        ("32x32.png", 32),
        ("128x128.png", 128),
        ("128x128@2x.png", 256),
        ("StoreLogo.png", 50),
        ("Square30x30Logo.png", 30),
        ("Square44x44Logo.png", 44),
        ("Square71x71Logo.png", 71),
        ("Square89x89Logo.png", 89),
        ("Square107x107Logo.png", 107),
        ("Square142x142Logo.png", 142),
        ("Square150x150Logo.png", 150),
        ("Square284x284Logo.png", 284),
        ("Square310x310Logo.png", 310),
    ):
        write_png(TAURI_ICONS / name, _resize_rgba(tile_rgba, sz))

    write_ico(TAURI_ICONS / "icon.ico", tile_rgba)
    write_icns(TAURI_ICONS / "icon.icns", tile_rgba)
    print("Generated lamina-logo.png, favicon.svg, and src-tauri/icons/* successfully.")


if __name__ == "__main__":
    main()
