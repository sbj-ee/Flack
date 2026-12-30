import re
from pathlib import Path

from django.conf import settings
from django.test import Client, TestCase
from .middleware import AGE_GATE_COOKIE
from django.urls import reverse

TEMPLATE_DIR = Path(settings.BASE_DIR) / 'chat' / 'templates'
STATIC_DIR = Path(settings.BASE_DIR) / 'chat' / 'static' / 'chat'
INLINE_HANDLER = re.compile(r'(?<![\w.-])on(?:click|submit|change|load|input|error)\s*=\s*["\']', re.I)
INLINE_SCRIPT = re.compile(r'<script(?![^>]*\bsrc=)(?![^>]*type=["\']application/json["\'])', re.I)


class ContentSecurityPolicyTests(TestCase):
    def test_script_src_has_no_unsafe_inline(self):
        client = Client()
        client.cookies[AGE_GATE_COOKIE] = '1'
        csp = client.get(reverse('login'))['Content-Security-Policy']
        script = [part.strip() for part in csp.split(';') if part.strip().startswith('script-src')]
        self.assertEqual(len(script), 1)
        self.assertNotIn('unsafe-inline', script[0])
        self.assertIn("'self'", script[0])

    def test_templates_have_no_inline_scripts_or_handlers(self):
        problems = []
        for path in sorted(TEMPLATE_DIR.rglob('*.html')):
            text = path.read_text()
            if INLINE_SCRIPT.search(text):
                problems.append(f'{path.name}: inline script')
            if INLINE_HANDLER.search(text):
                problems.append(f'{path.name}: inline handler')
        self.assertEqual(problems, [])

    def test_app_scripts_have_no_inline_handlers(self):
        problems = []
        for path in sorted(STATIC_DIR.glob('*.js')):
            if INLINE_HANDLER.search(path.read_text()):
                problems.append(path.name)
        self.assertEqual(problems, [])
