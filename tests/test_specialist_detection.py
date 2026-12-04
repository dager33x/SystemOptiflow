"""Regression checks for specialist routing without changing vehicle inference."""
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from dashboard.models.accident_confirmation import configured_accident_confirmation
from dashboard.models.emergency_confirmation import EmergencyConfirmation
from dashboard.models.detection.yolo_detector import YOLODetector, normalize_specialist_label
from dashboard.utils.app_config import SETTINGS


class Network:
    def __init__(self, names, scores):
        self.names = names
        self.boxes = [SimpleNamespace(cls=[index], conf=[score], xyxy=[[10, 10, 60, 60]])
                      for index, score in enumerate(scores)]

    def __call__(self, frame, **kwargs):
        self.kwargs = kwargs
        return [SimpleNamespace(boxes=self.boxes)]


class SpecialistTests(unittest.TestCase):
    def setUp(self):
        policy = patch.dict(SETTINGS, emergency_confirmation_confidence=.7,
                            emergency_confirmation_min_frames=2, emergency_confirmation_hold_seconds=.75,
                            yolo_emergency_confidence=.5, accident_confirmation_confidence=.8,
                            accident_model_min_frames=4, accident_model_hold_seconds=2.5)
        policy.start()
        self.addCleanup(policy.stop)
        self.detector = YOLODetector.__new__(YOLODetector)
        self.detector.confidence_threshold = .99
        self.detector.device = 'cpu'
        self.detector.image_size = 512
        self.detector.include_violations = True
        self.detector.logger = logging.getLogger(__name__)
        self.frame = np.zeros((100, 100, 3), dtype=np.uint8)

    def test_aliases(self):
        self.assertEqual(normalize_specialist_label('z_accident'), 'accident')
        self.assertEqual(normalize_specialist_label('Emergency Vehicle'), 'emergency_vehicle')
        self.assertEqual(normalize_specialist_label('ambulance'), 'emergency_vehicle')

    def test_emergency_is_independent_of_vehicle_slider(self):
        model = Network({0: 'emergency vehicle', 1: 'car', 2: 'accident', 3: 'jaywalker'}, [.8, .999, .85, .999])
        found = self.detector._predict(model, self.frame, 'custom')
        self.assertEqual([d['class_name'] for d in found], ['emergency_vehicle', 'possible_accident'])
        self.assertEqual([d['source'] for d in found], ['custom', 'accident'])
        self.assertEqual(model.kwargs['conf'], min(SETTINGS['yolo_emergency_confidence'],
                                                  SETTINGS['accident_model_confidence']))
        self.assertEqual(model.kwargs['classes'], [0, 2])

    def test_accident_only_uses_its_own_class_and_threshold(self):
        for label in ('accident', 'z_accident'):
            model = Network({0: label, 1: 'emergency vehicle', 2: 'car'}, [.85, .999, .999])
            found = self.detector._predict(model, self.frame, 'accident')
            self.assertEqual([d['class_name'] for d in found], ['possible_accident'])
            self.assertEqual(found[0]['source'], 'accident')
            self.assertEqual(model.kwargs['conf'], SETTINGS['accident_model_confidence'])
            self.assertEqual(model.kwargs['classes'], [0])

    def test_pretrained_vehicle_options_are_unchanged(self):
        model = Network({0: 'car', 1: 'truck'}, [.999, .999])
        found = self.detector._predict(model, self.frame, 'pretrained')
        self.assertEqual([d['class_name'] for d in found], ['car', 'truck'])
        self.assertNotIn('classes', model.kwargs)
        self.assertEqual(model.kwargs['conf'], .99)

    def packet(self, sequence, at, confidence=.8, generation=0, box=(10, 10, 60, 60)):
        detections = () if confidence is None else ({'class_name': 'emergency_vehicle',
            'source': 'custom', 'confidence': confidence, 'bbox': box},)
        return SimpleNamespace(frame=self.frame, sequence=sequence, captured_at=at,
                               generation=generation, detections=detections)

    def test_repeated_emergency_below_93_percent_confirms(self):
        gate = EmergencyConfirmation()
        self.assertFalse(gate.filter(self.packet(1, 0)))
        self.assertTrue(gate.filter(self.packet(2, 1)))

    def test_replay_low_confidence_and_missing_frames_do_not_confirm(self):
        gate = EmergencyConfirmation()
        first = self.packet(1, 0)
        self.assertFalse(gate.filter(first))
        self.assertFalse(gate.filter(first))
        self.assertFalse(gate.filter(self.packet(2, 1, .69)))
        self.assertFalse(gate.filter(self.packet(3, 2)))
        self.assertFalse(gate.filter(self.packet(4, 3, None)))
        self.assertFalse(gate.filter(self.packet(5, 4)))

    def test_generation_and_different_vehicle_reset_emergency_evidence(self):
        gate = EmergencyConfirmation()
        gate.filter(self.packet(1, 0))
        self.assertFalse(gate.filter(self.packet(2, 1, generation=1)))
        self.assertFalse(gate.filter(self.packet(3, 2, generation=1, box=(65, 65, 95, 95))))

    def test_confirmed_ambulance_tolerates_only_brief_fresh_weak_evidence(self):
        gate = EmergencyConfirmation()
        gate.filter(self.packet(1, 0))
        self.assertTrue(gate.filter(self.packet(2, 1)))
        self.assertTrue(gate.filter(self.packet(3, 2, .6)))
        self.assertTrue(gate.filter(self.packet(4, 3, .6)))
        self.assertFalse(gate.filter(self.packet(5, 4, .6)))
        self.assertFalse(gate.filter(self.packet(6, 5, .6)))

    def test_weak_neighbor_cannot_inherit_confirmed_ambulance(self):
        gate = EmergencyConfirmation()
        gate.filter(self.packet(1, 0))
        gate.filter(self.packet(2, 1))
        self.assertFalse(gate.filter(self.packet(3, 2, .6, box=(65, 65, 95, 95))))

    def test_missing_emergency_frame_does_not_emit_held_detection(self):
        gate = EmergencyConfirmation()
        gate.filter(self.packet(1, 0))
        gate.filter(self.packet(2, 1))
        self.assertFalse(gate.filter(self.packet(3, 2, None)))
        self.assertFalse(gate.filter(self.packet(4, 3, .6)))

    def test_accident_uses_configured_fresh_frame_count(self):
        with patch.dict(SETTINGS, accident_model_min_frames=4):
            gate = configured_accident_confirmation()
        evidence = [{'class_name': 'possible_accident', 'source': 'accident',
                     'confidence': .85, 'bbox': (10, 10, 60, 60)}]
        for at in (0, 1, 2):
            self.assertFalse(gate.observe(evidence, self.frame.shape, at, 0))
        self.assertFalse(gate.observe(evidence, self.frame.shape, 2, 0))
        self.assertTrue(gate.observe(evidence, self.frame.shape, 3, 0))

    def test_weak_accident_evidence_cannot_alert(self):
        gate = configured_accident_confirmation()
        evidence = [{'class_name': 'possible_accident', 'source': 'accident',
                     'confidence': .7, 'bbox': (10, 10, 60, 60)}]
        for at in range(8):
            self.assertFalse(gate.observe(evidence, self.frame.shape, at, 0))


if __name__ == '__main__':
    unittest.main()
