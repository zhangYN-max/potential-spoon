"""Fit approved label lines in a pixel box. Output uses Pillow's ls baseline anchor."""

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def validate_lines(variants):
    if not isinstance(variants, list) or not variants:
        raise ValueError("Expected at least one variant")
    texts = []
    for lines in variants:
        if not isinstance(lines, list) or not lines or any(
            not isinstance(line, str) or not line.strip()
            or any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in line)
            for line in lines
        ):
            raise ValueError("Each variant must be an array of nonblank, single-line strings")
        texts.append("\n".join(lines))

    # At each gap between characters, a break represents zero or one ASCII space.
    # All variants must allow the same count. Literal spaces are never optional.
    if len({re.sub("[ \n]", "", text) for text in texts}) != 1:
        raise ValueError("Variants change label characters")
    for gaps in zip(*(re.split("[^ \n]", text) for text in texts)):
        if max(gap.count(" ") for gap in gaps) > min(map(len, gaps)):
            raise ValueError("Variants change literal spaces outside a line break")


def coverage(path, variants):
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        return {"coverage": "unverified"}
    chars = {c for lines in variants for line in lines for c in line}
    with TTFont(path, fontNumber=0, lazy=True) as font:
        cmap = font.getBestCmap() or {}
        missing = [f"U+{ord(c):04X}" for c in sorted(chars)
                   if ord(c) not in cmap or not font.getGlyphID(cmap[ord(c)])]
    if missing:
        return {"coverage": "missing", "missing": missing}
    return {"coverage": "cmap"}


def ink(font, text):
    mask, (dx, dy) = font.getmask2(text, mode="L", anchor="ls")
    bounds = mask.getbbox()
    if bounds is None:
        raise ValueError(f"No visible ink for {text!r} at {font.size}px")
    left, top, right, bottom = bounds
    return left + dx, top + dy, right - left, bottom - top


def fit(path):
    try:
        from PIL import ImageFont
    except ImportError as exc:
        raise RuntimeError("Pillow is required. Install with python -m pip install Pillow") from exc
    plan = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    if not isinstance(plan, dict) or plan.keys() - {
        "box", "font", "size", "min_size", "variants", "padding", "gap"
    }:
        raise ValueError("Expected box, font, size, min_size, variants and optional padding, gap")
    box = plan.get("box")
    if not (isinstance(box, list) and len(box) == 2 and all(type(n) is int and n > 0 for n in box)):
        raise ValueError("box must be [width, height] in positive integer pixels")
    width, height = box
    size, minimum = plan.get("size"), plan.get("min_size")
    if not (type(size) is int and type(minimum) is int and size >= minimum > 0):
        raise ValueError("Expected integer pixels with size >= min_size > 0")
    if any(type(plan.get(k, 0)) is not int or plan.get(k, 0) < 0 for k in ("padding", "gap")):
        raise ValueError("padding and gap must be nonnegative integer pixels")
    padding = plan.get("padding", 0)
    variants = plan.get("variants")
    validate_lines(variants)
    if not isinstance(plan.get("font"), str) or not (path.parent / plan["font"]).is_file():
        raise ValueError("Set font to an existing font file, relative to the plan or absolute")
    font_path = str(path.parent / plan["font"])
    check = coverage(font_path, variants)
    if "missing" in check:
        return dict(status="missing_glyphs", **check)

    # Hinting may change ink non-monotonically. Check every allowed size from largest.
    for px in range(size, minimum - 1, -1):
        # truetype() can silently substitute a system file with the same name.
        font = ImageFont.FreeTypeFont(font_path, px)
        gap = plan.get("gap", max(1, round(px * 0.2)))
        measured, required = {}, []
        for index, lines in enumerate(variants, 1):
            for text in lines:
                if text not in measured:
                    measured[text] = ink(font, text)
            w = max(measured[text][2] for text in lines)
            h = sum(measured[text][3] for text in lines) + gap * (len(lines) - 1)
            required.append([w + 2 * padding, h + 2 * padding])
            if w + 2 * padding > width or h + 2 * padding > height:
                continue
            left, top = (width - w) // 2, (height - h) // 2
            placements = []
            y = top
            for text in lines:
                dx, dy, iw, ih = measured[text]
                x = (width - iw) // 2
                placements.append(dict(text=text, xy=[x - dx, y - dy], bbox=[x, y, x + iw, y + ih]))
                y += ih + gap
            return dict(status="fit", variant=index, size=px, padding=padding, gap=gap,
                        anchor="ls", bbox=[left, top, left + w, top + h], lines=placements, **check)
    return dict(status="overflow", min_size=minimum, required_at_min=required,
                advice="Keep min_size. Try approved line breaks or request more space.", **check)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


if __name__ == "__main__":
    parser = Parser(description=__doc__)
    parser.add_argument("plan", type=Path, help="UTF-8 JSON label plan")
    try:
        result = fit(parser.parse_args().plan)
        print(json.dumps(result))
        sys.exit(0 if result["status"] == "fit" else 2)
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}))
        sys.exit(1)
