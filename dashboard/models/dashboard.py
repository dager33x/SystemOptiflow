"""Bounded, thread-safe state shared by capture, inference, timing and display."""
from dataclasses import dataclass, replace
from threading import Lock
from collections import deque
import time
from dashboard.models.stop_line import StopLine
from dashboard.models.emergency_confirmation import EmergencyConfirmation
from dashboard.models.accident_confirmation import configured_accident_confirmation
from dashboard.models.detection.vehicle_classes import QUEUE_VEHICLE_CLASSES, VEHICLE_CLASSES


DIRECTIONS = ('North', 'South', 'East', 'West')


@dataclass(frozen=True)
class FramePacket:
    generation: int
    sequence: int
    captured_at: float
    frame: object
    simulated_detections: tuple = ()
    signal: str = None
    signal_epoch: int = 0


# Frame and detection sequences are monotonic within a source generation.


@dataclass(frozen=True)
class DetectionPacket:
    generation: int
    sequence: int
    captured_at: float
    completed_at: float
    detections: tuple
    inference_seconds: float
    frame: object = None
    signal: str = None
    signal_epoch: int = 0
    # Raw specialist candidates are display-only; never feed signal control.
    candidate_detections: tuple = ()


@dataclass(frozen=True)
class LaneState:
    source: object = 'off'
    generation: int = 0
    density: int = 8
    emergency: bool = False
    accident: bool = False
    violation: bool = False
    frame: object = None
    result: object = None
    status: str = 'Off'
    signal: str = 'RED'
    remaining: float = 0
    vehicles: int = 0
    stop_line: StopLine = StopLine()
    signal_epoch: int = 0
    accident_result: object = None
    live_result: object = None
    last_incident_at: float = None
    last_incident_title: str = ''


def live_detections(lane, now):
    """Current tracked boxes, with bounded retention for slower camera rounds."""
    result = lane.live_result
    if (lane.source == 'simulation' or lane.frame is None or result is None
            or result.generation != lane.generation or lane.frame.generation != lane.generation
            or not 0 <= now-lane.frame.captured_at <= 1.
            or not 0 <= now-result.captured_at <= .75):
        return ()
    def fresh(detection):
        observed = detection.get('detected_at', result.captured_at)
        limit = 2. if detection.get('class_name') == 'emergency_vehicle' else 10.
        expires = detection.get('tracking_expires_at', observed + min(limit, 3.5))
        return 0 <= now-observed <= limit and now <= expires

    return tuple(d for d in result.detections if fresh(d))


def accident_detections(lane, now):
    """Accept newly completed accident inference without replaying stale results.

    CPU inference can exceed the traffic display's two-second capture-age limit.
    Keep the actual evidence frame, but bound total latency to ten seconds.
    """
    result = lane.accident_result or lane.result
    if (lane.source == 'simulation' or lane.frame is None or result is None
            or lane.frame.generation != lane.generation or result.generation != lane.generation
            or not 0 <= now-lane.frame.captured_at <= 1.
            or not 0 <= now-result.completed_at <= 2.
            or not 0 <= now-result.captured_at <= 10.):
        return ()
    return tuple(d for d in result.detections if d.get('class_name') == 'possible_accident'
                 and d.get('source') == 'accident')


def filter_motorcycle_only_accidents(detections, vehicle_detections):
    """Reject a motorcycle accident box without contact from another vehicle."""
    motorcycles = [d for d in vehicle_detections
                   if d.get('class_name') == 'motorcycle' and len(d.get('bbox', ())) == 4]
    other_vehicles = [d for d in vehicle_detections
                      if d.get('class_name') in VEHICLE_CLASSES
                      and d.get('class_name') != 'motorcycle'
                      and len(d.get('bbox', ())) == 4]

    def overlap_of_smaller_region(first, second):
        first_box, second_box = first['bbox'], second['bbox']
        first_area = max(0., first_box[2]-first_box[0]) * max(0., first_box[3]-first_box[1])
        second_area = max(0., second_box[2]-second_box[0]) * max(0., second_box[3]-second_box[1])
        if first_area <= 0 or second_area <= 0:
            return 0.
        intersection = (
            max(0., min(first_box[2], second_box[2])-max(first_box[0], second_box[0]))
            * max(0., min(first_box[3], second_box[3])-max(first_box[1], second_box[1]))
        )
        return intersection / min(first_area, second_area)

    kept = []
    for detection in detections:
        if detection.get('class_name') != 'possible_accident':
            kept.append(detection)
            continue
        matching_motorcycles = [
            motorcycle for motorcycle in motorcycles
            if overlap_of_smaller_region(detection, motorcycle) >= .5
        ]
        vehicle_contact = any(
            overlap_of_smaller_region(motorcycle, vehicle) >= .05
            for motorcycle in matching_motorcycles
            for vehicle in other_vehicles
        )
        if not matching_motorcycles or vehicle_contact:
            kept.append(detection)
    return kept


