"""Lossless 8-bit raster checks. Coordinates use original pixels, with right/bottom excluded."""

import argparse
import sys
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageColor
except ImportError:
    sys.exit("regions.py requires Pillow. No pixel checks were performed.")


def read(path):
    with Image.open(path) as image:
        if image.mode not in ("1", "L", "LA", "P", "RGB", "RGBA") or getattr(image, "n_frames", 1) != 1:
            raise ValueError(f"expected a single 8-bit color or grayscale image: {path}")
        return image.convert("RGBA")


def crop(image, box):
    x0, y0, x1, y1 = box
    if not (0 <= x0 < x1 <= image.width and 0 <= y0 < y1 <= image.height):
        raise ValueError(f"empty or out-of-bounds box {box} for {image.size}")
    return image.crop(box)


def run(args):
    source = read(args.source)
    if args.command == "extract":
        output = args.output
        if output.suffix.lower() != ".png" or (output.exists() and output.samefile(args.source)):
            raise ValueError("use a separate .png destination")
        crop(source, args.box).save(output, format="PNG")
        return 0

    icon = args.command == "check-icon"
    expected = source if icon else crop(source, args.box)
    x, y = args.at if args.at is not None else args.box[:2]
    actual = crop(read(args.final), (x, y, x + expected.width, y + expected.height))
    mask = None
    if icon:
        # Ignore transparent padding. Compare visible pixels on the same solid background.
        mask = source.getchannel("A").point(lambda a: 255 if a else 0)
        if not mask.getbbox():
            raise ValueError("icon is fully transparent")
        color = ImageColor.getcolor(args.background, "RGBA")
        if color[3] != 255:
            raise ValueError("background must be opaque")
        base = Image.new("RGBA", source.size, color)
        expected = Image.alpha_composite(base, expected)
        actual = Image.alpha_composite(base, actual)

    # A raw RGBA bounding-box check can miss RGB changes under identical alpha.
    r, g, b, a = ImageChops.difference(expected, actual).split()
    delta = ImageChops.lighter(ImageChops.lighter(r, g), ImageChops.lighter(b, a))
    if mask is not None:
        delta = ImageChops.darker(delta, mask)
    count = sum(delta.histogram()[1:])
    print(f"different_pixels={count} max_delta={delta.getextrema()[1]}")
    return int(count != 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("extract", "check", "check-icon"):
        p = commands.add_parser(name)
        p.add_argument("source", type=Path)
        if name != "extract":
            p.add_argument("final", type=Path)
        if name == "check-icon":
            p.add_argument("at", type=int, nargs=2, metavar="N", help="X Y of the icon's top-left corner")
            p.add_argument("--background", required=True, help="solid color, e.g. '#ffffff'")
        else:
            p.add_argument("box", type=int, nargs=4, metavar="N", help="X0 Y0 X1 Y1, right and bottom excluded")
            if name == "extract":
                p.add_argument("output", type=Path)
            else:
                p.add_argument("--at", type=int, nargs=2, metavar=("X", "Y"))
    try:
        return run(parser.parse_args())
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
