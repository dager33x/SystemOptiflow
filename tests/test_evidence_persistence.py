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
                    options = {'vehicle_type': 'truck'} if id_key == 'violation_id' else {}
                    local_id = getattr(controller, save)(
                        0,
                        frame=np.zeros((32, 32, 3), dtype=np.uint8),
                        **options,
                    )
                rows = getattr(controller, get)(include_database=False)
                self.assertEqual(rows[0][id_key], local_id)
                self.assertTrue(rows[0]['images'][0]['data'].startswith('data:image/jpeg;base64,'))
                if id_key == 'violation_id':
                    self.assertEqual(rows[0]['vehicle_type'], 'truck')
                controller.local_records.mark_uploaded(local_id, 'remote-id')
                from unittest.mock import Mock
                controller.db = Mock()
                controller.db.get_vehicle_types.return_value = {}
                reader = 'get_recent_accidents' if id_key == 'accident_id' else 'get_recent_violations'
                getattr(controller.db, reader).return_value = [{id_key: 'remote-id', 'timestamp': '2026-01-01'}]
                merged = getattr(controller, get)()
                self.assertEqual(len(merged), 1)
                self.assertEqual(merged[0]['images'], rows[0]['images'])
                if id_key == 'violation_id':
                    self.assertEqual(merged[0]['vehicle_type'], 'truck')

    def test_remote_violation_class_is_loaded_from_vehicle_records(self):
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as folder:
            database = Mock()
            database.get_recent_violations.return_value = [{
                'violation_id': 'violation-1',
                'vehicle_id': 'vehicle-1',
                'violation_type': 'Red Light Violation',
                'timestamp': '2026-01-01',
            }]
            database.get_vehicle_types.return_value = {
                'vehicle-1': 'emergency_vehicle',
            }
            controller = ViolationController(database)
            controller._app_path = lambda *parts: str(Path(folder).joinpath(*parts))

            logs = controller.get_logs()

        self.assertEqual(logs[0]['vehicle_type'], 'emergency_vehicle')
        database.get_vehicle_types.assert_called_once_with(['vehicle-1'])

    def test_red_light_event_records_detected_vehicle_class(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import numpy as np
        from dashboard.services.events import EventRecorder

        violations = Mock()
        recorder = EventRecorder(violations, Mock())
        recorder.crossings[0].observe = Mock(return_value=[{
            'bbox': (2, 2, 20, 20),
            'class_name': 'truck',
        }])
        frame = np.zeros((32, 32, 3), dtype=np.uint8)
        lane = SimpleNamespace(
            source='video',
            generation=1,
            stop_line=SimpleNamespace(endpoints=lambda shape: ((0, 16), (32, 16))),
            result=SimpleNamespace(
                generation=1,
                sequence=1,
                frame=frame,
                captured_at=1.,
                signal='RED',
                signal_epoch=1,
            ),
        )

        recorder.observe(0, lane, [])

        args, kwargs = violations.save_violation.call_args
        self.assertEqual(args[:2], (0, 'Red Light Violation'))
        self.assertEqual(kwargs['vehicle_type'], 'truck')


if __name__ == '__main__':
    unittest.main()
