"""Compare decoded RGBA pixels. All rectangles are [left, top, right, bottom)."""

import argparse
import json
import sys
from functools import reduce
from pathlib import Path

try:
    from PIL import Image, ImageChops
except ImportError:
    Image = None


def read_image(path):
    with path.open("rb") as stream:
        header = stream.read(25)
        stream.seek(0)
        with Image.open(stream) as im:
            if getattr(im, "n_frames", 1) != 1 or im.getexif().get(274, 1) != 1:
                raise ValueError(f"{path}: provide one frame in normal orientation")
            if im.mode not in ("1", "L", "LA", "P", "RGB", "RGBA") or (
                im.format == "PNG" and header[24] > 8
            ):
                raise ValueError(f"{path}: provide an 8-bit RGB, indexed or grayscale image")
            return im.convert("RGBA")


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def zones(path, size):
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(data, dict) or data.keys() - {"edit", "protect"} or not data.get("edit"):
        raise ValueError("Expected nonempty 'edit' and optional 'protect' only")
    w, h = size
    mask = Image.new("L", size)
    for name, value in (("edit", 255), ("protect", 0)):
        boxes = data.get(name, [])
        if not isinstance(boxes, list):
            raise ValueError(f"{name} must be an array")
        for box in boxes:
            if not (isinstance(box, list) and len(box) == 4
                    and all(type(x) is int for x in box)
                    and 0 <= box[0] < box[2] <= w and 0 <= box[1] < box[3] <= h):
                raise ValueError(f"Invalid {name} rectangle for {size}: {box!r}")
            mask.paste(value, tuple(box))
    return data["edit"], mask


def count_nonzero(im):
    return im.width * im.height - im.histogram()[0]


def compare(original, other, mask, boxes):
    # RGBA.getbbox() can ignore RGB changes where alpha differences are zero.
    delta = reduce(ImageChops.lighter, ImageChops.difference(original, other).split())
    edits, empty = [], []
    for i, box in enumerate(boxes, 1):
        area = mask.crop(box)
        writable = count_nonzero(area)
        if not writable:
            raise ValueError(f"Edit {i} is fully protected")
        changes = count_nonzero(ImageChops.multiply(area, delta.crop(box)))
        edits.append(dict(rect=box, writable_pixels=writable, changed_pixels=changes))
        if not changes:
            empty.append(i)
    delta.paste(0, mask=mask)
    outside = dict(changed_pixels=count_nonzero(delta), max_delta=delta.getextrema()[1],
                   bbox=delta.getbbox())
    return dict(outside=outside, edits=edits, empty_edits=empty)


def save_new(im, path):
    with path.open("xb") as stream:
        im.save(stream, format="PNG")


def review(original, candidate, boxes, path):
    # Eight pixels of context, clipped to the image. One unscaled pair per row.
    w, h = original.size
    crops = [(max(0, l-8), max(0, t-8), min(w, r+8), min(h, b+8)) for l, t, r, b in boxes]
    step = max(r-l for l, t, r, b in crops) + 4
    height = sum(b-t+4 for l, t, r, b in crops) - 4
    if (2*step-4) * height > Image.MAX_IMAGE_PIXELS:
        raise ValueError("Review too large, split the edit list")
    sheet = Image.new("RGBA", (2*step-4, height), "#888888")
    y = 0
    for box in crops:
        sheet.paste(original.crop(box), (0, y))
        sheet.paste(candidate.crop(box), (step, y))
        y += box[3] - box[1] + 4
    save_new(sheet, path)
    return dict(path=str(path), columns=["original", "candidate"], crops=crops)


def run(args):
    if Image is None:
        raise RuntimeError("Pillow is required. Install with python -m pip install Pillow")
    outputs = [p for p in (args.restore, args.review) if p]
    if len({p.resolve() for p in outputs}) != len(outputs):
        raise ValueError("Output paths must differ")
    for p in outputs:
        if p.suffix.lower() != ".png" or p.exists() or p.is_symlink() or not p.parent.is_dir():
            raise ValueError(f"Expected a new .png path in an existing directory: {p}")
    original = read_image(args.original)
    candidate = read_image(args.candidate)
    if original.size != candidate.size:
        raise ValueError(f"Size mismatch: {original.size} vs {candidate.size}")
    boxes, mask = zones(args.zones, original.size)
    report = dict(size=original.size, mode="RGBA", writable_pixels=count_nonzero(mask),
                  candidate=compare(original, candidate, mask, boxes))
    if args.review:
        report["review"] = review(original, candidate, boxes, args.review)
    if args.restore:
        save_new(Image.composite(candidate, original, mask), args.restore)
        checked = compare(original, read_image(args.restore), mask, boxes)
        report["restored"] = dict(path=str(args.restore), **checked)
    return report


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


if __name__ == "__main__":
    parser = Parser(description=__doc__, allow_abbrev=False)
    for arg in ("original", "candidate", "zones", "--restore", "--review"):
        parser.add_argument(arg, type=Path)
    try:
        print(json.dumps(run(parser.parse_args())))
    except Exception as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(1)
