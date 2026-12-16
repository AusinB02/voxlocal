"""Draw the VoxLocal icon (rounded violet square + white mic + mint sound bars)."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 512
ASSETS = Path(__file__).resolve().parent.parent / "assets"


def lerp(a: int, b: int, t: float) -> int:
    return round(a + (b - a) * t)


def main() -> None:
    ASSETS.mkdir(exist_ok=True)
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, SIZE - 1, SIZE - 1), radius=112, fill=255
    )

    gradient = Image.new("RGBA", (SIZE, SIZE))
    pixels = gradient.load()
    top = (139, 107, 255)
    bottom = (91, 59, 255)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        color = tuple(lerp(top[i], bottom[i], t) for i in range(3)) + (255,)
        for x in range(SIZE):
            pixels[x, y] = color

    glow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((60, -40, SIZE - 60, 300), fill=(255, 255, 255, 18))
    gradient = Image.alpha_composite(gradient, glow)
    image.paste(gradient, (0, 0), mask)

    draw = ImageDraw.Draw(image)
    white = (255, 255, 255, 255)
    mint = (61, 220, 151, 255)
    # microphone (left of center)
    draw.rounded_rectangle((128, 122, 226, 312), radius=46, fill=white)
    draw.arc((70, 200, 284, 382), start=20, end=160, fill=white, width=22)
    draw.rounded_rectangle((166, 366, 188, 410), radius=10, fill=white)
    draw.rounded_rectangle((114, 406, 240, 428), radius=11, fill=white)
    # speaking bars (right)
    for box in ((318, 222, 348, 294), (366, 186, 396, 328), (414, 226, 444, 290)):
        draw.rounded_rectangle(box, radius=15, fill=mint)

    image.save(ASSETS / "voxlocal.png")
    image.save(
        ASSETS / "voxlocal.ico",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print("wrote", ASSETS / "voxlocal.ico")


if __name__ == "__main__":
    main()
