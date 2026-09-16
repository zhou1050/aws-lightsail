"""SNI 列表的关键词筛选必须同时匹配域名和备注。

备注里记的是地区一类的信息（台湾 / 国内 / 美国），列表就显示在域名下方，
用户按它查找和按域名查找是同一件事。
"""

import unittest

from sqlalchemy import create_engine, or_
from sqlalchemy.orm import sessionmaker

from app.models import Base, SniEntry


class SniKeywordFilterTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.db.add_all([
            SniEntry(user_id=1, domain="www.cool3c.com", note="台湾"),
            SniEntry(user_id=1, domain="www.donews.com", note="国内"),
            SniEntry(user_id=1, domain="www.debian.org", note=None),
        ])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def _search(self, keyword: str) -> list[str]:
        pattern = f"%{keyword.strip()}%"
        rows = (
            self.db.query(SniEntry)
            .filter(SniEntry.user_id == 1)
            .filter(or_(SniEntry.domain.ilike(pattern), SniEntry.note.ilike(pattern)))
            .order_by(SniEntry.domain.asc())
            .all()
        )
        return [row.domain for row in rows]

    def test_note_is_searchable(self):
        self.assertEqual(self._search("台湾"), ["www.cool3c.com"])
        self.assertEqual(self._search("国内"), ["www.donews.com"])

    def test_domain_search_still_works(self):
        self.assertEqual(self._search("debian"), ["www.debian.org"])
        self.assertEqual(self._search("DEBIAN"), ["www.debian.org"])

    def test_entries_without_a_note_are_not_dropped_by_the_or_clause(self):
        # note IS NULL must not remove the row when the domain itself matches.
        self.assertIn("www.debian.org", self._search("www."))

    def test_unmatched_keyword_returns_nothing(self):
        self.assertEqual(self._search("香港"), [])
