"""Temporal incident checks, independent of widgets and capture cadence."""
import logging
from dataclasses import replace
from dashboard.models.stop_line import CrossingTracker
from dashboard.models.jaywalking import JaywalkingTracker
from dashboard.models.incident_detection import IncidentDetector, overlap
from dashboard.models.collision_detection import CollisionDetector
from dashboard.utils.app_config import SETTINGS
from dashboard.models.notification import Notification
from dashboard.models.accident_confirmation import AccidentConfirmation

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)


class EventRecorder:
    def __init__(self, violations, accidents, notifier=None):
        self.violations, self.accidents = violations, accidents
        self.notifier = notifier
        self.crossings = [CrossingTracker() for _ in range(4)]
        self.pedestrian_crossings = [JaywalkingTracker(position=.5) for _ in range(4)]
        self.collision_detectors = [CollisionDetector() for _ in range(4)]
        self.collision_tokens = [None] * 4
        self.collision_frames = [None] * 4
        self.incidents = [IncidentDetector(
            min_confidence=SETTINGS.get('incident_min_confidence', .65),
            hold_seconds=SETTINGS.get('incident_stop_seconds', 2.)) for _ in range(4)]
        self.tokens = [None] * 4
        self.pedestrian_tokens = [None] * 4
        self.accident_tokens = [None] * 4
        self.jaywalkers = [AccidentConfirmation(SETTINGS.get('jaywalking_confidence', .65),
                           max_gap=8., clear_seconds=10.,
                           class_name='possible_jaywalking', source='violation') for _ in range(4)]
        self.last_incident = [None] * 4
        self.incident_regions = [[] for _ in range(4)]
        self.incident_contexts = [None] * 4
        self.last_diagnostic = [float('-inf')] * 4
        self.violation_count = 0

    def observe(self, lane_id, lane, detections, learned_detections=None):
        if (lane.source == 'simulation' or lane.result is None
                or lane.result.generation != lane.generation):
            self.crossings[lane_id].reset()
            self.incidents[lane_id].reset()
            self.tokens[lane_id] = None
            return
        token = (lane.generation, lane.result.sequence)
        if token == self.tokens[lane_id]:
            return  # A cached prediction cannot confirm an accident repeatedly.
        self.tokens[lane_id] = token
        frame = lane.result.frame
        if frame is None:
            self.crossings[lane_id].reset()
            self.incidents[lane_id].reset()
            return
        h, w = frame.shape[:2]
        crossings = self.crossings[lane_id].observe(
            detections, frame.shape, lane.stop_line, lane.result.captured_at,
            lane.generation, lane.result.signal, lane.result.signal_epoch)
        for detection in crossings:
            import cv2
            evidence = frame.copy()
            line = lane.stop_line
            cv2.line(evidence, *line.endpoints(frame.shape), (56, 50, 255), 3)
            x1, y1, x2, y2 = map(int, detection['bbox'])
            cv2.rectangle(evidence, (x1, y1), (x2, y2), (56, 50, 255), 2)
            cv2.putText(evidence, 'RED LIGHT - STOP LINE CROSSED', (12, 28),
                        cv2.FONT_HERSHEY_SIMPLEX, .6, (56, 50, 255), 2)
            self.violations.save_violation(
                lane_id,
                'Red Light Violation',
                evidence,
                vehicle_type=detection.get('class_name'),
            )
            self.violation_count += 1
            self._notify('violation', lane_id, 'Red-light violation',
                         'A vehicle crossed the stop line during a red signal.')
        # Vehicle overlap/motion is not an accident classification. Keep the
        # legacy heuristic opt-in so it cannot bypass the trained model gate
        # (including when the model is missing or returns no accident boxes).
        candidates = []
        if SETTINGS.get('enable_motion_incident_alerts', False):
            candidates = self.incidents[lane_id].observe(
                detections, frame.shape, lane.result.captured_at, lane.generation,
                lane.result.signal, lane.result.signal_epoch)
        else:
            self.incidents[lane_id].reset()
        learned = detections if learned_detections is None else learned_detections
        # Fast vehicle observations must not advance the slower model's clock.
        # The independent accident stream is consumed by observe_accident().
        if candidates or any(d.get('source') == 'accident' for d in learned):
            self._record_incidents(lane_id, lane, frame, learned, candidates)

    def observe_collision(self, lane_id, lane, now):
        """Independent motion evidence from original vehicle inference frames."""
        detector = self.collision_detectors[lane_id]
        result = lane.result
        if (lane.source in ('off', 'simulation') or
                not SETTINGS.get('enable_automatic_incident_logging', False) or
                not SETTINGS.get('enable_collision_motion_detection', True)):
            detector.reset()
            self.collision_tokens[lane_id] = None
            self.collision_frames[lane_id] = None
            return
        if (result is None or result.frame is None or result.generation != lane.generation
                or not result.captured_at <= result.completed_at <= now
                or now-result.completed_at > 2. or now-result.captured_at > 10.):
            return
        token = (result.generation, result.sequence)
        if token == self.collision_tokens[lane_id]:
            return
        self.collision_tokens[lane_id] = token
        import cv2
        import numpy as np
        small = cv2.resize(cv2.cvtColor(result.frame, cv2.COLOR_BGR2GRAY), (64, 36))
        previous = self.collision_frames[lane_id]
        if previous is not None and float(np.mean(cv2.absdiff(previous, small))) > 65.:
            detector.reset()  # Video edits cannot establish vehicle contact.
            self.incident_regions[lane_id] = []
        self.collision_frames[lane_id] = small
        specialist = getattr(lane, 'accident_result', None)
        support = ()
        if (specialist is not None and specialist.frame is not None
                and specialist.generation == result.generation
                and specialist.frame.shape[:2] == result.frame.shape[:2]
                and 0 <= result.captured_at-specialist.captured_at <= 1.5
                and specialist.completed_at <= now and now-specialist.completed_at <= 2.):
            support = specialist.candidate_detections
        candidates = detector.observe(result.detections, result.frame.shape,
                                      result.captured_at, result.generation, accident_evidence=support)
        if candidates:
            LOGGER.info('Motion collision candidate: lane=%d sequence=%d', lane_id, result.sequence)
            self._record_incidents(lane_id, lane, result.frame, (), candidates,
                                   candidate_reasons=detector.alert_evidence)

    def observe_pedestrians(self, lane_id, lane, now):
        """Consume original YOLO results even when display optical flow is lost."""
        result = lane.result
        if lane.source in ('simulation', 'off'):
            self.pedestrian_crossings[lane_id].reset()
            self.pedestrian_tokens[lane_id] = None
            return
        if (result is None or result.generation != lane.generation or result.frame is None
                or not result.captured_at <= result.completed_at <= now
                or now-result.completed_at > 2. or now-result.captured_at > 10.):
            return
        token = (lane.generation, result.sequence)
        if token == self.pedestrian_tokens[lane_id]:
            return
        self.pedestrian_tokens[lane_id] = token
        tracker = self.pedestrian_crossings[lane_id]
        tracker.position = .5  # Vertical center, independently of stop-line calibration.
        for detection in tracker.observe(result.detections, result.frame.shape,
                                         result.captured_at, lane.generation):
            import cv2
            evidence = result.frame.copy()
            x1, y1, x2, y2 = map(round, detection['bbox'])
            cv2.rectangle(evidence, (x1, y1), (x2, y2), (56, 50, 255), 2)
            cv2.putText(evidence, 'JAYWALKING - CENTER CROSSED', (12, 28),
                        cv2.FONT_HERSHEY_SIMPLEX, .6, (56, 50, 255), 2)
            self.violations.save_violation(lane_id, 'Jaywalking', evidence)
            self.violation_count += 1
            LOGGER.info('Jaywalking captured: lane=%d sequence=%d bbox=%s',
                        lane_id, result.sequence, detection['bbox'])
            self._notify('violation', lane_id, 'Jaywalking',
                         'A person crossed the center of the camera. Review the captured evidence.')

    def observe_accident(self, lane_id, lane, now):
        result = lane.accident_result
        if lane.source in ('simulation', 'off'):
            self.accident_tokens[lane_id] = None
            self.jaywalkers[lane_id].reset()
            return
        if result is None or result.generation != lane.generation:
            return
        token = (result.generation, result.sequence)
        if (token == self.accident_tokens[lane_id] or result.frame is None
                or not result.captured_at <= result.completed_at <= now
                or now-result.completed_at > 2 or now-result.captured_at > 10):
            return
        evidence_lane = replace(lane, result=result)
        self._record_incidents(lane_id, evidence_lane, result.frame, result.detections, ())
        for box, confidence in self.jaywalkers[lane_id].observe(
                result.detections, result.frame.shape, result.captured_at, result.generation):
            import cv2
            evidence = result.frame.copy()
            x1, y1, x2, y2 = map(round, box)
            cv2.rectangle(evidence, (x1, y1), (x2, y2), (56, 50, 255), 3)
            cv2.putText(evidence, 'POSSIBLE JAYWALKING - REVIEW REQUIRED', (12, 28),
                        cv2.FONT_HERSHEY_SIMPLEX, .6, (56, 50, 255), 2)
            self.violations.save_violation(lane_id, 'Possible Jaywalking', evidence)
            self.violation_count += 1
            self._notify('violation', lane_id, 'Possible jaywalking',
                         'Repeated model predictions identified a pedestrian region. Review the evidence.')

        self.accident_tokens[lane_id] = token

    def _record_incidents(self, lane_id, lane, frame, learned_detections, candidates,
                          *, candidate_reasons=None):
        if not SETTINGS.get('enable_automatic_incident_logging', False):
            self.incidents[lane_id].reset()
            return
        h, w = frame.shape[:2]
        context = (lane.source, lane.generation)
        if context != self.incident_contexts[lane_id]:
            self.incident_regions[lane_id] = []
            self.incident_contexts[lane_id] = context
        at = lane.result.captured_at
        self.incident_regions[lane_id] = [(time, box) for time, box in self.incident_regions[lane_id]
                                           if 0 <= at-time < 30.]
        def recent(box):
            return any(overlap(box, previous) > .1 for _, previous in self.incident_regions[lane_id])
        def normalized(box):
            return tuple(value/(w if i%2 == 0 else h) for i, value in enumerate(box))
        # Only temporally confirmed specialist observations may log.
        learned = [(d['bbox'], d['confidence']) for d in learned_detections
                   if d.get('class_name') == 'possible_accident'
                   and d.get('source') == 'accident'
                   and d.get('specialist_confirmed', False)
                   and d.get('confidence', 0) >= SETTINGS.get('accident_model_confidence', .3)
                   and not recent(normalized(d['bbox']))]
        if learned:
            import cv2
            evidence = frame.copy()
            for box, confidence in learned:
                x1, y1, x2, y2 = map(round, box)
                cv2.rectangle(evidence, (x1, y1), (x2, y2), (0, 165, 255), 3)
                label = f'Accident {confidence:.0%}'
                (label_width, label_height), baseline = cv2.getTextSize(
                    label, cv2.FONT_HERSHEY_SIMPLEX, .55, 2
                )
                padding = 4
                label_x = max(0, min(x1, w - label_width - 2 * padding))
                label_y = y1 - label_height - baseline - 2 * padding
                if label_y < 32:
                    label_y = min(h - label_height - baseline - 2 * padding, y2 + 2)
                label_y = max(0, label_y)
                cv2.rectangle(
                    evidence,
                    (label_x, label_y),
                    (label_x + label_width + 2 * padding,
                     label_y + label_height + baseline + 2 * padding),
                    (0, 165, 255),
                    -1,
                )
                cv2.putText(
                    evidence,
                    label,
                    (label_x + padding, label_y + padding + label_height),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    .55,
                    (0, 0, 0),
                    2,
                    cv2.LINE_AA,
                )
            cv2.putText(evidence, 'POSSIBLE ACCIDENT - REVIEW REQUIRED', (12, 28),
                        cv2.FONT_HERSHEY_SIMPLEX, .55, (0, 165, 255), 2)
            self.accidents.report_accident(lane_id, 'Moderate',
                f'Possible accident: model detection by {SETTINGS.get("accident_model_file", "opti-model.pt")}. '
                f'Model confidence: {max(c for _, c in learned):.1%}.', evidence)
            self._notify('incident', lane_id, 'Possible accident',
                         'Model accident detections were added to Accident Reports for review.')
            self.last_incident[lane_id] = (lane.source, lane.result.captured_at)
            self.incident_regions[lane_id].extend((at, normalized(box)) for box, _ in learned)
        for boxes in candidates:
            reasons = (candidate_reasons or {}).get(boxes[0], [])
            region = (min(box[0] for box in boxes), min(box[1] for box in boxes),
                      max(box[2] for box in boxes), max(box[3] for box in boxes))
            if recent(region):
                continue
            import cv2
            evidence = frame.copy()
            for x1, y1, x2, y2 in boxes:
                cv2.rectangle(evidence, (round(x1*w), round(y1*h)),
                              (round(x2*w), round(y2*h)), (0, 190, 255), 2)
            cv2.putText(evidence, 'POSSIBLE COLLISION - REVIEW REQUIRED', (12, 28),
                        cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 190, 255), 2)
            self.accidents.report_accident(lane_id, 'Moderate',
                'Possible collision - review required. Distinct vehicle paths converged, '
                'made apparent contact, followed by persistent localized impact evidence. '
                + ('Evidence: ' + '; '.join(reasons) + '. ' if reasons else '') +
                'Automated visual evidence only; crash and severity are unconfirmed.', evidence)
            self._notify('incident', lane_id, 'Possible collision',
                         'Vehicle contact was followed by persistent impact evidence. Review the captured image.')
            self.last_incident[lane_id] = (lane.source, lane.result.captured_at)
            self.incident_regions[lane_id].append((at, region))

    def rule_violation(self, lane_id, lane):
        if lane.source != 'simulation' and lane.frame is not None:
            self.violations.save_violation(lane_id, 'Jaywalking', lane.frame.frame.copy())
            self.violation_count += 1
            self._notify('violation', lane_id, 'Pedestrian violation',
                         'A pedestrian violation was detected. Review the camera footage.')

    def _notify(self, kind, lane_id, title, message):
        if self.notifier is not None:
            self.notifier(Notification(kind, lane_id, title, message))
