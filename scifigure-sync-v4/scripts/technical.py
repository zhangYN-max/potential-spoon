"""Editable instrument studies for source-backed scientific illustration.

These are optional, generic orthographic studies, never a lookup from a label
or a workflow stage. Confirm the form, view and visible components against the
source, then have the illustrator review the result at delivery size. Use the
specified artwork when supplied. If the reference differs, redraw the relevant
parts or author another drawing. No model, measurement or identity is implied.

render(kind, features={...}) returns an independent UTF-8 SVG. FEATURES gives
the defaults. For example, include a 96-well plate only with explicit support
for that format. All screens are blank. Groups use data-part, without IDs,
paint servers, external resources or font dependencies.
"""
from contextlib import contextmanager
from math import cos, isfinite, radians, sin
import re
import xml.etree.ElementTree as ET


FEATURES = {
    "sample_tube": {"graduations": False, "filled": False},
    "incubator": {"shelves": True, "vent": True},
    "plate_reader": {"tray": True, "plate96": False},
    "microscope": {"slide": True, "spare_objectives": True, "single_spare": False},
    "centrifuge": {"open": True, "wells12": False},
    "detector": {"post": True, "connector": True},
    "pump": {"tubing": True},
    "filter": {"mount": True},
}
KINDS = tuple(FEATURES)


def _rgb(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", value):
        raise ValueError("Expected a #RGB or #RRGGBB colour")
    digits = value[1:]
    if len(digits) == 3:
        digits = "".join(d * 2 for d in digits)
    return tuple(bytes.fromhex(digits))


def _tone(a, b, fraction):
    return "#" + "".join(f"{round(x + (y-x)*fraction):02X}" for x, y in zip(a, b))


def _num(n):
    return f"{n:.5g}"


class _Drawing:
    """A small set of reusable marks and parts in one 100-unit coordinate space."""

    def __init__(self, kind, ink, accent, paper, width, tint):
        i, a, p = map(_rgb, (ink, accent, paper))
        self.ink, self.accent, self.paper = ink, accent, paper
        self.face, self.metal, self.rim, self.dark = (_tone(p, i, t) for t in (.055, .17, .35, .78))
        self.wash, self.glass, self.tint = (_tone(p, a, t) for t in (.12, .30, .62))
        if tint is not None:
            _rgb(tint)
            self.wash = tint
        self.width = width
        self.svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg",
                              width="100", height="100", viewBox="0 0 100 100")
        self.parent = ET.SubElement(self.svg, "g", {
            "data-prototype": kind, "stroke": ink, "stroke-width": _num(width),
            "stroke-linejoin": "round", "stroke-linecap": "round", "fill": "none",
        })

    @contextmanager
    def part(self, name, transform=None):
        parent = self.parent
        self.parent = ET.SubElement(parent, "g", {"data-part": name})
        if transform:
            self.parent.set("transform", transform)
        try:
            yield
        finally:
            self.parent = parent

    def mark(self, tag, fill, weight, stroke, **geometry):
        attrs = {k: v if isinstance(v, str) else _num(v) for k, v in geometry.items()}
        if fill:
            attrs["fill"] = fill
        if not weight:
            attrs["stroke"] = "none"
        else:
            attrs["data-weight"] = _num(weight)
            attrs["stroke-width"] = _num(self.width * weight)
            if stroke or weight < .8:
                attrs["stroke"] = stroke or self.dark
        ET.SubElement(self.parent, tag, attrs)

    def path(self, d, fill=None, weight=1, stroke=None):
        self.mark("path", fill, weight, stroke, d=d)

    def rect(self, x, y, w, h, r, fill, weight=1, stroke=None):
        self.mark("rect", fill, weight, stroke, x=x, y=y, width=w, height=h, rx=r)

    def oval(self, x, y, rx, ry, fill, weight=1, stroke=None):
        self.mark("ellipse", fill, weight, stroke, cx=x, cy=y, rx=rx, ry=ry)

    def circle(self, x, y, r, fill, weight=1, stroke=None):
        self.mark("circle", fill, weight, stroke, cx=x, cy=y, r=r)

    def feet(self, x, y, w=10):
        with self.part("feet"):
            for left in (x, 100-x-w):
                self.rect(left, y-1, w, 4.5, .9, self.dark, .85)

    def screen(self, x, y, w, h):
        with self.part("display"):
            self.rect(x, y, w, h, 1.1, self.dark, .75)
            self.rect(x+1.7, y+1.5, w-3.4, h-3, .3, self.glass, 0)

    def dial(self, x, y, r):
        with self.part("knob"):
            self.circle(x, y, r, self.rim, .85)
            self.circle(x, y, r*.69, self.paper, .6)

    def slots(self, x, y, count, pitch, length):
        with self.part("vent"):
            for n in range(count):
                self.rect(x + pitch*n, y, 1.3, length, .65, self.dark, 0)


