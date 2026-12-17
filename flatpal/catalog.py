"""AppStream catalog loader: every remote's, merged for Explore, and any
remote's for an app from it.

Parses the aggregated `appstream.xml.gz` shipped by Flatpak into a dict keyed
by app-id. Reuses `metainfo.parse_component` so catalog entries have the same
shape as installed-app metainfo dicts; only an extra `cached_icon` path is
added (pointing at the icon Flatpak already extracted to disk).
"""

from __future__ import annotations

import gzip
import io
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from .metainfo import parse_component


# Flatpak keeps each remote's catalog at one of two locations depending on
# whether the remote was added system-wide or `--user`. Architecture
# matches `os.uname().machine` (x86_64, aarch64, …).
_FLATPAK_BASES: tuple = (
    Path("/var/lib/flatpak"),
    Path(os.path.expanduser("~/.local/share/flatpak")),
)
ARCH = os.uname().machine
ICON_SIZES = ("128x128", "64x64")

_CACHE: dict = {}


def _catalog_candidates(remote: str = "flathub") -> List[Path]:
    """Possible appstream.xml.gz locations, in priority order (system first)."""
    return [
        base / "appstream" / remote / ARCH / "active" / "appstream.xml.gz"
        for base in _FLATPAK_BASES
    ]


def _icon_root_candidates(remote: str = "flathub") -> List[Path]:
    """Possible icon-cache roots, parallel to the catalog locations."""
    return [
        base / "appstream" / remote / ARCH / "active" / "icons"
        for base in _FLATPAK_BASES
    ]


def catalog_icon_path(
    app_id: str,
    icon_root: Optional[Path] = None,
    icon_roots: Optional[Iterable[Path]] = None,
) -> Optional[Path]:
    """Return the largest available cached icon for `app_id`, or None.

    `icon_root` is the legacy single-root override (still used by tests).
    `icon_roots` overrides the full search list.
    """
    if icon_root is not None:
        roots: Iterable[Path] = [icon_root]
    elif icon_roots is not None:
        roots = icon_roots
    else:
        roots = _icon_root_candidates()
    for root in roots:
        for size in ICON_SIZES:
            candidate = root / size / f"{app_id}.png"
            if candidate.is_file():
                return candidate
    return None


def parse_catalog(
    source,
    lang: Optional[str] = None,
    icon_root: Optional[Path] = None,
    icon_roots: Optional[Iterable[Path]] = None,
) -> dict:
    """Parse `<components>…</components>` XML into `{app_id: entry}`.

    `source` may be:
      - a `str` of XML text (tests, smaller inputs), or
      - a file-like object (production: a `gzip.open` stream of the on-disk
        catalog, ~50 MB decompressed).

    We use `ET.iterparse` with `elem.clear()` after each `<component>` so the
    peak memory stays in the low MBs even for the full Flathub catalog,
    instead of building one ~50 MB ElementTree in memory.

    Entries match `metainfo.parse_component` output plus:
      - `cached_icon`: Path to the largest cached PNG, or None.
    """
    if isinstance(source, str):
        source = io.BytesIO(source.encode("utf-8"))

    out: dict = {}
    # Canonical iterparse pattern: grab the root via the first `start` event
    # so we can both clear()-and-remove() each <component> after processing.
    # Without the remove(), empty shells stay attached to <components> and
    # iterparse's memory savings are partly undone (~400 KB on the full Flathub
    # catalog of ~4000 entries).
    it = ET.iterparse(source, events=("start", "end"))
    try:
        _, root_elem = next(it)  # opening <components>
    except StopIteration:
        return {}
    except ET.ParseError:
        return {}

    try:
        for event, elem in it:
            if event != "end" or elem.tag != "component":
                continue
            entry = parse_component(elem, lang)
            app_id = entry["id"]
            if app_id:
                entry["cached_icon"] = catalog_icon_path(
                    app_id, icon_root=icon_root, icon_roots=icon_roots,
                )
                out[app_id] = entry
            elem.clear()
            root_elem.remove(elem)
    except ET.ParseError:
        return {}
    return out


def load_catalog(
    lang: Optional[str] = None,
    *,
    path: Optional[Path] = None,
    force: bool = False,
    remote: str = "flathub",
) -> dict:
    """Read + parse the on-disk catalog of `remote` (Flathub's by default).
    Memoized per remote and lang.

    `path` overrides the default search (system → user). When omitted we try
    each candidate in order and use the first one that opens; this covers
    machines where Flathub is added with `--user`.

    Returns an empty dict if no catalog is readable.
    """
    cache_key = (lang, str(path) if path else f"auto:{remote}")
    if not force and cache_key in _CACHE:
        return _CACHE[cache_key]

    candidates: List[Path] = [path] if path is not None else _catalog_candidates(remote)
    parsed: Optional[dict] = None
    for target in candidates:
        try:
            # Stream the gzip output straight into iterparse so peak memory
            # stays bounded; the full catalog is ~50 MB decompressed.
            with gzip.open(target, "rb") as f:
                parsed = parse_catalog(
                    f, lang=lang, icon_roots=_icon_root_candidates(remote),
                )
            break
        except (OSError, EOFError):
            continue

    if parsed is None:
        _CACHE[cache_key] = {}
        return _CACHE[cache_key]

    _CACHE[cache_key] = parsed
    return parsed


def merge_catalogs(catalogs: Iterable[Tuple[str, str, dict]]) -> dict:
    """Merge per-remote catalogs into one `{app_id: entry}` for searching.

    `catalogs` holds `(remote name, remote title, catalog)` in priority order.
    An app that several remotes carry takes its entry from the first of them.
    Each merged entry is a copy with `remote` (that first remote's name) and
    `remote_titles` (the title of every remote that carries it) added; the
    per-remote catalogs are memoised and shared, so they stay untouched.
    """
    out: dict = {}
    for name, title, catalog in catalogs:
        for app_id, entry in catalog.items():
            merged = out.get(app_id)
            if merged is None:
                merged = dict(entry)
                merged["remote"] = name
                merged["remote_titles"] = []
                out[app_id] = merged
            if title not in merged["remote_titles"]:
                merged["remote_titles"].append(title)
    return out


def cached_catalog(remote: str, lang: Optional[str] = None) -> Optional[dict]:
    """The memoised catalog of `remote`, or None when it hasn't been read yet.
    Never reads the disk, so the main thread can ask."""
    return _CACHE.get((lang, f"auto:{remote}"))


def clear_cache() -> None:
    """Drop the memoized catalogs. Used by tests to keep instances isolated."""
    _CACHE.clear()
