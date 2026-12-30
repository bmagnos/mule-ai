"""The pictures of "Install MULE.exe", made from the game's icon.

    python packaging/installer_art.py            (writes packaging/art/)
    python packaging/installer_art.py some/dir

Inno Setup (packaging/mule.iss) shows a tall picture on the left of the first
and last page and a small one in the corner of the others; it wants BMP files,
one per screen scaling (100% and 200% here; it picks the closest). They are
build outputs, so they are made here and not kept in the repo.
"""
from __future__ import annotations

import os
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))


def _icon() -> Image.Image:
    im = Image.open(os.path.join(HERE, "mule.ico"))
    im.size = max(im.info.get("sizes", {im.size}))      # the 256x256 picture
    return im.convert("RGB")


def side(icon: Image.Image, scale: int) -> Image.Image:
    """The tall picture (164x314 at 100%): the M.U.L.E. on its blue, a third down."""
    w, h = 164 * scale, 314 * scale
    out = Image.new("RGB", (w, h), icon.getpixel((0, 0)))
    mule = icon.resize((w, w), Image.NEAREST)            # the icon is pixel art
    out.paste(mule, (0, h // 3 - w // 2))
    return out


def corner(icon: Image.Image, scale: int) -> Image.Image:
    """The small picture (55x55 at 100%)."""
    return icon.resize((55 * scale, 55 * scale), Image.LANCZOS)


def main(out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    icon = _icon()
    for scale in (1, 2):
        side(icon, scale).save(os.path.join(out_dir, f"side_{scale}x.bmp"))
        corner(icon, scale).save(os.path.join(out_dir, f"corner_{scale}x.bmp"))
    print("installer pictures in", out_dir)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "art"))
