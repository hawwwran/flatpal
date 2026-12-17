"""Tests for the AppStream catalog parser, loader and merge."""

import gzip
import tempfile
import unittest
from pathlib import Path

from flatpal import catalog


SAMPLE_CATALOG = """<?xml version="1.0" encoding="UTF-8"?>
<components version="0.14" origin="flathub">

  <component type="desktop-application">
    <id>com.example.Alpha</id>
    <name>Alpha</name>
    <name xml:lang="cs">Alfa</name>
    <summary>Make alphas happen</summary>
    <summary xml:lang="cs">Vytvořte alfy</summary>
    <developer><name>Alpha Team</name></developer>
    <project_license>MIT</project_license>
    <url type="homepage">https://alpha.example</url>
    <description>
      <p>Alpha does cool things.</p>
    </description>
    <screenshots>
      <screenshot type="default">
        <image type="source">https://alpha.example/shot.png</image>
        <caption>Main window</caption>
      </screenshot>
    </screenshots>
    <icon type="cached" width="128" height="128">com.example.Alpha.png</icon>
  </component>

  <component type="desktop-application">
    <id>com.example.Beta</id>
    <name>Beta</name>
    <summary>The other one</summary>
    <developer_name>Beta Author</developer_name>
    <project_license>GPL-3.0</project_license>
    <url type="homepage">https://beta.example</url>
    <url type="bugtracker">https://beta.example/bugs</url>
  </component>

  <!-- Edge case: no <id>, should be skipped. -->
  <component type="desktop-application">
    <name>Anonymous</name>
    <summary>No id, ignored</summary>
  </component>

</components>
"""


class TestParseCatalog(unittest.TestCase):
    def setUp(self):
        catalog.clear_cache()

    def test_basic_parse_returns_dict_by_app_id(self):
        cat = catalog.parse_catalog(SAMPLE_CATALOG)
        self.assertEqual(set(cat.keys()), {"com.example.Alpha", "com.example.Beta"})

    def test_entry_shape_matches_metainfo(self):
        cat = catalog.parse_catalog(SAMPLE_CATALOG)
        alpha = cat["com.example.Alpha"]
        for key in (
            "id", "name", "summary", "description_markup",
            "developer_name", "project_license", "categories",
            "urls", "screenshots", "releases", "cached_icon",
        ):
            self.assertIn(key, alpha)

    def test_localisation_picked(self):
        cat_cz = catalog.parse_catalog(SAMPLE_CATALOG, lang="cs")
        self.assertEqual(cat_cz["com.example.Alpha"]["name"], "Alfa")
        self.assertEqual(cat_cz["com.example.Alpha"]["summary"], "Vytvořte alfy")

    def test_localisation_falls_back_to_english(self):
        cat = catalog.parse_catalog(SAMPLE_CATALOG)
        self.assertEqual(cat["com.example.Alpha"]["name"], "Alpha")
        self.assertEqual(cat["com.example.Beta"]["summary"], "The other one")

    def test_developer_legacy_form(self):
        cat = catalog.parse_catalog(SAMPLE_CATALOG)
        self.assertEqual(cat["com.example.Beta"]["developer_name"], "Beta Author")

    def test_developer_new_form(self):
        cat = catalog.parse_catalog(SAMPLE_CATALOG)
        self.assertEqual(cat["com.example.Alpha"]["developer_name"], "Alpha Team")

    def test_screenshots_parsed(self):
        cat = catalog.parse_catalog(SAMPLE_CATALOG)
        shots = cat["com.example.Alpha"]["screenshots"]
        self.assertEqual(len(shots), 1)
        self.assertEqual(shots[0]["source_url"], "https://alpha.example/shot.png")

    def test_urls_parsed(self):
        cat = catalog.parse_catalog(SAMPLE_CATALOG)
        self.assertEqual(cat["com.example.Beta"]["urls"]["homepage"], "https://beta.example")
        self.assertEqual(cat["com.example.Beta"]["urls"]["bugtracker"], "https://beta.example/bugs")

    def test_id_less_component_skipped(self):
        cat = catalog.parse_catalog(SAMPLE_CATALOG)
        self.assertEqual(len(cat), 2)
        for entry in cat.values():
            self.assertTrue(entry["id"])

    def test_empty_string(self):
        self.assertEqual(catalog.parse_catalog(""), {})

    def test_malformed_xml(self):
        self.assertEqual(catalog.parse_catalog("<bad"), {})

    def test_cached_icon_resolves_with_custom_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "128x128").mkdir()
            png = root / "128x128" / "com.example.Alpha.png"
            png.write_bytes(b"FAKE")
            cat = catalog.parse_catalog(SAMPLE_CATALOG, icon_root=root)
            self.assertEqual(cat["com.example.Alpha"]["cached_icon"], png)
            self.assertIsNone(cat["com.example.Beta"]["cached_icon"])

    def test_cached_icon_prefers_128(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "128x128").mkdir()
            (root / "64x64").mkdir()
            big = root / "128x128" / "com.example.Alpha.png"
            small = root / "64x64" / "com.example.Alpha.png"
            big.write_bytes(b"BIG")
            small.write_bytes(b"sm")
            self.assertEqual(
                catalog.catalog_icon_path("com.example.Alpha", icon_root=root),
                big,
            )

    def test_cached_icon_falls_back_to_64(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "64x64").mkdir()
            small = root / "64x64" / "com.example.Alpha.png"
            small.write_bytes(b"sm")
            self.assertEqual(
                catalog.catalog_icon_path("com.example.Alpha", icon_root=root),
                small,
            )