def _sample_tube(d, f):
    # The internal wall follows the taper. Only show liquid when supported.
    with d.part("tube-wall"):
        d.path("M36 17H64V72Q64 74 63 75.6L52 94Q50 97.5 48 94L37 75.6Q36 74 36 72Z", d.wash)
        d.path("M38.5 21H61.5V71.5Q61.5 73 60.7 74.4L50 92L39.3 74.4Q38.5 73 38.5 71.5Z",
               d.paper, .58, d.rim)
        d.path("M57.5 24H61V71Q61 73 60 74.5L50 91L57.5 72Z", d.wash, 0)
        d.path("M39 27H41.5V72L50 91L40 74Q39 72.6 39 71Z", d.wash, 0)
        d.rect(34.6, 18.2, 30.8, 3.6, 1.1, d.metal, .8)
        d.path("M36 25H64", weight=.6)
    if f["filled"]:
        with d.part("schematic-liquid"):
            d.path("M39 53Q50 55 61 53V71Q61 73 60.4 74L50 91L39.6 74Q39 73 39 71Z", d.glass, 0)
            d.path("M39 53Q50 55 61 53", weight=.75, stroke=d.accent)
    if f["graduations"]:
        with d.part("unlabelled-scale"):
            for n in range(11):
                d.path(f"M39 {30+4*n}h{7.4 if n%2 == 0 else 4}", weight=.62)
    with d.part("ribbed-cap"):
        d.rect(32.7, 6, 34.6, 13.4, 2.1, d.accent)
        d.path("M33 16.4H67", weight=.72)
        for n in range(9):
            d.path(f"M{36+3.5*n} 8.5v5.5", weight=.74, stroke=d.glass)


def _incubator(d, f):
    d.feet(19, 91)
    with d.part("cabinet"):
        d.rect(12, 5.5, 76, 86, 3.5, d.face)
        d.path("M12.7 84H87.3V88Q87.3 90.8 84.5 90.8H15.5Q12.7 90.8 12.7 88Z", d.metal, 0)
        d.path("M12 22H88M12 84H88", weight=.8)
        d.screen(19, 9.5, 25, 8.5)
        for x in (49, 54, 59):
            d.rect(x, 12, 3, 3.4, .65, d.paper, .64)
        if f["vent"]:
            d.slots(68, 10.5, 5, 3, 6.6)
    with d.part("insulated-door"):
        d.rect(16, 25.5, 68, 55, 2.2, d.paper, .85)
        d.rect(21, 30.5, 50, 45, 3.4, d.rim, .8)
        d.rect(24, 33.5, 44, 39, 1.8, d.wash, .8)
        d.path("M26 34H66L62 38H30Z M24.6 35L30 39V67L24.6 71Z M67.4 35L62 39V67L67.4 71Z",
               d.glass, 0)
        d.path("M30 38H62V67.5H30Z", weight=.55, stroke=d.tint)
        if f["shelves"]:
            with d.part("shelf-rails"):
                for y in (44, 54.5, 65):
                    d.path(f"M25 {y}l4 -2h34l4 2v1.6H25Z", d.paper, .62)
                    d.path(f"M25 {y}h42", weight=.48, stroke=d.accent)
        with d.part("hinges"):
            for y in (33, 65):
                d.rect(14, y, 4.2, 8, .8, d.metal, .75)
        with d.part("pull"):
            d.rect(74.5, 40, 5.5, 26, 1.6, d.rim, .72)
            d.rect(75, 42.5, 4.5, 21, 1.3, d.accent, .72)


