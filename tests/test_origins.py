"""Tests for listing remotes, finding an app's remotes and the reinstall
that moves it.

The flatpak calls are injected through the runner parameter of `_fetch`,
`_list_remotes` and `_switch`, so nothing here touches the network or the
installation.
"""

import subprocess
import unittest
from types import SimpleNamespace

from flatpal.origins import (
    Remote, Source, _fetch, _list_remotes, _switch, parse_remotes, parse_sources,
)


REMOTES = (
    "flathub\tFlathub\thttps://dl.flathub.org/repo/\tsystem\n"
    "hwnhub-dev\thwnhub-dev\thttps://example.org/hwnhub/dev/\tsystem\n"
    "flatpal-origin\thwnhub\thttps://example.org/hwnhub/\tsystem\n"
    "untitled\t\thttps://example.org/untitled/\tsystem\n"
)

REFS = (
    "org.other.App\tflathub\tstable\n"
    "com.example.Player\thwnhub-dev\tstable\n"
    "com.example.Player\tflatpal-origin\tstable\n"
)


def _ok(stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=0, stdout=stdout, stderr=stderr)


def _fail(returncode: int, stdout: str = "", stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class TestParseRemotes(unittest.TestCase):
    def test_reads_name_title_url_in_order(self):
        remotes = parse_remotes(REMOTES)
        self.assertEqual(
            [r.name for r in remotes],
            ["flathub", "hwnhub-dev", "flatpal-origin", "untitled"],
        )
        self.assertEqual(
            remotes[2],
            Remote("flatpal-origin", "hwnhub", "https://example.org/hwnhub/", "system", False),
        )

    def test_untitled_remote_falls_back_to_its_name(self):
        self.assertEqual(parse_remotes(REMOTES)[3].title, "untitled")

    def test_scope_and_disabled_come_from_options(self):
        remotes = parse_remotes(
            "flathub\tFlathub\thttps://dl.flathub.org/repo/\tuser\n"
            "old\tOld\thttps://example.org/old/\tsystem,disabled\n"
        )
        self.assertEqual((remotes[0].scope, remotes[0].disabled), ("user", False))
        self.assertEqual((remotes[1].scope, remotes[1].disabled), ("system", True))

    def test_short_and_blank_lines(self):
        remotes = parse_remotes("\nbare\n")
        self.assertEqual(remotes, [Remote("bare", "bare", "", "system", False)])


class TestListRemotes(unittest.TestCase):
    def test_scope_flag_only_when_asked(self):
        seen = []

        def runner(argv):
            seen.append(argv)
            return _ok(REMOTES)

        _list_remotes(runner, None)
        _list_remotes(runner, "user")
        self.assertNotIn("--system", seen[0])
        self.assertNotIn("--user", seen[0])
        self.assertIn("--user", seen[1])

    def test_failure_returns_none(self):
        self.assertIsNone(_list_remotes(lambda argv: _fail(1), None))

    def test_timeout_returns_none(self):
        def runner(argv):
            raise subprocess.TimeoutExpired(cmd="flatpak", timeout=30)

        self.assertIsNone(_list_remotes(runner, None))


class TestParseSources(unittest.TestCase):
    REMOTES = parse_remotes(REMOTES)

    def _sources(self, refs, origin="", branch="stable", remotes=None):
        return parse_sources(
            remotes or self.REMOTES, refs, "com.example.Player", origin, branch,
        )

    def test_lists_only_remotes_that_carry_the_app_in_remotes_order(self):
        sources = self._sources(REFS, origin="flatpal-origin")
        self.assertEqual([s.remote for s in sources], ["hwnhub-dev", "flatpal-origin"])

    def test_title_and_url_come_from_the_remote(self):
        sources = self._sources(REFS, origin="flatpal-origin")
        self.assertEqual(
            sources[1],
            Source("flatpal-origin", "hwnhub", "https://example.org/hwnhub/", "stable"),
        )

    def test_origin_missing_from_remote_ls_is_still_listed(self):
        # A no-enumerate remote is skipped by `remote-ls` but is the app's origin.
        refs = "com.example.Player\thwnhub-dev\tstable\n"
        sources = self._sources(refs, origin="flatpal-origin")
        self.assertEqual([s.remote for s in sources], ["hwnhub-dev", "flatpal-origin"])

    def test_prefers_the_current_branch(self):
        refs = (
            "com.example.Player\thwnhub-dev\tbeta\n"
            "com.example.Player\thwnhub-dev\tstable\n"
        )
        self.assertEqual(self._sources(refs)[0].branch, "stable")

    def test_falls_back_to_the_first_listed_branch(self):
        refs = "com.example.Player\thwnhub-dev\tbeta\n"
        self.assertEqual(self._sources(refs)[0].branch, "beta")

    def test_remote_listed_twice_yields_one_source(self):
        remotes = self.REMOTES + [self.REMOTES[1]]
        sources = self._sources(REFS, remotes=remotes)
        self.assertEqual([s.remote for s in sources], ["hwnhub-dev", "flatpal-origin"])

    def test_short_and_blank_lines_are_skipped(self):
        refs = "\ncom.example.Player\n" + REFS
        self.assertEqual(len(self._sources(refs)), 2)


class TestFetch(unittest.TestCase):
    def test_both_calls_use_the_scope(self):
        seen = []

        def runner(argv):
            seen.append(argv)
            return _ok(REMOTES if "remotes" in argv else REFS)

        _fetch(runner, "com.example.Player", "user", "hwnhub-dev", "stable")
        self.assertEqual(len(seen), 2)
        for argv in seen:
            self.assertIn("--user", argv)
            self.assertNotIn("--system", argv)

    def test_failed_call_returns_empty(self):
        def runner(argv):
            return _fail(1) if "remote-ls" in argv else _ok(REMOTES)

        self.assertEqual(_fetch(runner, "com.example.Player", "system", "", "stable"), [])

    def test_timeout_returns_empty(self):
        def runner(argv):
            raise subprocess.TimeoutExpired(cmd="flatpak", timeout=30)

        self.assertEqual(_fetch(runner, "com.example.Player", "system", "", "stable"), [])


class TestSwitch(unittest.TestCase):
    SOURCE = Source("hwnhub-dev", "hwnhub-dev", "https://example.org/hwnhub/dev/", "stable")

    def test_reinstalls_the_branch_from_the_chosen_remote(self):
        seen = {}

        def runner(argv):
            seen["argv"] = argv
            return _ok()

        ok, err = _switch(runner, "com.example.Player", "system", self.SOURCE)
        self.assertTrue(ok)
        self.assertIsNone(err)
        argv = seen["argv"]
        self.assertIn("--reinstall", argv)
        self.assertIn("--noninteractive", argv)
        self.assertIn("--system", argv)
        self.assertEqual(argv[-2:], ["hwnhub-dev", "com.example.Player//stable"])

    def test_user_scope_passes_user_flag(self):
        seen = {}

        def runner(argv):
            seen["argv"] = argv
            return _ok()

        _switch(runner, "com.example.Player", "user", self.SOURCE)
        self.assertIn("--user", seen["argv"])
        self.assertNotIn("--system", seen["argv"])

    def test_failure_returns_stderr_tail(self):
        ok, err = _switch(
            lambda argv: _fail(1, stderr="Looking for matches\nerror: Nothing matches\n"),
            "com.example.Player", "system", self.SOURCE,
        )
        self.assertFalse(ok)
        self.assertEqual(err, "error: Nothing matches")

    def test_failure_without_output_names_the_exit_code(self):
        ok, err = _switch(lambda argv: _fail(3), "com.example.Player", "system", self.SOURCE)
        self.assertFalse(ok)
        self.assertEqual(err, "flatpak install exited 3")

    def test_missing_binary_returns_exception_text(self):
        def runner(argv):
            raise FileNotFoundError("flatpak-spawn not found")

        ok, err = _switch(runner, "com.example.Player", "system", self.SOURCE)
        self.assertFalse(ok)
        self.assertIn("flatpak-spawn not found", err)


if __name__ == "__main__":
    unittest.main()
