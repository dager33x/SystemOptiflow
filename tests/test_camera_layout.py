"""Camera/video changes must preserve the monitoring grid and full frame."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import time
import unittest
from unittest.mock import Mock

import numpy as np
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from dashboard.models.dashboard import DashboardStore, FramePacket
from dashboard.views.main_window import DashboardWindow
from dashboard.views.widgets import VideoCanvas


class CameraLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def settle(self):
        for _ in range(4):
            self.app.processEvents()

    def test_switching_sources_preserves_grid_and_upload_controls(self):
        controller = Mock()
        controller.store = DashboardStore()
        window = DashboardWindow(controller, autostart=False)
        window.timer.stop()
        self.addCleanup(window.close)
        window.show()
        window.refresh()
        self.settle()
        geometry = [card.geometry() for card in window.cards]
        scroll = window.pages['dashboard']
        for source, shape in ((0, (480, 640, 3)), ('road.mp4', (720, 1280, 3)),
                              ('portrait.mp4', (640, 360, 3)), ('off', None)):
            controller.store.set_source(0, source)
            window.cards[0].select_source(source)
            if shape:
                lane = controller.store.snapshot()[0]
                controller.store.publish_frame(0, FramePacket(
                    lane.generation, 1, time.monotonic(), np.zeros(shape, np.uint8)))
            window.refresh()
            window.cards[0].specialist_status.setText(
                'Emergency vehicle detected - lane priority requested ' * 8)
            self.settle()
            self.assertEqual([card.geometry() for card in window.cards], geometry)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
            self.assertTrue(scroll.viewport().rect().contains(
                window.upload_videos_button.mapTo(scroll.viewport(),
                                                  window.upload_videos_button.rect().center())))

    def test_full_frame_is_visible_for_camera_and_video_aspect_ratios(self):
        canvas = VideoCanvas()
        canvas.resize(680, 304)
        self.addCleanup(canvas.close)
        for width, height in ((640, 480), (1280, 720), (360, 640)):
            canvas.image = QImage(width, height, QImage.Format.Format_RGB32)
            canvas.image.fill(QColor('red'))
            # Mark both image edges: neither may disappear through cropping.
            painter = QPainter(canvas.image)
            painter.fillRect(0, 0, width, height // 10, QColor('lime'))
            painter.fillRect(0, height - height // 10, width, height // 10, QColor('blue'))
            painter.end()
            rendered = canvas.grab().toImage()
            center = rendered.width() // 2
            self.assertGreater(rendered.pixelColor(center, 0).green(), 100)
            self.assertGreater(rendered.pixelColor(center, rendered.height()-1).blue(), 100)


if __name__ == '__main__':
    unittest.main()