def _plate_reader(d, f):
    if d.pattern:
        if not f["tray"] or f["plate96"]:
            raise ValueError("Choose one confirmed carrier and plate pattern")
        rows,cols=d.pattern
        # Only reproduce a pattern independently verified in the reference.
        d.feet(11,75,10)
        with d.part("housing"):
            d.path("M4 30L16 13H84L96 30V74H4Z",d.paper)
            d.path("M4 30L16 13H84L96 30Z",d.wash)
            d.path("M16 25H84M12 35H60M12 40H51",weight=.65)
            d.rect(69,34,19,8,.6,d.accent)
            d.rect(12,47,71,17,1,d.ink)
            d.path("M86 52H92M86 57H92M86 62H92",weight=.6)
        with d.part("sliding-carrier"):
            d.path("M22 55H73L86 83V89H9V83Z",d.paper)
            d.path("M9 83H86V89H9Z",d.accent)
            d.path("M25 59H70L79 80H16Z",d.wash,.7)
            for i in range(rows):
                v=(i+.5)/rows
                for j in range(cols):
                    x=47.5+((j+.5)/cols-.5)*(44+16*v)
                    d.oval(x,59+21*v,min(2.2,14/cols),min(1.8,5/rows),d.ink,0)
        return
    if f["plate96"] and not f["tray"]:
        raise ValueError("A visible plate needs an extended tray")
    d.feet(10, 72, 11)
    with d.part("reader-housing"):
        d.path("M5 40V22Q5 14 13 14H87Q95 14 95 22V40Z", d.paper)
        d.path("M5 36Q5 32 10 32H90Q95 32 95 36", weight=.62, stroke=d.rim)
        d.path("M20 32V22Q20 20 23 20H77Q80 20 80 22V32", weight=.64)
        d.rect(43, 30, 14, 2, .8, d.rim, 0)
        d.path("M5 39H95V69Q95 72 92 72H8Q5 72 5 69Z", d.face)
        d.rect(5, 36, 90, 3.6, .5, d.accent, .76)
        d.path("M5 65H95V69Q95 72 92 72H8Q5 72 5 69Z", d.metal, .76)
        d.slots(9, 47, 3, 3, 12)
        d.rect(82, 47, 8, 8, 1.7, d.metal, .65)
        d.circle(86, 51, 1.8, d.accent, 0)
    with d.part("plate-port"):
        d.rect(20, 44, 59, 17, 2.8, d.rim, .8)
        d.rect(22.5, 46.5, 54, 12, 1.4, d.dark if f["tray"] else d.paper, .8)
        if not f["tray"]:
            d.path("M30 54H69", weight=.8)
            return
    with d.part("sliding-carrier"):
        d.rect(24.5, 53, 50, 29.5, 1.8, d.metal)
        d.path("M24.5 53H74.5V77.5H24.5Z", d.paper, .8)
        d.path("M31 55H71V75H28V57Z", d.rim, .8)
        d.path("M31 57.8H70.5V74.5H28.5V60Z", d.wash, 0)
        d.path("M29 69V74H36M70 69V74H63M34 55H40M59 55H65", weight=1.1)
        d.rect(41, 77.6, 17, 2.4, .55, d.dark, 0)
    if f["plate96"]:
        with d.part("microplate"):
            d.path("M32 54H70.5V73.5H28.5V56Z", d.paper, .75)
            d.path("M28.5 73.5H70.5V76H28.5Z", d.glass, .68)
            for row in range(8):
                for col in range(12):
                    d.oval(31.9+3.2*col, 56.4+2.13*row, 1.08, .63, d.accent, 0)


def _objective(d, x, angle, length):
    with d.part("objective", f"translate({x} 36) rotate({angle})"):
        d.path(f"M-4 0H4V{length}L2.5 {length+2}H-2.5L-4 {length}Z", d.metal, .8)
        d.rect(-4, 3.3, 8, 2.5, 0, d.accent, .5)
        d.rect(-2.3, length+2, 4.6, 1.9, .35, d.dark, .68)
        d.path(f"M-4 {length}H4", weight=.58)


