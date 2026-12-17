"""Data layer for the Explore tab: catalog + popularity loading."""

from __future__ import annotations

import json
import threading
import urllib.error
import xml.etree.ElementTree as ET
import zlib
from typing import Callable, Iterable, List, Optional, Set, Tuple

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib  # noqa: E402

from . import debuglog
from .catalog import load_catalog, merge_catalogs
from .metainfo import system_lang
from .origins import list_remotes
from .popularity import load_popular, popularity_index


FLATHUB = "flathub"


def _searchable_remotes() -> List[Tuple[str, str]]:
    """`(name, title)` of every enabled remote, each name once, in `flatpak
    remotes` order. Flathub alone when the list can't be read, so search
    keeps working on a typical machine."""
    remotes = list_remotes()
    if remotes is None:
        return [(FLATHUB, "Flathub")]
    seen: Set[str] = set()
    out: List[Tuple[str, str]] = []
    for remote in remotes:
        if remote.disabled or remote.name in seen:
            continue
        seen.add(remote.name)
        out.append((remote.name, remote.title))
    return out


class CatalogManager:
    """Owns the catalogs, the Flathub popularity cache and their worker threads.

    `all_apps` merges the catalog of every enabled remote for searching (see
    `catalog.merge_catalogs`); `catalog` is Flathub's own, which the detail
    pages of apps installed from Flathub read.

    Both fetches run in daemon threads and hop back to the GTK main loop via
    GLib.idle_add. `on_loaded` is called from the main loop whenever a fetch
    finishes (or progress updates) so the UI can re-render.
    """

    def __init__(self, on_loaded: Callable[[], None]):
        self._on_loaded = on_loaded
        self.catalog: dict = {}
        self.all_apps: dict = {}
        # Remotes whose catalog has at least one app.
        self.remote_count = 0
        self.catalog_loaded = False
        self.catalog_loading = False
        # A reload asked for while a load runs: that load may have read the old
        # files. `_pending_forced` names the remotes to read again, None all.
        self.catalog_reload_pending = False
        self._pending_forced: Optional[Set[str]] = set()
        self.popularity_hits: list = []
        self.popularity_idx: dict = {}
        self.popularity_loaded = False
        self.popularity_loading = False
        self.popularity_pages_done = 0
        self.popularity_pages_total = 0

    def ensure_catalog(self) -> None:
        if self.catalog_loaded or self.catalog_loading:
            return
        self._load_catalog(forced=set())

    def reload_catalog(self, remotes: Optional[Iterable[str]] = None) -> None:
        """Read the catalogs of `remotes` (every remote's with None) again after
        Flatpak refreshed them; the old ones stay in use until the new ones
        are parsed."""
        if self.catalog_loading:
            self.catalog_reload_pending = True
            if remotes is None or self._pending_forced is None:
                self._pending_forced = None
            else:
                self._pending_forced |= set(remotes)
            return
        if not self.catalog_loaded:
            return
        self._load_catalog(forced=None if remotes is None else set(remotes))

    def _load_catalog(self, forced: Optional[Set[str]]) -> None:
        """Load every searchable remote's catalog, parsing again the ones in
        `forced` (all with None) and taking the rest from memory."""
        self.catalog_loading = True
        lang = system_lang()

        def worker():
            catalogs = []
            for name, title in _searchable_remotes():
                try:
                    data = load_catalog(
                        lang=lang, remote=name, force=forced is None or name in forced,
                    )
                except (OSError, EOFError, ET.ParseError, zlib.error) as exc:
                    debuglog.log("catalog of %s unreadable: %r", name, exc)
                    data = {}
                catalogs.append((name, title, data))
            flathub = next((data for name, _, data in catalogs if name == FLATHUB), {})
            all_apps = merge_catalogs(catalogs)
            remote_count = sum(1 for _, _, data in catalogs if data)

            def finish():
                self.catalog = flathub
                self.all_apps = all_apps
                self.remote_count = remote_count
                self.catalog_loaded = True
                self.catalog_loading = False
                self._on_loaded()
                if self.catalog_reload_pending:
                    forced_next = self._pending_forced
                    self.catalog_reload_pending = False
                    self._pending_forced = set()
                    self._load_catalog(forced=forced_next)
                return False

            GLib.idle_add(finish)

        threading.Thread(target=worker, daemon=True).start()

    def ensure_popularity(self) -> None:
        if self.popularity_loaded or self.popularity_loading:
            return
        self.popularity_loading = True
        self.popularity_pages_done = 0
        self.popularity_pages_total = 0

        def on_progress(done, total, _hits):
            def update():
                self.popularity_pages_done = done
                self.popularity_pages_total = total
                return False
            GLib.idle_add(update)

        def worker():
            try:
                hits = load_popular(on_progress=on_progress)
            except (urllib.error.URLError, OSError, json.JSONDecodeError,
                    ValueError, TimeoutError) as exc:
                debuglog.log("popular hits fetch failed: %r", exc)
                hits = []
            try:
                idx = popularity_index(hits)
            except (TypeError, ValueError, KeyError) as exc:
                debuglog.log("popularity_index failed: %r", exc)
                idx = {}

            def finish():
                self.popularity_hits = hits
                self.popularity_idx = idx
                self.popularity_loaded = True
                self.popularity_loading = False
                self._on_loaded()
                return False

            GLib.idle_add(finish)

        threading.Thread(target=worker, daemon=True).start()

    def retry_popularity(self) -> None:
        """Re-arm the popularity fetch after a network failure.

        `ensure_popularity` short-circuits when popularity_loaded is true,
        so drop the loaded flag (and the empty hits/index that landed on the
        previous attempt) before re-firing the worker.
        """
        self.popularity_loaded = False
        self.popularity_loading = False
        self.popularity_hits = []
        self.popularity_idx = {}
        self.popularity_pages_done = 0
        self.popularity_pages_total = 0
        self.ensure_popularity()
