"""Brief vehicle context through occlusion, isolated by camera and generation."""
from .detection_fusion import intersection_over_union


class RecentVehicleContext:
    def __init__(self, max_age=2.):
        self.max_age = max_age
        self.frames = {}

    def observe(self, vehicles, shape, timestamp, key):
        previous = self.frames.get(key)
        if (previous is None or previous['shape'] != tuple(shape[:2])
                or timestamp < previous['time']):
            previous = dict(shape=tuple(shape[:2]), time=timestamp, boxes=[])
        boxes = [(at, box) for at, box in previous['boxes'] if 0 <= timestamp-at <= self.max_age]
        for vehicle in vehicles:
            boxes = [(at, box) for at, box in boxes
                     if intersection_over_union(box['bbox'], vehicle['bbox']) < .5]
            boxes.append((timestamp, vehicle))
        self.frames[key] = dict(shape=tuple(shape[:2]), time=timestamp, boxes=boxes[-128:])
        # Source switches must not leave unbounded camera-generation history.
        self.frames = {camera: state for camera, state in self.frames.items()
                       if 0 <= timestamp-state['time'] <= self.max_age}
        return [box for _, box in boxes]