def _microscope(d, f):
    # Side elevation. Objective, condenser and illuminator share x = 39.
    with d.part("stand"):
        d.path("M43 22H65C77 22 82 30 82 42V65Q82 74 75 83L74 88H52L62 68V42"
               "Q62 34 54 34H43Z", d.face)
        d.path("M64 26C74 26 78 32 78 43V59L73 56V42Q73 31 64 26Z", d.metal, 0)
        d.path("M58 47H66V75H58Z", d.rim, .8)
        d.rect(62, 43, 5.5, 14, .6, d.paper, .7)
        d.rect(16, 91, 13, 4, 1, d.dark, .75)
        d.rect(68, 91, 13, 4, 1, d.dark, .75)
        d.path("M12 91V88Q12 85.5 15 85L43 82H77Q82 82 85 86L87 91Q87 93 85 93H14Q12 93 12 91Z",
               d.face)
        d.path("M13 89H85", weight=.8)
        d.rect(67, 84.5, 9, 2.2, .6, d.accent, 0)
    with d.part("transmitted-illumination"):
        d.path("M28 83.5V80L32 77H46L50 80V82H43Z", d.metal, .9)
        d.path("M28 80H50", weight=.64)
        d.rect(32, 75, 14, 2.5, .8, d.glass, .7)
        d.path("M31 61H47V65L44 68H34L31 65Z", d.rim, .8)
        d.rect(33, 68, 12, 2.7, .5, d.dark, .65)
        d.path("M32 65H46M31 65H25", weight=.8)
    with d.part("mechanical-stage"):
        d.rect(15, 57.5, 47, 4.2, .65, d.dark, .9)
        d.rect(50, 62, 5, 6, .8, d.metal, .7)
        d.rect(49, 66, 7, 5.3, .5, d.dark, .65)
        if f["slide"]:
            d.rect(21, 55.3, 30, 2.1, .4, d.glass, .58)
            d.path("M56 57V54H47", weight=.85)
    with d.part("coaxial-focus"):
        d.circle(71, 67, 10, d.dark, .9)
        d.circle(71, 67, 7.2, d.rim, .65)
        d.circle(71, 67, 4.4, d.paper, .8)
        for angle in range(0, 360, 18) if d.width<1.8 else ():
            x, y = cos(radians(angle)), sin(radians(angle))
            d.path(f"M{71+8*x:.2f} {67+8*y:.2f}l{x:.2f} {y:.2f}", weight=.5, stroke=d.rim)
    with d.part("eyepiece", "translate(35 27) rotate(-52)"):
        d.rect(-4.2, -27, 8.4, 24, .65, d.metal, .9)
        d.rect(-5, -29, 10, 10, .6, d.dark, .9)
        d.rect(-6, -31, 12, 3, .7, d.ink, .8)
        d.path("M-4.6 -22H4.6", weight=.64, stroke=d.rim)
        d.rect(-5.5, -15, 11, 12, .5, d.paper, .84)
    with d.part("revolving-nosepiece"):
        if f["spare_objectives"]:
            if not f["single_spare"]:
                _objective(d, 28.5, 27, 9.5)
            _objective(d, 49.5, -26, 7.8)
        _objective(d, 39, 0, 13)
        d.path("M28 30H50L55 35L52 38H26L23 35Z", d.rim, .9)
        d.path("M23.5 35H54.5", weight=.7)
        d.rect(29, 29, 20, 3.6, .5, d.dark, .8)
    with d.part("optical-head"):
        d.path("M27 22L33 15H44L51 22V30H27Z", d.paper)
        d.path("M27 26H51", weight=.64)


