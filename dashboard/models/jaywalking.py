"""Pedestrian crossings of a full-height, invisible vertical camera boundary."""
from math import hypot, isfinite


class JaywalkingTracker:
    def __init__(self, position=.5, max_gap=10., margin=.01):
        self.position, self.max_gap, self.margin = position, max_gap, margin
        self.reset()

    def reset(self):
        self.tracks = []
        self.context = self.timestamp = None

    def observe(self, detections, shape, timestamp, generation):
        context = (generation, shape[:2], self.position)
        if context != self.context or (self.timestamp is not None and timestamp < self.timestamp):
            self.reset()
            self.context = context
        if timestamp == self.timestamp:
            return []
        self.timestamp = timestamp
        h, w = shape[:2]
        tracks = [track for track in self.tracks if 0 < timestamp-track['time'] <= self.max_gap]
        points = []
        for detection in detections:
            if detection.get('class_name') != 'person' or not detection.get('tracking_verified', True):
                continue
            box = detection.get('bbox', ())
            if len(box) != 4 or not all(isfinite(value) for value in box):
                continue
            x1, y1, x2, y2 = box
            if not (0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h):
                continue
            # Match the visible person box crossing the center of the camera.
            points.append((((x1+x2)/2/w, (y1+y2)/2/h), detection))
        pairs = []
        for i, (point, detection) in enumerate(points):
            for j, track in enumerate(tracks):
                identity = detection.get('track_id')
                if identity is not None and track['identity'] is not None and identity != track['identity']:
                    continue
                distance = hypot(point[0]-track['point'][0], point[1]-track['point'][1])
                if distance <= .4:
                    pairs.append((distance, i, j))
        matches, used = {}, set()
        for _, i, j in sorted(pairs):
            if i not in matches and j not in used:
                matches[i] = tracks[j]
                used.add(j)
        updated, crossings = [], []
        for i, (point, detection) in enumerate(points):
            track = matches.get(i, {'anchor': None, 'reported': False})
            offset = point[0]-self.position
            side = 1 if offset >= self.margin else -1 if offset <= -self.margin else 0
            anchor = track['anchor']
            if anchor is not None and side and side != anchor[2]:
                if not track['reported']:
                    crossings.append(detection)
                    track['reported'] = True
                track['anchor'] = (point[0], point[1], side)
            elif side and anchor is None:
                track['anchor'] = (point[0], point[1], side)
            track.update(point=point, time=timestamp, identity=detection.get('track_id'))
            updated.append(track)
        self.tracks = updated + [track for j, track in enumerate(tracks) if j not in used]
        return crossings
