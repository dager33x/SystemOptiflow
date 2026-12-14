import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from dashboard.views.main_window import DashboardWindow
from dashboard.views.pages import RecordsPage


class ManualRecordRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_new_notifications_do_not_refresh_the_open_records_page(self):
        page = SimpleNamespace(refresh_local=Mock())
        store = SimpleNamespace(
            drain_notifications=lambda: [object()],
            snapshot=lambda: (),
        )
        window = DashboardWindow.__new__(DashboardWindow)
        window.controller = SimpleNamespace(store=store)
        window.notifications = SimpleNamespace(receive=Mock())
        window.stack = SimpleNamespace(currentWidget=lambda: page)
        window.pages = {'dashboard': object()}
        window.slow_refresh = time.monotonic() + 1

        window.refresh()

        page.refresh_local.assert_not_called()
        window.notifications.receive.assert_called_once()

    def test_explicit_records_reload_loads_new_rows(self):
        rows = [{'accident_id': 'new-event', 'timestamp': '2026-01-01T00:00:00'}]
        loader = Mock(return_value=rows)
        controller = SimpleNamespace(
            accidents=SimpleNamespace(get_incidents=loader),
            violations=SimpleNamespace(get_logs=Mock()),
        )
        runner = SimpleNamespace(submit=lambda function, callback: callback(function(), None))
        page = RecordsPage(
            'incidents',
            db=SimpleNamespace(get_all_reports=Mock(), is_connected=lambda: True),
            controller=controller,
            user={},
            runner=runner,
        )

        page.reload()

        loader.assert_called_once_with()
        self.assertEqual(page.rows, rows)


if __name__ == '__main__':
    unittest.main()
