import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from dashboard.views.widgets import VideoCanvas


class VideoCanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_video_stretches_edge_to_edge_without_black_bars(self):
        canvas = VideoCanvas()
        canvas.resize(200, 200)
        canvas.image = QImage(100, 50, QImage.Format.Format_RGB32)
        canvas.image.fill(QColor('#ff0000'))
        source_painter = QPainter(canvas.image)
        source_painter.fillRect(0, 25, 100, 25, QColor('#0000ff'))
        source_painter.end()

        rendered = QImage(200, 200, QImage.Format.Format_RGB32)
        rendered.fill(QColor('#000000'))
        canvas.render(rendered)

        self.assertEqual(QColor(rendered.pixel(0, 0)), QColor('#ff0000'))
        self.assertEqual(QColor(rendered.pixel(199, 0)), QColor('#ff0000'))
        self.assertEqual(QColor(rendered.pixel(0, 199)), QColor('#0000ff'))
        self.assertEqual(QColor(rendered.pixel(199, 199)), QColor('#0000ff'))

    def test_present_skips_repaint_when_frame_and_signal_are_unchanged(self):
        canvas = VideoCanvas()
        lane = SimpleNamespace(
            source='simulation',
            stop_line=None,
            signal='RED',
            status='Live',
            frame=SimpleNamespace(
                generation=1,
                sequence=1,
                captured_at=10.0,
                frame=np.zeros((4, 4, 3), dtype=np.uint8),
            ),
        )

        with patch.object(canvas, 'update') as repaint:
            canvas.present(lane, 10.0, show_boxes=False)
            self.assertEqual(repaint.call_count, 1)

            repaint.reset_mock()
            canvas.present(lane, 10.1, show_boxes=False)
            repaint.assert_not_called()

            lane.signal = 'GREEN'
            canvas.present(lane, 10.2, show_boxes=False)
            repaint.assert_called_once()


if __name__ == '__main__':
    unittest.main()
