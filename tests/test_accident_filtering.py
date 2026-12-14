"""Regression checks for ordinary-traffic accident false positives."""
import unittest

from dashboard.models.accident_confirmation import configured_accident_confirmation
from dashboard.models.dashboard import (
    DashboardStore,
    DetectionPacket,
    FramePacket,
    filter_motorcycle_only_accidents,
)
from dashboard.models.detection.yolo_detector import filter_accident_conflicts
from dashboard.utils.app_config import SETTINGS


def prediction(score=.9, label='possible_accident', box=(100, 100, 220, 200)):
    return dict(class_name=label, confidence=score, bbox=box, source='accident')


class AccidentFilteringTests(unittest.TestCase):
    def observe(self, gate, at, score=.9, label='possible_accident', generation=1):
        return gate.observe([prediction(score, label)], (360, 640, 3), at, generation)

    def test_single_moderate_frame_is_insufficient(self):
        self.assertEqual(self.observe(configured_accident_confirmation(), 0., .79), [])

    def test_strong_brief_model_prediction_confirms_immediately(self):
        self.assertEqual(len(self.observe(configured_accident_confirmation(), 0., .885)), 1)

    def test_repeated_weak_normal_vehicle_misclassification_is_rejected(self):
        gate = configured_accident_confirmation()
        for at in range(10):
            self.assertEqual(self.observe(gate, float(at), .45), [])

    def test_one_strong_frame_cannot_confirm_weak_followups(self):
        gate = configured_accident_confirmation()
        self.observe(gate, 0., .8)
        for at in range(1, 10):
            self.assertEqual(self.observe(gate, float(at), .45), [])

    def test_repeated_strong_accident_evidence_confirms_once(self):
        gate = configured_accident_confirmation()
        self.assertEqual(self.observe(gate, 0., .75), [])
        self.assertEqual(len(self.observe(gate, 1., .75)), 1)
        self.assertEqual(self.observe(gate, 2., .75), [])
        self.assertEqual(self.observe(gate, 3., .75), [])

    def test_cached_frame_and_source_change_cannot_accumulate_evidence(self):
        gate = configured_accident_confirmation()
        for _ in range(5):
            self.assertEqual(self.observe(gate, 0., .75), [])
        self.assertEqual(self.observe(gate, 2., .75, generation=2), [])

    def test_ordinary_vehicle_labels_never_confirm(self):
        gate = configured_accident_confirmation()
        for at in range(5):
            self.assertEqual(self.observe(gate, float(at), .99, 'car'), [])

    def test_stronger_normal_prediction_vetoes_same_region_only(self):
        crash = prediction()
        same_normal = prediction(.95, 'non_accident')
        self.assertEqual(filter_accident_conflicts([crash, same_normal]), [])
        distant_normal = prediction(.95, 'non_accident', (400, 100, 500, 200))
        self.assertEqual(filter_accident_conflicts([crash, distant_normal]), [crash])
        weak_normal = prediction(.8, 'non_accident')
        self.assertEqual(filter_accident_conflicts([crash, weak_normal]), [crash])

    def test_motion_only_reports_are_disabled(self):
        self.assertFalse(SETTINGS['enable_motion_incident_alerts'])
        self.assertFalse(SETTINGS['enable_collision_motion_detection'])

    def test_brief_accident_with_lower_confidence_followup_confirms(self):
        gate = configured_accident_confirmation()
        self.assertEqual(self.observe(gate, 0., .72), [])
        self.assertEqual(len(self.observe(gate, .35, .56)), 1)

    def test_moderate_evidence_alone_needs_stronger_observation(self):
        gate = configured_accident_confirmation()
        for at in range(5):
            self.assertEqual(self.observe(gate, float(at), .55), [])
        self.assertEqual(len(self.observe(gate, 5., .7)), 1)

    def test_partial_normal_vehicle_overlap_does_not_veto_accident(self):
        crash = prediction(.7)
        normal = prediction(.95, 'non_accident', (100, 100, 180, 200))
        self.assertEqual(filter_accident_conflicts([crash, normal]), [crash])

    def test_motorcycle_alone_cannot_be_the_only_accident_evidence(self):
        crash = prediction(.99, box=(100, 100, 220, 200))
        motorcycle = {
            'class_name': 'motorcycle',
            'confidence': .95,
            'bbox': (100, 100, 220, 200),
        }
        self.assertEqual(
            filter_motorcycle_only_accidents([crash], [motorcycle]),
            [],
        )
        wider_scene = prediction(.99, box=(50, 50, 270, 250))
        self.assertEqual(
            filter_motorcycle_only_accidents([wider_scene], [motorcycle]),
            [],
        )

        nearby_car = {'class_name': 'car', 'confidence': .9, 'bbox': (225, 100, 345, 200)}
        self.assertEqual(
            filter_motorcycle_only_accidents([crash], [motorcycle, nearby_car]),
            [],
        )

        car = {'class_name': 'car', 'confidence': .9, 'bbox': (170, 100, 290, 200)}
        self.assertEqual(
            filter_motorcycle_only_accidents([crash], [motorcycle, car]),
            [crash],
        )

    def test_store_rejects_high_confidence_accident_matching_ordinary_motorcycle(self):
        import numpy as np

        store = DashboardStore()
        store.set_source(0, 'motorcycle-video.mp4')
        generation = store.snapshot()[0].generation
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        store.publish_frame(0, FramePacket(generation, 1, 100., frame))
        motorcycle = {
            'class_name': 'motorcycle',
            'confidence': .95,
            'bbox': (100, 100, 180, 200),
            'source': 'pretrained',
        }
        car = {
            'class_name': 'car',
            'confidence': .94,
            'bbox': (190, 100, 300, 200),
            'source': 'pretrained',
        }
        store.publish_detection(0, DetectionPacket(
            generation, 1, 100., 100.1, (motorcycle, car), .1, frame,
        ))
        store.publish_detection(0, DetectionPacket(
            generation, 1, 100., 100.2,
            (prediction(.82, box=(100, 100, 300, 200)),), .1, frame,
        ), accident=True)

        lane = store.snapshot()[0]
        self.assertEqual(lane.accident_result.detections, ())
        self.assertEqual(lane.accident_result.candidate_detections, ())

    def test_brief_model_accident_reaches_display_and_report_once(self):
        import numpy as np
        from unittest.mock import Mock
        from dashboard.models.dashboard import accident_detections
        from dashboard.services.events import EventRecorder
        store = DashboardStore()
        store.set_source(0, 'test.mp4')
        generation = store.snapshot()[0].generation
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        store.publish_frame(0, FramePacket(generation, 1, 100., frame))
        packet = DetectionPacket(generation, 1, 100., 100.5,
                                 (prediction(.882),), .5, frame)
        store.publish_detection(0, packet, accident=True)
        lane = store.snapshot()[0]
        self.assertEqual(len(accident_detections(lane, 100.6)), 1)
        self.assertTrue(lane.accident_result.detections[0]['new_accident'])
        accidents, violations = Mock(), Mock()
        recorder = EventRecorder(violations, accidents)
        recorder.observe_accident(0, lane, 100.6)
        recorder.observe_accident(0, lane, 100.7)
        accidents.report_accident.assert_called_once()
        violations.save_violation.assert_not_called()


if __name__ == '__main__':
    unittest.main()
