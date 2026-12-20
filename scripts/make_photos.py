"""Turn photos-src/*.jpg into the WebP sizes the templates use."""
from pathlib import Path

from PIL import Image

root = Path(__file__).resolve().parent.parent
for src in sorted((root / "photos-src").glob("*.jpg")):
    with Image.open(src) as image:
        for width in (800, 1600):
            copy = image.convert("RGB")
            copy.thumbnail((width, 4000))
            copy.save(root / "static/photos" / f"{src.stem}-{width}.webp", quality=76, method=4)
        print(src.stem, image.size, "corner colour", image.convert("RGB").getpixel((10, 10)))