def active_detections(lane, now, max_frame_age=1.0, max_result_age=2.0, max_capture_age=10.0):
    """Give completed vehicle results a display/counting window on slow CPUs.

    Bound both completion age and total capture age. Urgent signal flags keep
    the shorter capture-age limit so delayed evidence cannot replay priority.
    """
    frame = lane.frame
    if (frame is None or frame.generation != lane.generation
            or not 0 <= now - frame.captured_at <= max_frame_age):
        return ()
    if lane.source == 'simulation':
        return frame.simulated_detections
    # Emergency evidence comes from the independent opti-model.pt stream. Its
    # capture age never refreshes just because the fast YOLO26 stream updates.
    specialist = lane.accident_result or lane.result
    urgent = ()
    if (specialist is not None and specialist.generation == lane.generation
            and specialist.captured_at <= specialist.completed_at <= now
            and now-specialist.captured_at <= 2. and now-specialist.completed_at <= 2.):
        urgent = tuple(d for d in specialist.detections if d.get('class_name') == 'emergency_vehicle')
    if lane.live_result is not None:
        vehicles = tuple(d for d in live_detections(lane, now) if d.get('class_name') in QUEUE_VEHICLE_CLASSES)
        return vehicles + urgent
    result = lane.result
    if (result is None or result.generation != lane.generation
            or not result.captured_at <= result.completed_at <= now
            or now - result.completed_at > max_result_age
            or now - result.captured_at > max_capture_age):
        return urgent
    vehicles = tuple(d for d in result.detections if d.get('class_name') in QUEUE_VEHICLE_CLASSES)
    return vehicles + urgent


def event_detections(lane, now):
    """Fresh completed evidence for event tracking, independent of display TTL.

    The recorder consumes each sequence once and uses the captured signal.
    Urgent signal control continues to use active_detections instead.
    """
    result = lane.result
    if (lane.source == 'simulation' or result is None or result.frame is None
            or result.generation != lane.generation
            or not result.captured_at <= result.completed_at <= now
            or now-result.completed_at > 2. or now-result.captured_at > 10.):
        return ()
    # A short display hold during an occlusion is not observed motion and must
    # never create a stop-line crossing or strengthen accident evidence.
    return tuple(d for d in result.detections if d.get('tracking_verified', True))


