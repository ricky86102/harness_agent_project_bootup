"""The shipped template leaves room in the always-read documents for the generated project's own rules."""
from pathlib import Path
import sys
import unittest

TEMPLATE = Path(__file__).resolve().parents[1] / 'template'
sys.path.insert(0, str(TEMPLATE / 'tools'))
import check_docs as docs  # noqa: E402

PROJECT_SHARE = 0.70  # AGENTS, ARCHITECTURE and required reading: projects add their own rules here
SOURCES = {'AGENTS.md': 'AGENTS.md.tmpl', 'ARCHITECTURE.md': 'ARCHITECTURE.md'}


class TemplateHeadroomTest(unittest.TestCase):
    def text(self, name):
        return (TEMPLATE / name).read_text(encoding='utf-8')

    def test_entry_documents_and_required_reading_leave_room(self):
        texts = {name: self.text(source) for name, source in SOURCES.items()}
        for name, text in texts.items():
            with self.subTest(document=name):
                self.assertLessEqual(len(text), docs.LIMITS[name] * PROJECT_SHARE)
        neutral = (TEMPLATE.parent / 'profiles/neutral/ARCHITECTURE.md').read_text(encoding='utf-8')
        self.assertLessEqual(len(neutral), docs.LIMITS['ARCHITECTURE.md'] * PROJECT_SHARE)
        self.assertLessEqual(docs.required_reading(texts), docs.REQUIRED_LIMIT * PROJECT_SHARE)

    def test_shipped_documents_follow_the_writing_rules(self):
        texts = {path.relative_to(TEMPLATE).as_posix().removesuffix('.tmpl'): path.read_text(encoding='utf-8')
                 for path in (*TEMPLATE.glob('*.md*'), *(TEMPLATE / 'docs').rglob('*.md'))}
        self.assertIn('AGENTS.md', texts)
        self.assertEqual(docs.check_writing(texts), [])


if __name__ == '__main__':
    unittest.main()
