"""Makes the Windows .ico and Linux .png icons from the 1024px Mac icon.
   python desktop/make_icons.py mac/assets/icon-1024.png build/icons"""
import os
import sys

from PIL import Image

src, out = sys.argv[1], sys.argv[2]
os.makedirs(out, exist_ok=True)
img = Image.open(src).convert("RGBA")
# the Mac icon has a margin around its rounded square; Windows and Linux icons use the full tile
box = (90, 90, 934, 934)
tile = img.crop(box)
tile.resize((256, 256), Image.LANCZOS).save(os.path.join(out, "icon-256.png"))
tile.resize((512, 512), Image.LANCZOS).save(os.path.join(out, "icon-512.png"))
tile.save(os.path.join(out, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icons in", out)
