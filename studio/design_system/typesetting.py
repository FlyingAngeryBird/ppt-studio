"""Word-aware text wrapping with FreeType and PPT Master's export metrics."""

import os
import re
import subprocess
import threading
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

LATIN = "Arial"
CJK = ("PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Microsoft YaHei", "Arial Unicode MS")
FAMILY = ", ".join((LATIN, *CJK))
_FONT_LOCK = threading.Lock()
_CONNECTOR = re.compile(r"(?<=[→—–\-/:+·|])(?=[\w])")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff，。！？：；、（）《》“”]+")


@lru_cache(maxsize=32)
def font_path(family, bold):
    filename = f"{family}{' Bold' if bold else ''}"
    candidates = [filename + suffix for suffix in (".ttf", ".ttc", ".otf")]
    if os.name == "nt" and family == LATIN:
        candidates.append("arialbd.ttf" if bold else "arial.ttf")
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, 16).path
        except OSError:
            pass
    for root in (Path("/System/Library/Fonts"), Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"):
        for candidate in candidates:
            for directory in (root, root / "Supplemental"):
                path = directory / candidate
                if path.is_file():
                    return str(path)
    try:
        result = subprocess.run(
            ["fc-match", "-f", "%{family}\n%{file}", filename],
            capture_output=True, text=True, timeout=2, check=True,
        ).stdout.splitlines()
        if len(result) == 2 and family.casefold() in result[0].casefold():
            return result[1]
    except (OSError, subprocess.SubprocessError):
        pass
    return None


@lru_cache(maxsize=128)
def font(families, size, bold):
    for family in families:
        path = font_path(family, bold) or font_path(family, False)
        if path:
            try:
                return ImageFont.truetype(path, size)
            except (OSError, ValueError):
                continue
    return None


_QUANTITY = re.compile(
    r"[+−\-]?\d+(?:,\d{3})*(?:\.\d+)? *(?:个百分点|亿?美元|[万亿千百]?元|万?[单家人件户台套名个]|"
    r"分钟|小时|(?:年 *)?[Qq][1-4](?: *[–—~-] *[Qq]?[1-4])?|年|个月|月|周|日|天|倍|次|期|页|条|项|所|份|例|[%％])")


def _quantities(units):
    """Combine adjacent measured units without ungluing punctuation or tags."""
    if not any(c.isdigit() for u in units for c in u):
        return units
    protected = {offset for m in _QUANTITY.finditer("".join(units))
                 for offset in range(m.start() + 1, m.end())}
    result, offset = [], 0
    for unit in units:
        if offset in protected:
            result[-1] += unit
        else:
            result.append(unit)
        offset += len(unit)
    return result


@lru_cache(maxsize=4)
def editorial_measure(base):
    # Separate immutable measurement caches preserve the historical line-breaking policy.
    return Typesetter(base.measure, lambda value: _quantities(base.protected_units(value)), base.clusters,
                      keep_quantities=True)


class Typesetter:
    def __init__(self, measure, protected_units, clusters, *, keep_quantities=False):
        self.measure = measure
        self.protected_units = protected_units
        self.clusters = clusters
        self.keep_quantities = keep_quantities

    @lru_cache(maxsize=8192)
    def width(self, text, size, bold=False):
        point = round(size * 4)
        latin = font((LATIN,), point, bold)
        cjk = font(CJK, point, bold)
        advance = 0
        run = ""
        current = None
        for char in text:
            selected = cjk if ord(char) >= 0x2E80 else latin
            if selected != current:
                if current and run:
                    with _FONT_LOCK:
                        advance += current.getlength(run) / 4
                run, current = "", selected
            run += char
        if current and run:
            with _FONT_LOCK:
                advance += current.getlength(run) / 4
        exported = self.measure(text, size=size, family=FAMILY, weight="bold" if bold else "normal")
        return max(advance * 1.04, exported)

    def wrap(self, value, size, width, bold=False):
        # A text box is measured repeatedly at identical settings across themes.
        # Only cache short fields. Callers may edit the returned list.
        if len(value) <= 512:
            return list(self._wrapped(value, size, width, bold))
        return self._wrap(value, size, width, bold)

    @lru_cache(maxsize=4096)
    def _wrapped(self, value, size, width, bold):
        return tuple(self._wrap(value, size, width, bold))

    def _wrap_han(self, units, size, width, bold):
        """Probe whole runs without breaking the exporter's punctuation groups."""
        lines = []
        start = 0
        while start < len(units):
            # Estimate a starting cut only. Check both sides using the real widths.
            end = min(len(units), start + max(1, int(width / size)))
            while end > start and self.width("".join(units[start:end]), size, bold) > width:
                end -= 1
            if end == start:
                return None  # An oversized group needs the normal grapheme fallback.
            while end < len(units) and self.width("".join(units[start:end + 1]), size, bold) <= width:
                end += 1
            lines.append("".join(units[start:end]))
            start = end
        return lines

    def ellipsize(self, value, size, width, bold=False):
        """Keep a fitting prefix and never cut a grapheme in the middle."""
        clusters = list(self.clusters(value))
        low, high = 0, len(clusters)
        while low < high:
            mid = (low + high + 1) // 2
            if self.width("".join(clusters[:mid]) + "…", size, bold) <= width:
                low = mid
            else:
                high = mid - 1
        return "".join(clusters[:low]) + "…"

    def _wrap(self, value, size, width, bold):
        lines = []
        for paragraph in value.splitlines() or [""]:
            units = self.protected_units(paragraph)
            if size > 0 and _HAN.fullmatch(paragraph):
                fitted = self._wrap_han(units, size, width, bold)
                if fitted is not None:
                    lines.extend(fitted)
                    continue
            normalized = "".join(units).lstrip()
            if len(normalized) <= 512 and self.width(normalized, size, bold) <= width:
                lines.append(normalized)
                continue
            current = ""
            for unit in units:
                protect = self.keep_quantities and _QUANTITY.match(unit.lstrip())
                for part in ([unit] if protect else _CONNECTOR.split(unit)):
                    candidate = (current + part).lstrip()
                    if self.width(candidate, size, bold) <= width:
                        current = candidate
                        continue
                    if current:
                        lines.append(current)
                        current = ""
                    if self.width(part.lstrip(), size, bold) <= width:
                        current = part.lstrip()
                        continue
                    # Preserve combining characters and emoji sequences even in a long identifier.
                    for cluster in self.clusters(part.lstrip()):
                        if current and self.width(current + cluster, size, bold) > width:
                            lines.append(current)
                            current = ""
                        current += cluster
            lines.append(current)
        return lines
