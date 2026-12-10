"""A project's own app icon for the window's avatars: its Android launcher icon (an adaptive icon of vector paths,
or a PNG/WebP), drawn as an SVG a browser can show. None when a project has no icon it can read, and the window
keeps the coloured initials then.

Android's vector drawables are close to SVG already: paths, fills, strokes, groups with transforms, clip paths and
gradients. An adaptive icon is a 108×108 canvas of background and foreground of which the middle 72×72 is shown."""

import base64
import html
import re
import xml.etree.ElementTree as ET
from pathlib import Path

A = "{http://schemas.android.com/apk/res/android}"
AAPT = "{http://schemas.android.com/aapt}"
_CACHE: dict = {}
# an older square icon (not adaptive) has a margin round its tile: its middle, so the tile fills the round avatar
LEGACY_VIEW = "13 13 82 82"


def _app_icon_ref(manifest: Path) -> str | None:
    try:
        text = manifest.read_text()
    except OSError:
        return None
    app = re.search(r"<application\b[^>]*>", text, re.S)
    m = re.search(r'android:icon="(@[a-z]+/[A-Za-z0-9_]+)"', app.group(0) if app else "")
    return m.group(1) if m else None


def _module(folder: Path) -> Path | None:
    """The phone app's module: app/, else mobile/ (Alarmy), else any module whose manifest names an app icon (a
    watch app last)."""
    found = [m.parent.parent.parent for m in folder.glob("*/src/main/AndroidManifest.xml")]
    rank = lambda d: (0 if d.name == "app" else 1 if d.name == "mobile" else 3 if "wear" in d.name else 2, d.name)
    for d in sorted(found, key=rank):
        if _app_icon_ref(d / "src" / "main" / "AndroidManifest.xml"):
            return d
    return None


def _res_dirs(folder: Path) -> list[Path]:
    mod = _module(folder)
    return [mod / "src" / "main" / "res"] if mod and (mod / "src" / "main" / "res").is_dir() else []


def _manifest_icon(folder: Path) -> str | None:
    mod = _module(folder)
    return _app_icon_ref(mod / "src" / "main" / "AndroidManifest.xml") if mod else None


def _find(res: Path, ref: str) -> Path | None:
    """@drawable/name or @mipmap/name -> its best file: an XML (any density) first, else the largest raster."""
    kind, name = ref[1:].split("/", 1)
    xmls, rasters = [], []
    for d in sorted(res.glob(f"{kind}*")) + sorted(res.glob("drawable*" if kind == "mipmap" else "mipmap*")):
        if "-night" in d.name:
            continue
        for f in d.glob(name + ".*"):
            (xmls if f.suffix == ".xml" else rasters).append(f)
    order = ["anydpi-v26", "anydpi", ""]  # the plain adaptive icon before a v33 copy (it only adds the monochrome)
    xmls.sort(key=lambda f: next((i for i, k in enumerate(order) if k and k in f.parent.name), len(order)))
    if xmls:
        return xmls[0]
    dens = ["xxxhdpi", "xxhdpi", "xhdpi", "hdpi", "mdpi"]
    rasters.sort(key=lambda f: next((i for i, k in enumerate(dens) if f.parent.name.endswith(k)), len(dens)))
    return rasters[0] if rasters else None


def _colours(res: Path) -> dict:
    out = {}
    for f in res.glob("values*/*.xml"):
        if "-night" in f.parent.name:
            continue
        try:
            for c in ET.parse(f).getroot().iter("color"):
                if c.get("name") and c.text:
                    out.setdefault(c.get("name"), c.text.strip())
        except (ET.ParseError, OSError):
            continue
    return out


def _colour(value: str | None, colours: dict) -> tuple[str, float] | None:
    """#RGB/#ARGB/#RRGGBB/#AARRGGBB or @color/name -> (#rrggbb, opacity)."""
    seen = 0
    while value and value.startswith("@color/") and seen < 5:
        value, seen = colours.get(value[7:]), seen + 1
    if not value or not value.startswith("#"):
        return None
    h = value[1:]
    if len(h) in (3, 4):
        h = "".join(ch * 2 for ch in h)
    if len(h) == 6:
        return "#" + h.lower(), 1.0
    if len(h) == 8:
        return "#" + h[2:].lower(), int(h[:2], 16) / 255
    return None


def _q(text) -> str:
    """A value from a project's files, safe inside an SVG attribute."""
    return html.escape(str(text or ""), quote=True)


