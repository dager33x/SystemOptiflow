"""Evidence survival regressions; no camera or database required."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from dashboard.controllers.accident_controller import AccidentController
from dashboard.controllers.violation_controller import ViolationController


class EvidencePersistenceTests(unittest.TestCase):
    def test_screenshot_write_failure_and_upload_merge(self):
        for controller_type, save, get, id_key in (
            (AccidentController, 'report_accident', 'get_incidents', 'accident_id'),
            (ViolationController, 'save_violation', 'get_logs', 'violation_id'),
        ):
            with self.subTest(controller=controller_type.__name__), tempfile.TemporaryDirectory() as folder:
                controller = controller_type(None)
                controller._app_path = lambda *parts: str(Path(folder).joinpath(*parts))
                upload = '_upload_accident' if id_key == 'accident_id' else '_upload_violation'
                with patch.object(controller, upload), patch('cv2.imwrite', return_value=False):
                    local_id = getattr(controller, save)(0, frame=np.zeros((32, 32, 3), dtype=np.uint8))
                rows = getattr(controller, get)(include_database=False)
                self.assertEqual(rows[0][id_key], local_id)
                self.assertTrue(rows[0]['images'][0]['data'].startswith('data:image/jpeg;base64,'))
                controller.local_records.mark_uploaded(local_id, 'remote-id')
                from unittest.mock import Mock
                controller.db = Mock()
                reader = 'get_recent_accidents' if id_key == 'accident_id' else 'get_recent_violations'
                getattr(controller.db, reader).return_value = [{id_key: 'remote-id', 'timestamp': '2026-01-01'}]
                merged = getattr(controller, get)()
                self.assertEqual(len(merged), 1)
                self.assertEqual(merged[0]['images'], rows[0]['images'])


if __name__ == '__main__':
    unittest.main()