class DashboardStore:
    def __init__(self):
        self._lock = Lock()
        self._lanes = [LaneState(density=n) for n in (8, 5, 12, 6)]
        self._notifications = deque(maxlen=200)
        self._emergency_gates = [EmergencyConfirmation() for _ in range(4)]
        self._accident_gates = [configured_accident_confirmation() for _ in range(4)]
        self.ai_enabled = True
        self.ai_status = 'Standby — connect to a camera'
        self.accident_status = 'Accident model starting'
        self.engine_status = 'Starting traffic controller'
        self.phase = 'INITIALIZING'

    def snapshot(self):
        with self._lock:
            return tuple(self._lanes)

    def notify(self, notification):
        with self._lock:
            self._notifications.append(notification)
            if (notification.kind == 'incident' and not notification.simulated
                    and 0 <= notification.lane < len(self._lanes)):
                old = self._lanes[notification.lane]
                if old.source not in ('off', 'simulation'):
                    self._lanes[notification.lane] = replace(old,
                        last_incident_at=time.monotonic(), last_incident_title=notification.title)

    def drain_notifications(self):
        with self._lock:
            notifications = tuple(self._notifications)
            self._notifications.clear()
            return notifications

    def summary(self):
        with self._lock:
            return self.ai_enabled, self.ai_status, self.engine_status, self.phase

    def set_source(self, lane, source):
        with self._lock:
            old = self._lanes[lane]
            self._lanes[lane] = replace(old, source=source, generation=old.generation + 1,
                                        frame=None, result=None, live_result=None, accident_result=None, vehicles=0,
                                        last_incident_at=None, last_incident_title='',
                                        status='Off' if source == 'off' else 'Connecting…')

    def rewind_video(self, lane, generation):
        """Invalidate old tracks and model work at a video cut/loop."""
        with self._lock:
            old = self._lanes[lane]
            if old.generation != generation:
                return None
            generation += 1
            self._lanes[lane] = replace(old, generation=generation, frame=None, result=None,
                                        live_result=None, accident_result=None, vehicles=0,
                                        last_incident_at=None, last_incident_title='')
            return generation

    def set_simulation(self, lane, density=None, emergency=None, accident=None, violation=None):
        with self._lock:
            old = self._lanes[lane]
            self._lanes[lane] = replace(old,
                density=old.density if density is None else density,
                emergency=old.emergency if emergency is None else emergency,
                accident=old.accident if accident is None else accident,
                violation=old.violation if violation is None else violation)

    def publish_frame(self, lane, packet):
        with self._lock:
            old = self._lanes[lane]
            if packet.generation == old.generation:
                packet = replace(packet, signal=old.signal, signal_epoch=old.signal_epoch)
                self._lanes[lane] = replace(old, frame=packet, status='Simulation' if old.source == 'simulation' else 'Live')

    def set_stop_line(self, lane, line):
        with self._lock:
            self._lanes[lane] = replace(self._lanes[lane], stop_line=line)

    def publish_detection(self, lane, packet, *, accident=False):
        with self._lock:
            old = self._lanes[lane]
            field = 'accident_result' if accident else 'result'
            previous = getattr(old, field)
            if (self.ai_enabled and packet.generation == old.generation and
                    (previous is None or packet.sequence > previous.sequence)):
                if accident:
                    gate = self._accident_gates[lane]
                    detections = self._emergency_gates[lane].filter(packet)
                    vehicle_result = old.result
                    if (packet.frame is not None and vehicle_result is not None
                            and vehicle_result.generation == packet.generation
                            and vehicle_result.frame is not None
                            and vehicle_result.frame.shape[:2] == packet.frame.shape[:2]
                            and abs(vehicle_result.captured_at-packet.captured_at) <= 3.):
                        detections = tuple(filter_motorcycle_only_accidents(
                            detections, vehicle_result.detections
                        ))
                    candidates = tuple(d for d in detections if d.get('class_name') == 'possible_accident'
                                       and d.get('source') == 'accident')
                    if packet.frame is None:
                        gate.reset()
                        detections = ()
                        new_alerts = []
                    else:
                        new_alerts = gate.observe(detections, packet.frame.shape,
                                                 packet.captured_at, packet.generation)
                        detections = tuple(
                            dict(d, specialist_confirmed=True,
                                 new_accident=any(gate._match_score(d['bbox'], box) > 0
                                                  for box, _ in new_alerts)
                                 if d.get('class_name') == 'possible_accident' else False)
                            for d in detections
                            if d.get('class_name') != 'possible_accident' or
                            (d.get('source') == 'accident'
                             and d.get('confidence', 0) >= gate.continuation_confidence
                             and any(r['reported'] and r['last'] == packet.captured_at
                                     and r.get('current_confirmed', False)
                                     and gate._match_score(d['bbox'], r['box']) > 0
                                     for r in gate.regions)))
                    packet = replace(packet, detections=detections, candidate_detections=candidates)
                self._lanes[lane] = replace(old, **{field: packet})

    def publish_live_detection(self, lane, packet):
        with self._lock:
            old = self._lanes[lane]
            if (self.ai_enabled and packet.generation == old.generation
                    and (old.live_result is None or packet.sequence > old.live_result.sequence)):
                self._lanes[lane] = replace(old, live_result=packet)

    def unavailable(self, lane, generation, status):
        with self._lock:
            old = self._lanes[lane]
            if generation == old.generation:
                self._emergency_gates[lane].reset()
                self._accident_gates[lane].reset()
                self._lanes[lane] = replace(old, frame=None, result=None, live_result=None, accident_result=None, status=status)

    def set_ai(self, enabled):
        with self._lock:
            self.ai_enabled = enabled
            # Invalidate any in-flight result when toggling detection.
            self._lanes = [replace(lane, generation=lane.generation + 1, frame=None, result=None, live_result=None, accident_result=None)
                           if lane.source != 'simulation' else lane for lane in self._lanes]

    def set_status(self, *, ai=None, engine=None, phase=None, accident=None):
        with self._lock:
            if ai is not None:
                self.ai_status = ai
            if engine is not None:
                self.engine_status = engine
            if phase is not None:
                self.phase = phase
            if accident is not None:
                self.accident_status = accident

    def publish_signals(self, signals, remaining, counts):
        with self._lock:
            self._lanes = [replace(lane, signal=signals[i], remaining=remaining[i], vehicles=counts[i],
                                  signal_epoch=lane.signal_epoch + (lane.signal != signals[i]))
                           for i, lane in enumerate(self._lanes)]
