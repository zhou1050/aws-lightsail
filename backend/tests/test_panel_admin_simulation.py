import sqlite3
import unittest


class PanelAdminSimulation(unittest.TestCase):
    # Offline model of identities, visibility and dependencies, without panel credentials.
    def test_batch_lifecycle_and_dependencies(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript('''
                CREATE TABLE v2node(id INTEGER PRIMARY KEY AUTOINCREMENT, visible INTEGER,
                                    parent INTEGER, groups TEXT, tags TEXT);
                CREATE TABLE trojan(id INTEGER PRIMARY KEY AUTOINCREMENT);
                INSERT INTO v2node VALUES (1,0,NULL,'5','old'), (2,0,1,'5','child'),
                                          (3,0,NULL,'5','retired'), (4,1,NULL,'5','live');
                INSERT INTO trojan VALUES (3);
            ''')
            candidates = [1, 3, 4]
            removable = [row[0] for row in db.execute(
                "SELECT id FROM v2node AS n WHERE id IN (?,?,?) AND visible=0 "
                "AND NOT EXISTS(SELECT 1 FROM v2node WHERE parent=n.id)", candidates)]
            self.assertEqual(removable, [3])
            db.executemany("DELETE FROM v2node WHERE id=?", [(i,) for i in removable])
            self.assertEqual(db.execute("SELECT id FROM trojan").fetchone(), (3,))
            db.executemany("INSERT INTO v2node(visible,groups,tags) VALUES (0,?,?)",
                           [("5", "draft"), ("6", "draft")])
            self.assertEqual(db.execute("SELECT id FROM v2node WHERE tags='draft' ORDER BY id").fetchall(),
                             [(5,), (6,)])
            db.execute("UPDATE v2node SET groups=?, tags=? WHERE id=?", ("5,8", "draft,reviewed", 5))
            self.assertEqual(db.execute("SELECT groups,tags,visible FROM v2node WHERE id=5").fetchone(),
                             ("5,8", "draft,reviewed", 0))