def _centrifuge(d, f):
    if f["wells12"] and not f["open"]:
        raise ValueError("A visible rotor needs an open lid")
    d.feet(15, 90, 12)
    with d.part("motor-housing"):
        d.path("M6 55Q6 37 28 37H72Q94 37 94 55V77L90 87Q89 90 85 90H15Q11 90 10 87L6 77Z",
               d.face)
        d.path("M6 65Q6 70 13 70H87Q94 70 94 65V77L90 87Q89 90 85 90H15Q11 90 10 87L6 77Z",
               d.metal, .85)
        d.screen(24, 74, 29, 11)
        d.dial(73, 79.5, 5.7)
        for x in (58, 63):
            d.rect(x, 77.5, 3, 3.7, .7, d.accent, .6)
    if not f["open"]:
        with d.part("closed-lid"):
            d.path("M6 50L17 28H83L94 50V61Q94 66 89 66H11Q6 66 6 61Z",d.paper)
            d.path("M6 50L17 28H83L94 50Z",d.wash)
            d.path("M20 45L26 33H74L80 45Z",d.paper,.72)
            d.path("M10 55H90", weight=.65)
            d.rect(39, 60, 22, 6, 1.4, d.dark, .75)
        return
    with d.part("open-lid"):
        d.path("M23 41Q11 38 11 25C11 11 27 5 50 5S89 11 89 25Q89 38 77 41Z", d.face)
        d.oval(50, 23.5, 33.6, 14.3, d.metal, .8)
        d.oval(50, 23.5, 29.7, 11.8, d.paper, .7)
        d.path("M25 23.5C25 18 37 14.5 50 14.5S75 18 75 23.5", weight=.68, stroke=d.rim)
        d.rect(45, 4.5, 10, 4.6, .9, d.dark, .8)
        for x in (25, 65):
            d.rect(x, 36, 10, 5, 1.1, d.rim, .82)
    with d.part("bowl"):
        d.oval(50, 52, 39.5, 16.3, d.rim, .9)
        d.oval(50, 52.5, 36.8, 14.3, d.dark, .7)
    with d.part("rotor"):
        d.oval(50, 53, 30.7, 12.8, d.tint, .76)
        d.oval(50, 51, 30.7, 12.8, d.glass, .8)
        if f["wells12"]:
            with d.part("rotor-seats"):
                for n in range(12):
                    a = radians(30*n+15)
                    x, y = 50+23.5*cos(a), 51+9.1*sin(a)
                    d.oval(x, y, 3.6, 1.95, d.paper, .55)
                    d.oval(x, y, 2.55, 1.22, d.ink, 0)
        else:
            d.oval(50, 51, 26.7, 10.6, d.wash, .65, d.accent)
        d.oval(50, 51, 13, 5.6, d.metal, .68)
        d.path("M43 47H57V51A7 3 0 0 1 43 51Z", d.rim, .75)
        d.oval(50, 47, 7, 3, d.paper, .75)
        d.oval(50, 47, 3, 1.15, d.dark, 0)


def _detector(d, f):
    # Front of a post-mounted photodetector head with a side coaxial port.
    x = 44 if f["connector"] else 50
    y = 40 if f["post"] else 50
    with d.part("photodetector", f"translate({x} {y})"):
        if f["post"]:
            with d.part("mounting-post"):
                d.rect(-6.5, 30, 13, 24, .65, d.metal)
                d.rect(-3.5, 34, 3.8, 19.3, 0, d.paper, 0)
                d.rect(-10, 30, 20, 6.5, 1.1, d.rim, .82)
                d.path("M-6 51H6", weight=.63)
        if f["connector"]:
            with d.part("coaxial-port"):
                d.rect(31, -10, 6, 20, .8, d.dark, .8)
                d.rect(37, -7, 13, 14, .5, d.metal, .92)
                d.path("M40 -7V7M47 -7V7", weight=.68)
                for top in (-9, 7):
                    d.rect(42, top, 3, 2, .4, d.rim, .68)
        with d.part("housing"):
            d.path("M-26 -32H26L32 -26V26L26 32H-26L-32 26V-26Z", d.face)
            d.rect(-29, -29, 58, 58, 5.5, d.paper, .65, d.rim)
            for cx in (-23, 23):
                for cy in (-23, 23):
                    d.circle(cx, cy, 2.6, d.metal, .65)
                    d.circle(cx, cy, 1.15, d.dark, 0)
        with d.part("aperture"):
            d.circle(0, 0, 24.7, d.metal, .9)
            d.circle(0, 0, 21.4, d.dark, .86)
            d.circle(0, 0, 16.8, d.rim, .74)
            d.circle(0, 0, 14.1, d.wash, .7)
        with d.part("sensor"):
            d.rect(-8.6, -8.6, 17.2, 17.2, .8, d.accent, .8)
            d.rect(-6, -6, 12, 12, .25, d.dark, .56, d.glass)


def _pump(d, f):
    d.feet(11, 84, 13)
    with d.part("drive"):
        d.rect(5, 19, 90, 65, 4, d.face)
        d.path("M62 19V84M5 79H95", weight=.75)
        d.screen(67, 26, 23, 11)
        d.dial(78.5, 52, 8.7)
        for x in (68, 76, 84):
            d.rect(x, 66, 5, 4.6, .9, d.paper, .68)
    with d.part("peristaltic-head"):
        d.path("M9 31H58V52A24.5 24.5 0 0 1 9 52Z", d.metal)
        d.path("M14.5 31V52A19 19 0 0 0 52.5 52V31Z", d.paper, .8)
        if f["tubing"]:
            with d.part("tube"):
                d.path("M12 9V52A21.5 21.5 0 0 0 55 52V9H50V52"
                       "A16.5 16.5 0 0 1 17 52V9Z", d.glass, .82)
                d.path("M14.5 10V52A19 19 0 0 0 52.5 52V10", weight=.88, stroke=d.paper)
        for x in (9, 47):
            d.rect(x, 25, 11, 10, .9, d.rim, .76)
            d.path(f"M{x} 29h11", weight=.6)
        with d.part("roller-assembly"):
            d.path("M22 59L33.5 39L45 59Z", d.tint, .8)
            for angle in (30, 150, 270):
                x, y = 33.5+12*cos(radians(angle)), 52+12*sin(radians(angle))
                d.circle(x, y, 4.7, d.paper, .79)
                d.circle(x, y, 2, d.rim, .63)
            d.circle(33.5, 52, 4.7, d.dark, .78)
            d.circle(33.5, 52, 2.1, d.metal, .6)


