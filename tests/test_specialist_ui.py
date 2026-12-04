"""Specialist confirmation before reporting, rendering and lane priority."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import Mock, patch
import numpy as np
from PySide6.QtWidgets import QApplication
from dashboard.models.dashboard import DashboardStore, FramePacket, DetectionPacket, active_detections
from dashboard.services.events import EventRecorder
from dashboard.views.widgets import VideoCanvas
from dashboard.utils.app_config import SETTINGS


class DirectDetectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        policy = patch.dict(SETTINGS, accident_model_confidence=.45,
                            accident_confirmation_confidence=.65,
                            accident_model_min_frames=3, accident_model_hold_seconds=1.5,
                            accident_stationary_fraction=.25)
        policy.start()
        self.addCleanup(policy.stop)
        self.store = DashboardStore()
        self.store.set_source(0, 'test.mp4')
        self.generation = self.store.snapshot()[0].generation
        self.frame = np.zeros((200, 320, 3), np.uint8)
        self.accident = dict(class_name='possible_accident', source='accident', confidence=.85, bbox=(20, 50, 130, 150))
        self.ambulance = dict(class_name='emergency_vehicle', source='custom', confidence=.80, bbox=(180, 50, 280, 150))

    def publish(self, seq=1, at=100, detections=None):
        self.store.publish_frame(0, FramePacket(self.generation, seq, at, self.frame))
        packet = DetectionPacket(self.generation, seq, at, at+.1,
                                 tuple(detections if detections is not None else [self.accident, self.ambulance]), .1, self.frame)
        self.store.publish_detection(0, packet, accident=True)
        return self.store.snapshot()[0]

    def test_only_repeated_ambulance_reaches_signal_control(self):
        lane = self.publish()
        self.assertFalse(active_detections(lane, 100.2))
        lane = self.publish(2, 101)
        self.assertEqual([d['class_name'] for d in active_detections(lane, 101.2)], ['emergency_vehicle'])
        from dashboard.models.detection.traffic_controller import TrafficLightController
        controller = TrafficLightController(use_pretrained=False, detector=object())
        controller.update_lane_detections(0, list(active_detections(lane, 101.2)), observed_at=101, observation_id=2)
        self.assertEqual(controller._detected_emergency_lane(101.2), 0)
        self.assertIsNone(controller._detected_emergency_lane(104))

    def test_accident_requires_fresh_repeated_evidence_and_deduplicates(self):
        accidents = Mock()
        recorder = EventRecorder(Mock(), accidents)
        lane = self.publish()
        recorder.observe_accident(0, lane, 100.2)
        accidents.report_accident.assert_not_called()
        recorder.observe_accident(0, lane, 100.3)
        recorder.observe_accident(0, self.publish(2, 101), 101.2)
        accidents.report_accident.assert_not_called()
        recorder.observe_accident(0, self.publish(3, 102), 102.2)
        accidents.report_accident.assert_called_once()
        self.assertIn('repeated detections', accidents.report_accident.call_args.args[2])
        recorder.observe_accident(0, self.publish(4, 103), 103.2)
        accidents.report_accident.assert_called_once()

    def test_no_detection_does_not_log(self):
        accidents = Mock()
        recorder = EventRecorder(Mock(), accidents)
        recorder.observe_accident(0, self.publish(detections=[]), 100.2)
        accidents.report_accident.assert_not_called()

    def test_canvas_draws_direct_boxes_without_inset(self):
        canvas = VideoCanvas()
        canvas.present(self.publish(), 100.2, True)
        self.assertFalse(canvas.live_detections)
        self.publish(2, 101)
        canvas.present(self.publish(3, 102), 102.2, True)
        self.assertEqual(len(canvas.live_detections), 2)
        self.assertTrue(canvas.evidence_image.isNull())
        self.assertFalse(canvas.evidence_detections)
        canvas.resize(640, 360)
        self.assertFalse(canvas.grab().isNull())
        canvas.present(self.store.snapshot()[0], 102.3, False)
        self.assertFalse(canvas.live_detections)
        canvas.close()

    def test_logging_can_still_be_disabled_explicitly(self):
        accidents = Mock()
        with patch.dict(SETTINGS, enable_automatic_incident_logging=False):
            self.publish()
            self.publish(2, 101)
            EventRecorder(Mock(), accidents).observe_accident(0, self.publish(3, 102), 102.2)
        accidents.report_accident.assert_not_called()

    def test_low_confidence_false_labels_never_activate(self):
        weak = [dict(self.accident, confidence=.35), dict(self.ambulance, confidence=.35)]
        recorder = EventRecorder(Mock(), Mock())
        for seq in range(1, 6):
            lane = self.publish(seq, 100+seq, weak)
            self.assertFalse(lane.accident_result.detections)
            recorder.observe_accident(0, lane, 100+seq+.2)
        recorder.accidents.report_accident.assert_not_called()

    def test_missing_observation_breaks_accident_confirmation(self):
        self.publish()
        self.publish(2, 101, [])
        self.publish(3, 102)
        lane = self.publish(4, 103)
        self.assertFalse(any(d['class_name'] == 'possible_accident' for d in lane.accident_result.detections))
        lane = self.publish(5, 104)
        self.assertTrue(any(d['class_name'] == 'possible_accident' for d in lane.accident_result.detections))

    def test_moderate_accident_support_can_confirm_after_strong_observation(self):
        self.publish()
        support = [dict(self.accident, confidence=.55)]
        self.publish(2, 101, support)
        lane = self.publish(3, 102, support)
        self.assertEqual(len(lane.accident_result.detections), 1)

    def test_source_change_does_not_reuse_confirmation(self):
        self.publish()
        self.publish(2, 101)
        self.store.set_source(0, 'other.mp4')
        self.generation = self.store.snapshot()[0].generation
        self.assertFalse(self.publish(3, 102).accident_result.detections)

    def test_replaying_one_packet_cannot_confirm(self):
        self.publish()
        self.publish()
        self.assertFalse(self.publish().accident_result.detections)

    def test_camera_outage_resets_confirmation(self):
        self.publish()
        self.publish(2, 101)
        self.store.unavailable(0, self.generation, 'No signal')
        self.assertFalse(self.publish(3, 102).accident_result.detections)

    def test_confirmed_accident_must_reconfirm_after_disappearing(self):
        self.publish()
        self.publish(2, 101)
        self.publish(3, 102)
        self.publish(4, 103, [])
        lane = self.publish(5, 104)
        self.assertFalse(any(d['class_name'] == 'possible_accident' for d in lane.accident_result.detections))


class SensitiveAccidentTests(unittest.TestCase):
    def test_default_policy_accepts_single_accident_and_weak_moving_followup(self):
        store = DashboardStore()
        store.set_source(0, 'test.mp4')
        generation = store.snapshot()[0].generation
        frame = np.zeros((200, 320, 3), np.uint8)
        for seq, confidence, box in ((1, .30, (20, 50, 130, 150)),
                                     (2, .22, (65, 50, 175, 150))):
            at = 100 + seq * .1
            store.publish_frame(0, FramePacket(generation, seq, at, frame))
            store.publish_detection(0, DetectionPacket(generation, seq, at, at+.05,
                (dict(class_name='possible_accident', source='accident',
                      confidence=confidence, bbox=box),), .05, frame), accident=True)
            detections = store.snapshot()[0].accident_result.detections
            self.assertEqual(len(detections), 1)

    def test_default_policy_does_not_confirm_only_weak_predictions(self):
        from dashboard.models.accident_confirmation import configured_accident_confirmation
        gate = configured_accident_confirmation()
        evidence = [dict(class_name='possible_accident', source='accident',
                         confidence=.25, bbox=(20, 50, 130, 150))]
        for at in range(5):
            self.assertFalse(gate.observe(evidence, (200, 320, 3), at, 0))


if __name__ == '__main__':
    unittest.main()