def _n(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class _Svg:
    def __init__(self, colours: dict):
        self.colours, self.defs, self.n = colours, [], 0

    def _id(self, kind: str) -> str:
        self.n += 1
        return f"{kind}{self.n}"

    def _paint(self, el, attr: str):
        """The fill or stroke of a path: a colour, or a gradient written inside it (aapt:attr)."""
        for inner in el.findall(f"{AAPT}attr"):
            if inner.get("name") == f"android:{attr}":
                g = inner.find("gradient")
                if g is not None:
                    return self._gradient(g), 1.0
        c = _colour(el.get(A + attr), self.colours)
        return c if c else (None, 1.0)

    def _gradient(self, g) -> str:
        gid = self._id("g")
        kind = g.get(A + "type") or "linear"
        stops = []
        items = g.findall("item")
        if items:
            for it in items:
                c = _colour(it.get(A + "color"), self.colours) or ("#000000", 1.0)
                stops.append((float(it.get(A + "offset") or 0), c))
        else:
            for off, key in ((0, "startColor"), (0.5, "centerColor"), (1, "endColor")):
                c = _colour(g.get(A + key), self.colours)
                if c:
                    stops.append((off, c))
        st = "".join(f'<stop offset="{o}" stop-color="{c}" stop-opacity="{a:.3f}"/>' for o, (c, a) in stops)
        if kind == "radial":
            self.defs.append(f'<radialGradient id="{gid}" gradientUnits="userSpaceOnUse" cx="{_n(g.get(A + "centerX"), 0)}" '
                             f'cy="{_n(g.get(A + "centerY"), 0)}" r="{_n(g.get(A + "gradientRadius"), 1)}">{st}</radialGradient>')
        else:
            self.defs.append(f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" x1="{_n(g.get(A + "startX"), 0)}" '
                             f'y1="{_n(g.get(A + "startY"), 0)}" x2="{_n(g.get(A + "endX"), 0)}" y2="{_n(g.get(A + "endY"), 0)}">{st}</linearGradient>')
        return f"url(#{gid})"

    def _num(self, el, key, default):
        try:
            return float(el.get(A + key) or default)
        except ValueError:
            return default

    def node(self, el) -> str:
        tag = el.tag
        if tag == "path":
            d = el.get(A + "pathData")
            if not d:
                return ""
            fill, fa = self._paint(el, "fillColor")
            stroke, sa = self._paint(el, "strokeColor")
            attrs = [f'd="{_q(d)}"', f'fill="{fill or "none"}"']
            if fill:
                attrs.append(f'fill-opacity="{fa * self._num(el, "fillAlpha", 1):.3f}"')
                if el.get(A + "fillType") == "evenOdd":
                    attrs.append('fill-rule="evenodd"')
            if stroke:
                attrs += [f'stroke="{stroke}"', f'stroke-opacity="{sa * self._num(el, "strokeAlpha", 1):.3f}"',
                          f'stroke-width="{self._num(el, "strokeWidth", 0)}"',
                          f'stroke-linecap="{_q(el.get(A + "strokeLineCap") or "butt")}"',
                          f'stroke-linejoin="{_q(el.get(A + "strokeLineJoin") or "miter")}"']
            return f"<path {' '.join(attrs)}/>"
        if tag == "group":
            px, py = self._num(el, "pivotX", 0), self._num(el, "pivotY", 0)
            t = (f"translate({self._num(el, 'translateX', 0) + px} {self._num(el, 'translateY', 0) + py}) "
                 f"rotate({self._num(el, 'rotation', 0)}) scale({self._num(el, 'scaleX', 1)} {self._num(el, 'scaleY', 1)}) "
                 f"translate({-px} {-py})")
            body, clip = "", None
            for child in el:
                if child.tag == "clip-path" and child.get(A + "pathData"):
                    clip = self._id("c")
                    self.defs.append(f'<clipPath id="{clip}"><path d="{_q(child.get(A + "pathData"))}"/></clipPath>')
                else:
                    body += self.node(child)
            inner = f'<g clip-path="url(#{clip})">{body}</g>' if clip else body
            return f'<g transform="{t}">{inner}</g>'
        return ""

    def vector(self, root, size: float) -> str:
        """A <vector> scaled to fill size×size."""
        vw, vh = self._num(root, "viewportWidth", 24), self._num(root, "viewportHeight", 24)
        body, clip = "", None
        for child in root:
            if child.tag == "clip-path" and child.get(A + "pathData"):
                clip = self._id("c")
                self.defs.append(f'<clipPath id="{clip}"><path d="{_q(child.get(A + "pathData"))}"/></clipPath>')
            else:
                body += self.node(child)
        if clip:
            body = f'<g clip-path="url(#{clip})">{body}</g>'
        alpha = self._num(root, "alpha", 1)
        return f'<g transform="scale({size / vw} {size / vh})" opacity="{alpha}">{body}</g>'


def _layer(path: Path | None, svg: _Svg, size: float, res: Path, depth: int = 0) -> str | None:
    """One layer of the icon (size×size): a vector, an inset vector, or a picture."""
    if path is None or depth > 3:
        return None
    if path.suffix in (".png", ".webp", ".jpg"):
        kind = "png" if path.suffix == ".png" else "webp" if path.suffix == ".webp" else "jpeg"
        data = base64.b64encode(path.read_bytes()).decode()
        return f'<image width="{size}" height="{size}" href="data:image/{kind};base64,{data}"/>'
    try:
        root = ET.parse(path).getroot()
    except (ET.ParseError, OSError):
        return None
    if root.tag == "vector":
        return svg.vector(root, size)
    if root.tag == "inset":
        inset = root.get(A + "inset") or "0"
        frac = float(inset[:-1]) / 100 if inset.endswith("%") else 0.0
        ref = root.get(A + "drawable")
        inner = _layer(_find(res, ref), svg, size * (1 - 2 * frac), res, depth + 1) if ref else None
        return f'<g transform="translate({size * frac} {size * frac})">{inner}</g>' if inner else None
    if root.tag == "layer-list":
        parts = []
        for item in root.iter("item"):
            ref = item.get(A + "drawable")
            part = _layer(_find(res, ref), svg, size, res, depth + 1) if ref else None
            if part:
                parts.append(part)
        return "".join(parts) or None
    return None


def _build(folder: Path) -> str | None:
    ref = _manifest_icon(folder)
    for res in _res_dirs(folder):
        if not ref:
            return None
        icon = _find(res, ref)
        if icon is None:
            return None
        colours = _colours(res)
        svg = _Svg(colours)
        if icon.suffix != ".xml":
            body = _layer(icon, svg, 108, res)
            return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{LEGACY_VIEW}">{body}</svg>' if body else None
        try:
            root = ET.parse(icon).getroot()
        except (ET.ParseError, OSError):
            return None
        if root.tag == "adaptive-icon":
            layers = []
            for part in ("background", "foreground"):
                el = root.find(part)
                if el is None:
                    continue
                d = el.get(A + "drawable") or ""
                if d.startswith("@color/") or d.startswith("#"):
                    c = _colour(d, colours)
                    if c:
                        layers.append(f'<rect width="108" height="108" fill="{c[0]}" fill-opacity="{c[1]:.3f}"/>')
                    continue
                inner = el.find("*")  # a drawable written inside the layer
                part_svg = svg.vector(inner, 108) if inner is not None and inner.tag == "vector" else \
                    _layer(_find(res, d), svg, 108, res) if d.startswith("@") else None
                if part_svg:
                    layers.append(part_svg)
            if not layers:
                return None
            body = "".join(layers)
            return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="18 18 72 72"><defs>{"".join(svg.defs)}</defs>'
                    f"{body}</svg>")
        body = _layer(icon, svg, 108, res)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{LEGACY_VIEW}"><defs>{"".join(svg.defs)}</defs>'
                f"{body}</svg>") if body else None
    return None


def _web_icon(folder: Path) -> str | None:
    """A project that isn't an Android app may still have an icon of its own (ai's web/icon.png)."""
    for rel in ("web/icon.png", "icon.png", "assets/icon.png"):
        f = folder / rel
        if f.is_file() and f.stat().st_size < 600_000:
            data = base64.b64encode(f.read_bytes()).decode()
            return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 108 108"><image width="108" height="108" '
                    f'href="data:image/png;base64,{data}"/></svg>')
    return None


def icon_svg(folder: Path) -> str | None:
    """The project's icon as SVG, or None. Kept until its manifest or res folder changes."""
    folder = Path(folder)
    stamp = []
    mod = _module(folder) or folder / "app"
    for p in (mod / "src" / "main" / "AndroidManifest.xml", mod / "src" / "main" / "res", folder / "web" / "icon.png"):
        try:
            stamp.append(p.stat().st_mtime)
        except OSError:
            stamp.append(0)
    key = str(folder)
    if key in _CACHE and _CACHE[key][0] == stamp:
        return _CACHE[key][1]
    try:
        out = _build(folder) or _web_icon(folder)
    except Exception:  # a drawable this can't read: the initials instead
        out = None
    _CACHE[key] = (stamp, out)
    return out
