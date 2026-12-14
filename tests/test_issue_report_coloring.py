import os
import unittest
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from dashboard.views.pages import RecordsPage


class IssueReportColoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_issue_rows_are_colored_by_priority_after_filtering(self):
        page = RecordsPage(
            'issues',
            db=SimpleNamespace(),
            controller=SimpleNamespace(),
            user={},
            runner=SimpleNamespace(submit=lambda *args: None),
        )
        page.display([
            {'title': 'Urgent', 'priority': 'High', 'status': 'Open'},
            {'title': 'Routine', 'priority': 'Low', 'status': 'Open'},
            {'title': 'Normal', 'priority': 'Medium', 'status': 'Open'},
        ])

        expected = (
            ('#351414', '#ff4d57'),
            ('#0b2f24', '#14c997'),
            ('#33290f', '#ffbf00'),
        )
        for row_index, (background, foreground) in enumerate(expected):
            item = page.table.item(row_index, 0)
            self.assertEqual(item.background().color(), QColor(background))
            self.assertEqual(item.foreground().color(), QColor(foreground))


if __name__ == '__main__':
    unittest.main()
