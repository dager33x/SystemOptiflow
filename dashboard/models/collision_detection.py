"""Review candidates from closing vehicle approaches and persistent impact evidence.

This is temporal traffic evidence, not an accident classifier. Contact alone,
parked cars and vehicles that continue moving must not produce an alert.
"""
from itertools import combinations
from math import hypot, isfinite

from dashboard.models.incident_detection import IncidentDetector, center, overlap, distance, area


class CollisionDetector(IncidentDetector):
    def __init__(self, min_confidence=.3, hold_seconds=.6, max_gap=2.5):
        super().__init__(min_confidence, hold_seconds, max_gap)

    def reset(self):
        super().reset()
        self.contacts = []
        self.reported_regions = []
        self.alert_evidence = {}

    def observe(self, detections, shape, timestamp, generation, signal=None, signal_epoch=0,
                *, accident_evidence=()):
        context = (generation, tuple(shape[:2]))
        if context != self.context or (self.timestamp is not None and
                (timestamp < self.timestamp or timestamp-self.timestamp > self.max_gap)):
            self.reset()
            self.context = context
        if self.timestamp == timestamp:
            return []
        self.timestamp = timestamp
        self.alert_evidence = {}
        boxes = self._boxes(detections, shape)
        old = [t for t in self.tracks.values() if 0 < timestamp-t['at'] <= self.max_gap]
        pairs = []
        for i, box in enumerate(boxes):
            for j, track in enumerate(old):
                previous = track['box']
                scale = hypot(previous[2]-previous[0], previous[3]-previous[1])
                ratio = ((box[2]-box[0])*(box[3]-box[1]) /
                         max(1e-8, (previous[2]-previous[0])*(previous[3]-previous[1])))
                cost = distance(center(box), center(previous))/max(.001, scale)
                if .25 <= ratio <= 4 and cost <= 1.5:
                    pairs.append((cost, i, j))
        matches, used = {}, set()
        for _, i, j in sorted(pairs):
            if i not in matches and j not in used:
                matches[i] = old[j]
                used.add(j)
        current = []
        for i, box in enumerate(boxes):
            prior = matches.get(i)
            velocity = None
            history = list(prior['history']) if prior else []
            history = [(at, previous) for at, previous in history if timestamp-at <= 1.]
            stationary_since = None
            stationary_box = None
            if prior:
                samples = [(at, previous) for at, previous in history if timestamp-at >= .15]
                if samples:
                    at, previous = samples[-1]
                    dt = timestamp-at
                    a, b = center(previous), center(box)
                    velocity = ((b[0]-a[0])/dt, (b[1]-a[1])/dt)
                ratio = area(box)/max(1e-8, area(prior['box']))
                if (velocity is not None and hypot(*velocity) <= .03
                        and .97 <= ratio <= 1.03 and overlap(box, prior['box']) >= .8):
                    origin = prior.get('stationary_box') or prior['box']
                    scale = hypot(origin[2]-origin[0], origin[3]-origin[1])
                    if (.95 <= area(box)/max(1e-8, area(origin)) <= 1.05
                            and distance(center(box), center(origin)) <= .05*scale):
                        stationary_box = origin
                        stationary_since = prior.get('stationary_since')
                        if stationary_since is None:
                            stationary_since = prior['at']
            history.append((timestamp, box))
            current.append(dict(box=box, at=timestamp, previous=prior['box'] if prior else None,
                                velocity=velocity, history=history, stationary_since=stationary_since,
                                stationary_box=stationary_box,
                                previous_velocity=prior['velocity'] if prior else None))

        # At a parked-vehicle impact YOLO can absorb the incoming car into the
        # larger truck box. Require an observed approach, disappearance at the
        # target, and a persistent expansion of that previously stationary box.
        for j, incoming in enumerate(old):
            velocity = incoming['velocity']
            if j in used or velocity is None or hypot(*velocity) < .04:
                continue
            box = incoming['box']
            dt = timestamp-incoming['at']
            if dt > .8:
                continue
            for i, target in matches.items():
                if (target['velocity'] is None or hypot(*target['velocity']) > .03
                        or target.get('stationary_since') is None
                        or timestamp-target['stationary_since'] < 1.):
                    continue
                previous = target['box']
                present = current[i]['box']
                if area(present) < area(previous)*1.08:
                    continue
                projected = (center(box)[0]+velocity[0]*dt, center(box)[1]+velocity[1]*dt)
                if distance(projected, center(previous)) >= distance(center(box), center(previous)):
                    continue
                pad = .3*max(box[2]-box[0], box[3]-box[1])
                expanded = (previous[0]-pad, previous[1]-pad, previous[2]+pad, previous[3]+pad)
                if overlap(box, expanded) <= 0:
                    continue
                region = (min(box[0], present[0]), min(box[1], present[1]),
                          max(box[2], present[2]), max(box[3], present[3]))
                if any(overlap(region, item['region']) > .2 for item in self.contacts):
                    continue
                self.contacts.append(dict(region=region, start=timestamp, speed=hypot(*velocity),
                    moving=[box], stationary_partner=True, occlusion=True,
                    target_area=area(previous), stopped_at=None, samples=0))

        # Seed newly observed closing contact, including a moving vehicle
        # striking a stationary one or catching a slower vehicle ahead.
        # This clock is independent of signals and the framewise accident model.
        for a, b in combinations(current, 2):
            if (a['previous'] is None or b['previous'] is None
                    or a['velocity'] is None or b['velocity'] is None):
                continue
            va, vb = a['velocity'], b['velocity']
            sa, sb = hypot(*va), hypot(*vb)
            aa, bb = a['box'], b['box']
            scale = (hypot(aa[2]-aa[0], aa[3]-aa[1]) + hypot(bb[2]-bb[0], bb[3]-bb[1]))/2
            relative_speed = hypot(va[0]-vb[0], va[1]-vb[1])
            if max(sa, sb) < .3*scale or relative_speed < .3*scale:
                continue
            if not .04 <= overlap(aa, bb) <= .65 or overlap(a['previous'], b['previous']) >= .04:
                continue
            if abs(aa[3]-bb[3]) > .5*max(aa[3]-aa[1], bb[3]-bb[1]):
                continue
            if distance(center(aa), center(bb)) >= distance(center(a['previous']), center(b['previous'])):
                continue
            region = (min(aa[0], bb[0]), min(aa[1], bb[1]), max(aa[2], bb[2]), max(aa[3], bb[3]))
            if any(overlap(region, item['region']) > .2 for item in self.contacts):
                continue
            moving = [t['box'] for t, speed in ((a, sa), (b, sb)) if speed >= .2*scale]
            self.contacts.append(dict(region=region, start=timestamp, speed=max(sa, sb), moving=moving,
                                      stationary_partner=min(sa, sb) < .2*scale,
                                      stopped_at=None, samples=0))

        alerts = []
        remaining = []
        for contact in self.contacts:
            if timestamp-contact['start'] > 5.:
                continue
            region = contact['region']
            signals = contact.setdefault('signals', {})
            nearby = [t for t in current if overlap(t['box'], region) >= .15]
            for track in nearby:
                velocity, previous_velocity = track['velocity'], track['previous_velocity']
                if velocity is None or previous_velocity is None:
                    continue
                speed, previous_speed = hypot(*velocity), hypot(*previous_velocity)
                box = track['box']
                scale = hypot(box[2]-box[0], box[3]-box[1])
                if previous_speed >= .3*scale and speed <= previous_speed*.45:
                    signals['sudden deceleration'] = timestamp
                if (min(speed, previous_speed) >= .15*scale and
                        sum(a*b for a,b in zip(velocity, previous_velocity)) < .2*speed*previous_speed):
                    signals['abrupt direction change'] = timestamp
            h, w = shape[:2]
            for prediction in accident_evidence:
                if (prediction.get('class_name') != 'possible_accident'
                        or prediction.get('source') != 'accident'
                        or not isfinite(prediction.get('confidence', 0))
                        or prediction.get('confidence', 0) < .6):
                    continue
                raw = prediction.get('bbox', ())
                if len(raw) != 4 or not all(isfinite(value) for value in raw):
                    continue
                hint = tuple(value/(w if i%2 == 0 else h) for i,value in enumerate(raw))
                if overlap(hint, region) >= .1:
                    signals['accident model support'] = timestamp
            signals = {name: at for name,at in signals.items() if timestamp-at <= 1.5}
            contact['signals'] = signals
            continuing_contact = any(.04 <= overlap(a['box'], b['box']) <= .65
                                     for a,b in combinations(nearby, 2))
            fused = False
            if continuing_contact and len(signals) >= 2 and timestamp > contact['start']:
                contact.setdefault('fusion_start', timestamp)
                contact['fusion_samples'] = contact.get('fusion_samples', 0)+1
                fused = (contact['fusion_samples'] >= 3 and timestamp-contact['fusion_start'] >= .4)
            else:
                contact.pop('fusion_start', None)
                contact['fusion_samples'] = 0
            # Occlusion may merge/reassign vehicle IDs at impact. Require fresh
            # localized stopping evidence rather than retaining stale identities.
            stopped = [t for t in current if t['velocity'] is not None
                       and overlap(t['box'], region) >= .15
                       and hypot(*t['velocity']) <= min(contact['speed']*.25, .06)]
            if contact.get('occlusion'):
                stopped = [t for t in current if overlap(t['box'], region) >= .5
                           and area(t['box']) >= contact['target_area']*1.06
                           and t['velocity'] is not None and hypot(*t['velocity']) <= .12]
            elif contact['stationary_partner']:
                # A truck that was parked before impact cannot itself confirm
                # deceleration. Require a fresh match to the incoming vehicle.
                def incoming(box):
                    for target in contact['moving']:
                        ratio = ((box[2]-box[0])*(box[3]-box[1]) /
                                 max(1e-8, (target[2]-target[0])*(target[3]-target[1])))
                        if .25 <= ratio <= 4 and overlap(box, target) >= .1:
                            return True
                    return False
                stopped = [t for t in stopped if incoming(t['box'])]
            confirmed_stop = False
            if stopped and timestamp > contact['start']:
                if contact['stopped_at'] is None:
                    contact['stopped_at'] = timestamp
                contact['samples'] += 1
                confirmed_stop = timestamp-contact['stopped_at'] >= self.hold_seconds and contact['samples'] >= 3
            else:
                contact['stopped_at'], contact['samples'] = None, 0
            if confirmed_stop or fused:
                self.reported_regions = [(at, box) for at, box in self.reported_regions if timestamp-at < 30.]
                if not any(overlap(region, box) > .1 for _, box in self.reported_regions):
                    evidence_box = stopped[0]['box'] if stopped else nearby[0]['box']
                    alerts.append((region, evidence_box))
                    self.reported_regions.append((timestamp, region))
                    reasons = ['closing vehicle paths', 'new bounding-box contact']
                    if contact.get('occlusion'):
                        reasons.extend(['incoming vehicle disappeared at stationary target',
                                        'persistent target-box expansion'])
                    elif confirmed_stop:
                        reasons.append('sustained localized deceleration')
                    if fused:
                        reasons.extend(sorted(signals))
                        reasons.append('repeated contact observations')
                    self.alert_evidence[region] = reasons
                continue
            remaining.append(contact)
        self.contacts = remaining
        self.tracks = {i: track for i, track in enumerate(current)}
        return alerts