def _filter(d, f):
    # Orthographic projection of a circular optic viewed obliquely. The two
    # edges have the same curvature. A retaining ring has two tool slots.
    with d.part("optic-edge"):
        if f["mount"]:
            d.path("M44 7H56A31 43 0 0 1 56 93H44Z", d.metal)
            for x in (48, 52):
                d.path(f"M{x} 7A31 43 0 0 1 {x} 93", weight=.6, stroke=d.rim)
            d.oval(44, 50, 31, 43, d.dark)
            d.oval(44, 50, 28, 39.2, d.metal, .8)
            for y in (11.2, 84.3):
                d.rect(42.5, y, 3, 4.5, .25, d.ink, 0)
            d.oval(44, 50, 24.5, 34.6, d.accent, .77)
            d.path("M44 15.4A24.5 34.6 0 0 0 44 84.6"
                   "A21 34.6 0 0 0 44 15.4Z", d.dark, 0)
            cx, rx, ry = 45.6, 22.5, 34.1
        else:
            d.path("M46 7H54A31 43 0 0 1 54 93H46Z", d.tint)
            cx, rx, ry = 46, 31, 43
    with d.part("coated-face"):
        d.oval(cx, 50, rx, ry, d.glass, 0)
        def edge(angle):
            a = radians(angle)
            return f"{cx+rx*cos(a):.3f} {50+ry*sin(a):.3f}"
        arc = f"A{rx} {ry} 0 0 1 "
        d.path(f"M{edge(-50)}{arc}{edge(-20)}L{edge(130)}{arc}{edge(160)}Z", d.wash, 0)
        d.oval(cx, 50, rx, ry, None, .64 if f["mount"] else 1)


_STUDIES = {fn.__name__[1:]: fn for fn in (
    _sample_tube, _incubator, _plate_reader, _microscope, _centrifuge, _detector, _pump, _filter
)}


def render(kind, *, ink="#1D303D", accent="#176F75", paper="#FFFFFF", width=1.45,
           features=None, tint=None, plate_pattern=None):
    """Render one reviewed form on a transparent board. Width is in viewBox units.

    Use #RGB or #RRGGBB colours. The paper colour fills the parts only.
    tint overrides the lightest accent wash. Each stroked mark retains its
    data-weight multiplier for scaling relative to the master line width.
    Pass a dictionary of boolean overrides for the selected kind (see FEATURES).
    """
    if not isinstance(kind, str) or kind not in _STUDIES:
        raise ValueError(f"Expected one of {', '.join(KINDS)}")
    if type(width) not in (int, float) or not isfinite(width) or width <= 0:
        raise ValueError("width must be a finite positive number")
    if features is None:
        features = {}
    defaults = FEATURES[kind]
    if not isinstance(features, dict) or any(k not in defaults or type(v) is not bool
                                             for k, v in features.items()):
        raise ValueError(f"Expected boolean options for {kind}: {', '.join(defaults)}")
    drawing = _Drawing(kind, ink, accent, paper, width, tint)
    drawing.pattern=plate_pattern
    if plate_pattern is not None:
        if (kind!="plate_reader" or not isinstance(plate_pattern,(tuple,list)) or len(plate_pattern)!=2
            or any(type(n)!=int or n<1 or n>24 for n in plate_pattern)):
            raise ValueError("plate_pattern requires verified row and column counts (1-24)")
    _STUDIES[kind](drawing, {**defaults, **features})
    ET.indent(drawing.svg, space="  ")
    return ET.tostring(drawing.svg, encoding="utf-8")
