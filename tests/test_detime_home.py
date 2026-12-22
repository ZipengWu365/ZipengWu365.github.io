"""The only cross-site move is the DeTime documentation home."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from test_publication import publication as pub


class DocsHome(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.enterContext(patch.object(pub, "ROOT", self.root))
        self.docs = self.root / "detime/docs"
        self.home = self.docs / "index.html"
        self.map = self.docs / "sitemap.xml"
        self.api = self.docs / "api/index.html"
        self.api.parent.mkdir(parents=True)
        (self.root / "articles").mkdir()
        self.home.write_text(f'<link rel="canonical" href="{pub.OLD_HOME}">')
        self.api.write_text('<a href="..">Home</a><a href="./">API</a>')
        self.map.write_text(f'<urlset xmlns="{pub.NS}"><url><loc>{pub.OLD_HOME}</loc></url>'
                            f'<url><loc>{pub.OLD_HOME}api/</loc></url></urlset>')
        for name in ("software.html", "detime/index.html", "articles/index.html"):
            (self.root / name).write_text('<a href="/detime/docs/">Docs</a>')

    def test_moved_once_and_only_once(self):
        pub.move_detime_home()
        first = (self.home.read_bytes(), self.api.read_bytes(), self.map.read_bytes())
        pub.move_detime_home()
        self.assertEqual(first, (self.home.read_bytes(), self.api.read_bytes(), self.map.read_bytes()))
        self.assertEqual(pub.page(self.home).canonical, "https://timeinfra.tech/detime/")
        self.assertIn('content="0; url=https://timeinfra.tech/detime/"', self.home.read_text())
        self.assertFalse(pub.page(self.home).noindex)
        self.assertEqual([n.text for n in ET.parse(self.map).findall(".//{*}loc")], [pub.OLD_HOME + "api/"])
        self.assertEqual(pub.page(self.api).links, [pub.NEW_HOME, "./"])
        for name in ("software.html", "detime/index.html", "articles/index.html"):
            self.assertEqual(pub.page(self.root / name).links, [pub.NEW_HOME])

    def test_only_verified_alias_satisfies_preservation(self):
        with self.assertRaisesRegex(ValueError, "would disappear"):
            pub.preserve_urls([pub.OLD_HOME], set(), {})
        pub.move_detime_home()
        pub.preserve_urls([pub.OLD_HOME], set(), {})
        self.home.write_text(pub.HOME_ALIAS.replace(pub.NEW_HOME, pub.BASE + "/"))
        with self.assertRaisesRegex(ValueError, "would disappear"):
            pub.preserve_urls([pub.OLD_HOME], set(), {})
        with self.assertRaisesRegex(ValueError, "Redirect target"):
            pub.preserve_urls([], set(), {"/foo/": pub.NEW_HOME})

    def test_ambiguous_input_stops_before_replacement(self):
        original = self.home.read_bytes()
        self.map.write_text(self.map.read_text().replace("docs/api/", "docs/"))
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            pub.move_detime_home()
        self.assertEqual(self.home.read_bytes(), original)

    def test_deep_fragments_queries_and_samples(self):
        source = """<script>let a='<a href="../..">';</script>
<a href="../../api/">API</a><a href="#top">Top</a><a
 href='../..?q=1&amp;x=2#quick'>Home</a><a href="/detime/">Project</a>"""
        result = pub.HomeLinks().rewrite(source, pub.OLD_HOME + "gallery/stl/")
        self.assertEqual(result, source.replace("../..?", pub.NEW_HOME + "?"))
