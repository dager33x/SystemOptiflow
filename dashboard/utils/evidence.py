"""Portable screenshot backups for event logs."""
import base64
import cv2


def encode_evidence(frame):
    if frame is None:
        return []
    try:
        ok, encoded = cv2.imencode('.jpg', frame)
    except cv2.error:
        import logging
        logging.getLogger(__name__).exception('Could not encode event evidence')
        return []
    if not ok:
        import logging
        logging.getLogger(__name__).error('Could not encode event evidence')
        return []
    return [{'name': 'Detection screenshot', 'data': 'data:image/jpeg;base64,' + base64.b64encode(encoded).decode('ascii')}]


def merge_cached_evidence(remote, local):
    from pathlib import Path
    if local.get('images') and not remote.get('images'):
        remote['images'] = local['images']
    cached, current = local.get('image_url'), remote.get('image_url')
    if cached and (not current or not Path(str(current)).is_file()):
        remote['image_url'] = cached
