"""New «Пульс 2.0» frontend (web/pulse): static files that must run under the product's strict CSP."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PULSE = ROOT/'web/pulse'


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocked, self.refs, self.ids = [], [], set()
        self._script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if 'id' in a:
            self.ids.add(a['id'])
        if tag == 'style':
            self.blocked.append('<style>')
        if 'style' in a:
            self.blocked.append(f'style attribute on <{tag}>')
        if any(k.startswith('on') for k in a):
            self.blocked.append(f'inline handler on <{tag}>')
        if tag == 'script':
            if 'src' in a:
                self.refs.append(a['src'])
            else:
                self._script = True
        if tag == 'link' and a.get('rel') == 'stylesheet':
            self.refs.append(a.get('href', ''))

    def handle_endtag(self, tag):
        if tag == 'script':
            self._script = False

    def handle_data(self, data):
        if self._script and data.strip():
            self.blocked.append('inline <script>')


class PulseFrontendTest(unittest.TestCase):
    def setUp(self):
        self.page = _Page()
        self.page.feed((PULSE/'index.html').read_text(encoding='utf-8'))

    def test_nothing_inline_that_csp_blocks(self):
        self.assertEqual(self.page.blocked, [])

    def test_assets_are_local_and_exist(self):
        self.assertTrue(self.page.refs)
        for ref in self.page.refs:
            self.assertNotRegex(ref, r'^(https?:)?//')
            self.assertTrue((PULSE/ref).is_file(), ref)
        css = (PULSE/'pulse.css').read_text(encoding='utf-8')
        for font in re.findall(r'url\(([^)]+)\)', css):
            self.assertTrue((PULSE/font).is_file(), font)

    def test_script_uses_only_existing_ids_and_no_innerhtml(self):
        js = (PULSE/'today.js').read_text(encoding='utf-8')
        self.assertNotIn('innerHTML', js)
        self.assertNotIn('.style', js)
        for ident in re.findall(r"\$\('([\w-]+)'\)", js):
            self.assertIn(ident, self.page.ids, ident)


if __name__ == '__main__':
    unittest.main()
