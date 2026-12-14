import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from dashboard.models.local_violations import LocalViolations
from dashboard.views.pages import TrafficPage


class TrafficReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_metrics_and_24_hour_history_use_live_and_saved_data(self):
        with tempfile.TemporaryDirectory() as directory:
            history_path = Path(directory) / 'traffic_history.json'
            violations = LocalViolations(Path(directory) / 'violations.json')
            violations.append({'timestamp': datetime.now().astimezone().isoformat()})
            controller = SimpleNamespace(
                store=SimpleNamespace(summary=lambda: (True, 'AI ready', 'Running', 'ACTIVE')),
                workers=SimpleNamespace(recorder=None),
                violations=SimpleNamespace(local_records=violations),
            )
            now = time.monotonic()
            lanes = [
                SimpleNamespace(source='north.mp4', frame=SimpleNamespace(captured_at=now), vehicles=2),
                SimpleNamespace(source=1, frame=SimpleNamespace(captured_at=now), vehicles=8),
                SimpleNamespace(source='simulation', frame=SimpleNamespace(captured_at=now), vehicles=1),
                SimpleNamespace(source='off', frame=None, vehicles=99),
            ]

            page = TrafficPage(controller, history_path)
            page.update_live(lanes)

            self.assertEqual(page.metrics['active'].text(), '2/4')
            self.assertEqual(page.metrics['load'].text(), '11')
            self.assertEqual(page.metrics['busiest'].text(), 'South')
            self.assertEqual(page.metrics['violations'].text(), '1')
            self.assertEqual(page.history[-1]['load'], 11)
            self.assertTrue(history_path.is_file())

            reopened = TrafficPage(controller, history_path)
            self.assertEqual(reopened.history, page.history)
            reopened.lane_chart.resize(420, 260)
            reopened.history_chart.resize(680, 260)
            reopened.lane_chart.render(QImage(420, 260, QImage.Format.Format_ARGB32))
            reopened.history_chart.render(QImage(680, 260, QImage.Format.Format_ARGB32))


if __name__ == '__main__':
    unittest.main()