class TestLoadCatalog(unittest.TestCase):
    def setUp(self):
        catalog.clear_cache()

    def test_loads_gzipped_xml(self):
        with tempfile.TemporaryDirectory() as tmp:
            gz_path = Path(tmp) / "appstream.xml.gz"
            with gzip.open(gz_path, "wt", encoding="utf-8") as f:
                f.write(SAMPLE_CATALOG)
            cat = catalog.load_catalog(path=gz_path)
        self.assertIn("com.example.Alpha", cat)

    def test_missing_file_returns_empty_dict(self):
        cat = catalog.load_catalog(path=Path("/nonexistent/nowhere.xml.gz"))
        self.assertEqual(cat, {})

    def test_memoised(self):
        with tempfile.TemporaryDirectory() as tmp:
            gz_path = Path(tmp) / "appstream.xml.gz"
            with gzip.open(gz_path, "wt", encoding="utf-8") as f:
                f.write(SAMPLE_CATALOG)
            first = catalog.load_catalog(path=gz_path)
            # Mutate the underlying file; should not be re-read.
            with gzip.open(gz_path, "wt", encoding="utf-8") as f:
                f.write("<components/>")
            second = catalog.load_catalog(path=gz_path)
            self.assertIs(first, second)

    def test_force_bypasses_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            gz_path = Path(tmp) / "appstream.xml.gz"
            with gzip.open(gz_path, "wt", encoding="utf-8") as f:
                f.write(SAMPLE_CATALOG)
            catalog.load_catalog(path=gz_path)
            with gzip.open(gz_path, "wt", encoding="utf-8") as f:
                f.write("<components/>")
            refreshed = catalog.load_catalog(path=gz_path, force=True)
            self.assertEqual(refreshed, {})

    def test_auto_path_falls_back_to_user_install(self):
        # Simulate a machine where Flathub is `--user`-only: system path
        # missing, user path real.
        import unittest.mock as _mock
        with tempfile.TemporaryDirectory() as tmp:
            user_path = Path(tmp) / "user" / "appstream.xml.gz"
            user_path.parent.mkdir(parents=True)
            with gzip.open(user_path, "wt", encoding="utf-8") as f:
                f.write(SAMPLE_CATALOG)

            with _mock.patch.object(
                catalog, "_catalog_candidates",
                return_value=[Path(tmp) / "missing-system.xml.gz", user_path],
            ):
                cat = catalog.load_catalog()
            self.assertIn("com.example.Alpha", cat)

    def test_auto_path_returns_empty_when_no_candidate_exists(self):
        import unittest.mock as _mock
        with _mock.patch.object(
            catalog, "_catalog_candidates",
            return_value=[Path("/nonexistent/a"), Path("/nonexistent/b")],
        ):
            self.assertEqual(catalog.load_catalog(), {})


