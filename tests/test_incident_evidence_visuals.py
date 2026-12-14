import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import cv2
import numpy as np
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QPixmap

from dashboard.services.events import EventRecorder
from dashboard.utils.app_config import SETTINGS
from dashboard.views.pages import EvidenceImage


class IncidentEvidenceVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_accident_snapshot_includes_visible_confidence_label(self):
        recorder = EventRecorder(Mock(), Mock())
        lane = SimpleNamespace(
            source='video',
            generation=1,
            result=SimpleNamespace(captured_at=1.0),
        )
        detection = {
            'class_name': 'possible_accident',
            'source': 'accident',
            'specialist_confirmed': True,
            'confidence': .56,
            'bbox': (30, 40, 120, 150),
        }
        frame = np.zeros((200, 300, 3), dtype=np.uint8)

        with patch.dict(SETTINGS, {'enable_automatic_incident_logging': True}), \
                patch('cv2.putText', wraps=cv2.putText) as put_text:
            recorder._record_incidents(0, lane, frame, [detection], [])

        labels = [call.args[1] for call in put_text.call_args_list]
        self.assertIn('Accident 56%', labels)
        saved_frame = recorder.accidents.report_accident.call_args.args[3]
        self.assertIsNot(saved_frame, frame)

    def test_evidence_preview_fits_the_full_image_to_a_wide_area(self):
        preview = EvidenceImage(QPixmap(1600, 900))
        preview.resize(1400, 410)

        rect = preview.image_rect()

        self.assertEqual(rect.height(), 410)
        self.assertGreater(rect.width(), 700)
        self.assertAlmostEqual(rect.width() / rect.height(), 16 / 9, places=2)
        self.assertGreaterEqual(rect.left(), 0)
        self.assertLessEqual(rect.right(), preview.width())


if __name__ == '__main__':
    unittest.main()
