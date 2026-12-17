"""The detail page's source picker: which remote an installed app comes from.

A button naming the app's current remote. Its popover lists every remote that
carries the app, each with its URL and a check mark on the current one.
Picking another remote only reports the pick; the button keeps naming the
current remote until the caller has moved the app and rebuilt the page.
"""

from __future__ import annotations

from typing import Callable, List

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from .origins import Source


class SourcePicker(Gtk.MenuButton):
    def __init__(
        self, sources: List[Source], current: str, on_pick: Callable[[Source], None],
    ):
        super().__init__()
        self._on_pick = on_pick
        self._current = current
        self._current_title = next(
            (s.title for s in sources if s.remote == current), current,
        )
        self.set_label(self._current_title)
        self.set_tooltip_text("Remote this app is installed from")
        self.set_valign(Gtk.Align.CENTER)

        listbox = Gtk.ListBox()
        listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        for source in sources:
            listbox.append(self._row(source))
        listbox.connect("row-activated", self._on_row_activated, sources)

        popover = Gtk.Popover()
        popover.set_child(listbox)
        self.set_popover(popover)

    @property
    def current_title(self) -> str:
        return self._current_title

    def set_busy(self, busy: bool) -> None:
        self.set_sensitive(not busy)
        self.set_label("Installing…" if busy else self._current_title)

    def _row(self, source: Source) -> Gtk.ListBoxRow:
        title = Gtk.Label(label=source.title, xalign=0.0)
        title.add_css_class("heading")
        url = Gtk.Label(label=source.url, xalign=0.0)
        url.add_css_class("dim-label")
        url.add_css_class("caption")

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_hexpand(True)
        text.append(title)
        text.append(url)

        check = Gtk.Image.new_from_icon_name("object-select-symbolic")
        # Hidden by opacity, not visibility, so every row keeps the same width.
        check.set_opacity(1.0 if source.remote == self._current else 0.0)

        box = Gtk.Box(spacing=18)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(10)
        box.set_margin_end(10)
        box.append(text)
        box.append(check)

        row = Gtk.ListBoxRow()
        row.set_child(box)
        return row

    def _on_row_activated(
        self, _listbox: Gtk.ListBox, row: Gtk.ListBoxRow, sources: List[Source],
    ) -> None:
        self.popdown()
        source = sources[row.get_index()]
        if source.remote != self._current:
            self._on_pick(source)
