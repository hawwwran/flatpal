"""The configured remotes, which of them carry an installed app, and moving
the app to another of them.

The same app can often be had from more than one remote: a dev and a release
channel of one repository, or Flathub and the vendor's own. Flatpak keeps one
origin per installed app, so moving it means reinstalling from the other
remote with `flatpak install --reinstall`, which leaves the app's data in
~/.var/app alone. Flatpak pulls from the new remote before it undeploys the
old copy (`flatpak_dir_install` in common/flatpak-dir.c), so a failed
download leaves the app as it was.

`fetch_sources` and `run_switch` work within one installation (system or
user): a remote of the other installation would install a second copy, not
move this one.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from .host import host_cmd


# A reinstall downloads the whole app; same cap as `update_runner`.
_INSTALL_TIMEOUT_S = 600
# `remote-ls` reads every enumerable remote's summary, which can mean a fetch.
_LIST_TIMEOUT_S = 30


@dataclass(frozen=True)
class Remote:
    name: str
    title: str
    url: str
    scope: str
    disabled: bool


@dataclass(frozen=True)
class Source:
    remote: str
    title: str
    url: str
    # The branch an install from this remote would use: the app's current
    # branch when the remote carries it, else the first one it lists.
    branch: str


def list_remotes(scope: Optional[str] = None) -> Optional[List[Remote]]:
    """The configured remotes of both installations, or only of `scope`, in
    `flatpak remotes` order. None when the call fails."""
    return _list_remotes(_default_runner, scope)


def fetch_sources(app_id: str, scope: str, origin: str, branch: str) -> List[Source]:
    """The remotes of `scope` that carry `app_id`, in `flatpak remotes` order.

    `origin` is always among them, even when `remote-ls` skips it (a
    no-enumerate remote, as a bundle install creates). Returns [] when
    either flatpak call fails, which hides the picker.
    """
    return _fetch(_default_runner, app_id, scope, origin, branch)


def run_switch(app_id: str, scope: str, source: Source) -> Tuple[bool, Optional[str]]:
    """Reinstall `app_id` in `scope` from `source`. Returns `(True, None)`, or
    `(False, msg)` with the stderr tail or the exception text."""
    return _switch(_install_runner, app_id, scope, source)


def _scope_flag(scope: str) -> str:
    return "--user" if scope == "user" else "--system"


def _default_runner(argv):
    return subprocess.run(
        argv, capture_output=True, text=True, check=False, timeout=_LIST_TIMEOUT_S,
    )


def _install_runner(argv):
    return subprocess.run(
        argv, capture_output=True, text=True, check=False, timeout=_INSTALL_TIMEOUT_S,
    )


def _list_remotes(
    runner: Callable[[list], subprocess.CompletedProcess], scope: Optional[str],
) -> Optional[List[Remote]]:
    argv = ["flatpak", "remotes", "--columns=name,title,url,options"]
    if scope:
        argv.insert(2, _scope_flag(scope))
    try:
        res = runner(host_cmd(argv))
    except (OSError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return parse_remotes(res.stdout)


def parse_remotes(text: str) -> List[Remote]:
    """Parse `flatpak remotes --columns=name,title,url,options`. The options
    column carries the installation ("system" or "user") and "disabled"."""
    out: List[Remote] = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.split("\t")]
        while len(cells) < 4:
            cells.append("")
        name, title, url, options_str = cells[:4]
        if not name:
            continue
        options = {o.strip() for o in options_str.split(",")}
        out.append(Remote(
            name=name,
            title=title or name,
            url=url,
            scope="user" if "user" in options else "system",
            disabled="disabled" in options,
        ))
    return out


def _fetch(
    runner: Callable[[list], subprocess.CompletedProcess],
    app_id: str,
    scope: str,
    origin: str,
    branch: str,
) -> List[Source]:
    remotes = _list_remotes(runner, scope)
    if remotes is None:
        return []
    try:
        refs = runner(host_cmd([
            "flatpak", "remote-ls", _scope_flag(scope), "--app",
            "--columns=application,origin,branch",
        ]))
    except (OSError, subprocess.TimeoutExpired):
        return []
    if refs.returncode != 0:
        return []
    return parse_sources(remotes, refs.stdout, app_id, origin, branch)


def parse_sources(
    remotes: List[Remote], refs_text: str, app_id: str, origin: str, branch: str,
) -> List[Source]:
    """Pick the `remotes` that `flatpak remote-ls --app
    --columns=application,origin,branch` lists `app_id` in."""
    branches: dict = {}
    for line in refs_text.splitlines():
        cells = [c.strip() for c in line.split("\t")]
        if len(cells) < 3 or cells[0] != app_id or not cells[1]:
            continue
        branches.setdefault(cells[1], []).append(cells[2])
    if origin:
        branches.setdefault(origin, [branch])

    out: List[Source] = []
    for remote in remotes:
        # `pop` keeps a remote listed twice from yielding two entries.
        carried = branches.pop(remote.name, None)
        if carried is None:
            continue
        chosen = branch if branch in carried else carried[0]
        out.append(Source(
            remote=remote.name, title=remote.title, url=remote.url, branch=chosen,
        ))
    return out


def _switch(
    runner: Callable[[list], subprocess.CompletedProcess],
    app_id: str,
    scope: str,
    source: Source,
) -> Tuple[bool, Optional[str]]:
    # `ID//BRANCH` leaves the arch to flatpak's default; a bare ID would stop
    # to ask when the remote carries more than one branch.
    ref = f"{app_id}//{source.branch}" if source.branch else app_id
    argv = host_cmd([
        "flatpak", "install", "--reinstall", "-y", "--noninteractive",
        _scope_flag(scope), source.remote, ref,
    ])
    try:
        res = runner(argv)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if res.returncode != 0:
        tail = _last_nonempty_line(res.stderr) or _last_nonempty_line(res.stdout)
        return False, tail or f"flatpak install exited {res.returncode}"
    return True, None


def _last_nonempty_line(text: Optional[str]) -> Optional[str]:
    for line in reversed((text or "").splitlines()):
        if line.strip():
            return line.strip()
    return None