class TestIconRoots(unittest.TestCase):
    def test_lookup_walks_multiple_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root1 = Path(tmp) / "r1"
            root2 = Path(tmp) / "r2"
            (root2 / "128x128").mkdir(parents=True)
            target = root2 / "128x128" / "org.example.App.png"
            target.write_bytes(b"PNG")
            found = catalog.catalog_icon_path(
                "org.example.App", icon_roots=[root1, root2],
            )
            self.assertEqual(found, target)

    def test_first_root_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root1 = Path(tmp) / "r1"
            root2 = Path(tmp) / "r2"
            (root1 / "128x128").mkdir(parents=True)
            (root2 / "128x128").mkdir(parents=True)
            first = root1 / "128x128" / "org.example.App.png"
            second = root2 / "128x128" / "org.example.App.png"
            first.write_bytes(b"FIRST")
            second.write_bytes(b"SECOND")
            found = catalog.catalog_icon_path(
                "org.example.App", icon_roots=[root1, root2],
            )
            self.assertEqual(found, first)


class RemoteCatalogTests(unittest.TestCase):
    def setUp(self):
        catalog.clear_cache()
        self.addCleanup(catalog.clear_cache)

    def test_candidates_follow_the_remote(self):
        hub = catalog._catalog_candidates("hwnhub")
        self.assertTrue(all("/appstream/hwnhub/" in str(p) for p in hub))
        flathub = catalog._catalog_candidates()
        self.assertTrue(all("/appstream/flathub/" in str(p) for p in flathub))

    def test_remotes_are_memoised_apart(self):
        import unittest.mock as _mock
        with tempfile.TemporaryDirectory() as tmp:
            gz = Path(tmp) / "hub.xml.gz"
            with gzip.open(gz, "wt", encoding="utf-8") as f:
                f.write(SAMPLE_CATALOG)

            def candidates(remote="flathub"):
                return [gz] if remote == "hwnhub" else [Path(tmp) / "none.xml.gz"]

            with _mock.patch.object(catalog, "_catalog_candidates", side_effect=candidates):
                self.assertIsNone(catalog.cached_catalog("hwnhub"))
                self.assertIn("com.example.Alpha", catalog.load_catalog(remote="hwnhub"))
                self.assertEqual(catalog.load_catalog(), {})
            self.assertIn("com.example.Alpha", catalog.cached_catalog("hwnhub"))



class MergeCatalogsTests(unittest.TestCase):
    FLATHUB = {"com.example.Alpha": {"id": "com.example.Alpha", "name": "Alpha"}}
    BETA = {
        "com.example.Alpha": {"id": "com.example.Alpha", "name": "Alpha beta"},
        "com.example.Beta": {"id": "com.example.Beta", "name": "Beta"},
    }

    def _merged(self):
        return catalog.merge_catalogs([
            ("flathub", "Flathub", self.FLATHUB),
            ("flathub-beta", "Flathub beta", self.BETA),
        ])

    def test_every_app_of_every_remote_is_in(self):
        self.assertEqual(set(self._merged()), {"com.example.Alpha", "com.example.Beta"})

    def test_first_remote_supplies_the_entry(self):
        alpha = self._merged()["com.example.Alpha"]
        self.assertEqual(alpha["name"], "Alpha")
        self.assertEqual(alpha["remote"], "flathub")

    def test_titles_of_every_carrying_remote_in_order(self):
        merged = self._merged()
        self.assertEqual(
            merged["com.example.Alpha"]["remote_titles"], ["Flathub", "Flathub beta"],
        )
        self.assertEqual(merged["com.example.Beta"]["remote_titles"], ["Flathub beta"])

    def test_same_title_twice_is_listed_once(self):
        merged = catalog.merge_catalogs([
            ("flathub", "Flathub", self.FLATHUB),
            ("flathub-mirror", "Flathub", self.FLATHUB),
        ])
        self.assertEqual(merged["com.example.Alpha"]["remote_titles"], ["Flathub"])

    def test_source_catalogs_are_left_untouched(self):
        self._merged()
        self.assertNotIn("remote", self.FLATHUB["com.example.Alpha"])
        self.assertNotIn("remote_titles", self.BETA["com.example.Beta"])


if __name__ == "__main__":
    unittest.main()
