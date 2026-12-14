"""Qt report, incident, settings and administration pages."""
import csv
import html
import base64
import hashlib
import json
import logging
import math
import time
import re
import mimetypes
import binascii
from io import BytesIO
from datetime import datetime, timezone
from PIL import Image, ImageOps
from pathlib import Path
from PySide6.QtCore import Qt, QUrl, QRectF, QSize, QSizeF, QPointF, QByteArray, QBuffer, QIODevice, QMarginsF
from PySide6.QtGui import (
    QPixmap, QPainter, QColor, QPen, QTextDocument, QTextCursor,
    QPageLayout, QImage,
)
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QLineEdit,
    QTextEdit, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QMessageBox, QFileDialog, QAbstractItemView, QListWidget, QListWidgetItem, QSplitter,
    QFrame, QGridLayout, QTabWidget)
from dashboard.views.widgets import LANE_NAMES
from dashboard.models.user import User
from dashboard.utils.paths import get_data_path

LOGGER = logging.getLogger(__name__)


def lane_display_name(value):
    label = str(value) if value not in (None, '') else '—'
    local_suffix = ' (local)'
    if label.casefold().endswith(local_suffix):
        label = label[:-len(local_suffix)].rstrip()

    lane_index = None
    if isinstance(value, int) and not isinstance(value, bool):
        lane_index = value
    elif label.isdigit():
        lane_index = int(label)
    if lane_index is not None and 0 <= lane_index < len(LANE_NAMES):
        return LANE_NAMES[lane_index]
    return label


def local_timestamp_label(value):
    if value in (None, ''):
        return '—'
    try:
        instant = (
            value if isinstance(value, datetime)
            else datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
        )
    except ValueError:
        return str(value)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone().strftime('%Y-%m-%d %H:%M:%S')


def model_detection_summary(row, attachments):
    fields = ('violation_type', 'detection_type', 'class_name', 'category',
              'issue_type', 'report_type', 'title', 'description')
    text = ' '.join(str(row.get(key) or '') for key in fields)
    text += ' ' + ' '.join(str(item.get('name') or '') for item in attachments)
    normalized = text.casefold()

    if 'jaywalk' in normalized or 'pedestrian' in normalized:
        return 'Jaywalking detected by the Model'
    if any(term in normalized for term in ('accident', 'collision', 'crash')):
        confidence = None
        for key in ('accident_confidence', 'model_confidence',
                    'detection_confidence', 'confidence'):
            value = row.get(key)
            if isinstance(value, bool) or value in (None, ''):
                continue
            percentage_text = str(value).strip()
            is_percentage = percentage_text.endswith('%')
            try:
                confidence = float(percentage_text.rstrip('%').strip())
            except ValueError:
                confidence = None
            if confidence is not None:
                if not is_percentage and 0 <= confidence <= 1:
                    confidence *= 100
                if 0 <= confidence <= 100:
                    break
                confidence = None

        if confidence is None:
            for key in ('description', 'title'):
                match = re.search(
                    r'(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%',
                    str(row.get(key) or ''),
                )
                if match:
                    confidence = float(match.group(1))
                    break

        if confidence is not None:
            return f'Accident {confidence:.0f}% detected by the Model'
        return 'Accident detected by the Model'
    if 'violation' in normalized or 'red light' in normalized:
        return 'Violation detected by the Model'
    return ''


def attachment_type_label(attachments):
    types = []
    image_extensions = {'.jpg', '.jpeg', '.jfif', '.png', '.webp'}
    for attachment in attachments:
        mime = str(attachment.get('mime') or '').casefold()
        extension = Path(attachment.get('name') or '').suffix.casefold()
        if mime == 'application/pdf' or extension == '.pdf':
            kind = 'PDF'
        elif mime.startswith('image/') or extension in image_extensions:
            kind = 'Image'
        else:
            kind = 'Unknown'
        if kind not in types:
            types.append(kind)
    return ', '.join(types) if types else 'No attachment'


def has_pdf_attachment(attachments):
    return any(
        str(attachment.get('mime') or '').casefold() == 'application/pdf'
        or Path(attachment.get('name') or '').suffix.casefold() == '.pdf'
        for attachment in attachments
    )


def attachment_capture_time(attachments):
    timestamp_pattern = re.compile(
        r'(?P<date>\d{4}-\d{2}-\d{2})T'
        r'(?P<hour>\d{2})-(?P<minute>\d{2})-(?P<second>\d{2})'
        r'(?:-(?P<microsecond>\d{1,6}))?'
        r'(?P<offset>Z|[+-]\d{2}-\d{2})?'
    )
    for attachment in attachments:
        match = timestamp_pattern.search(Path(attachment.get('name') or '').stem)
        if not match:
            continue
        offset = match.group('offset') or ''
        if offset and offset != 'Z':
            offset = offset[:3] + ':' + offset[4:]
        timestamp = (
            f"{match.group('date')}T{match.group('hour')}:"
            f"{match.group('minute')}:{match.group('second')}"
        )
        if match.group('microsecond'):
            timestamp += '.' + match.group('microsecond')
        return local_timestamp_label(timestamp + offset)
    return ''


def violation_vehicle_label(row):
    violation = str(row.get('violation_type') or '').casefold()
    vehicle_type = str(
        row.get('vehicle_type') or row.get('vehicle_class') or ''
    ).strip().casefold().replace('-', '_').replace(' ', '_')
    if ('jaywalk' in violation or 'pedestrian' in violation
            or vehicle_type in ('person', 'pedestrian', 'none_vehicle')):
        return 'Non-vehicle (Person)'
    if vehicle_type in (
        'emergency_vehicle', 'ambulance', 'fire_truck', 'police_vehicle',
        'police_car',
    ):
        return 'Emergency vehicle'
    if vehicle_type:
        return vehicle_type.replace('_', ' ').title()
    return 'Unknown vehicle'


def button(text, callback, layout):
    widget = QPushButton(text)
    widget.clicked.connect(callback)
    layout.addWidget(widget)
    return widget


class EvidenceImage(QWidget):
    """Scale evidence to a large, responsive preview without distorting it."""
    def __init__(self, pixmap):
        super().__init__()
        self.original = pixmap
        self.setMinimumSize(160, 140)

    def sizeHint(self):
        return QSize(680, 400)

    def image_rect(self):
        if self.original.isNull() or self.width() <= 0 or self.height() <= 0:
            return QRectF()
        size = self.original.size().scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatio
        )
        return QRectF((self.width()-size.width())/2, (self.height()-size.height())/2,
                      size.width(), size.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        if not self.original.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.setClipRect(self.rect())
            painter.drawPixmap(self.image_rect(), self.original, QRectF(self.original.rect()))


class EvidenceAttachmentViewer(QTabWidget):
    """Preview image and PDF report evidence in one consistent viewer."""
    def __init__(self, attachments, parent=None):
        super().__init__(parent)
        self.attachments = attachments
        self.documents = []
        self.buffers = []
        for attachment in attachments:
            name = attachment.get('name') or 'Attachment'
            if attachment.get('error'):
                page = QLabel(attachment['error'])
                page.setAlignment(Qt.AlignmentFlag.AlignCenter)
            elif attachment.get('mime', '').startswith('image/'):
                pixmap = QPixmap()
                if pixmap.loadFromData(attachment['payload']):
                    page = EvidenceImage(pixmap)
                else:
                    page = QLabel(f'Could not preview image: {name}')
                    page.setAlignment(Qt.AlignmentFlag.AlignCenter)
            elif attachment.get('mime') == 'application/pdf':
                document = QPdfDocument(self)
                buffer = QBuffer(self)
                buffer.setData(QByteArray(attachment['payload']))
                if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
                    page = QLabel(f'Could not open PDF: {name}')
                    page.setAlignment(Qt.AlignmentFlag.AlignCenter)
                else:
                    document.load(buffer)
                    if document.status() == QPdfDocument.Status.Ready:
                        page = QPdfView()
                        page.setDocument(document)
                        page.setZoomMode(QPdfView.ZoomMode.FitInView)
                        page.setPageMode(QPdfView.PageMode.MultiPage)
                        self.documents.append(document)
                        self.buffers.append(buffer)
                    else:
                        page = QLabel(f'Could not render PDF: {name}')
                        page.setAlignment(Qt.AlignmentFlag.AlignCenter)
            else:
                page = QLabel(f'Unsupported attachment type: {name}')
                page.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.addTab(page, name)

    def current_attachment(self):
        index = self.currentIndex()
        return self.attachments[index] if 0 <= index < len(self.attachments) else None


class ReportDetailsText(QTextEdit):
    """Scale embedded report photos to the available window width."""
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)

    def setHtml(self, content):
        super().setHtml(content)
        self._resize_images()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_images()

    def _resize_images(self):
        document = self.document()
        width = max(1, self.viewport().width() - 2 * document.documentMargin() - 4)
        block = document.begin()
        while block.isValid():
            fragment_iterator = block.begin()
            while not fragment_iterator.atEnd():
                fragment = fragment_iterator.fragment()
                if fragment.isValid() and fragment.charFormat().isImageFormat():
                    image_format = fragment.charFormat().toImageFormat()
                    image = document.resource(QTextDocument.ResourceType.ImageResource,
                                              QUrl(image_format.name()))
                    if image is not None and not image.isNull() and image.width() > 0:
                        image_format.setWidth(width)
                        image_format.setHeight(width * image.height() / image.width())
                        cursor = QTextCursor(document)
                        cursor.setPosition(fragment.position())
                        cursor.setPosition(fragment.position() + fragment.length(),
                                           QTextCursor.MoveMode.KeepAnchor)
                        cursor.setCharFormat(image_format)
                fragment_iterator += 1
            block = block.next()


class ReportImages(QWidget):
    """Optional image and PDF attachments stored with the report."""
    def __init__(self):
        super().__init__()
        self.images = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.summary = QLabel('No attachments · Up to 5 files, 5 MB each')
        self.summary.setObjectName('hint')
        layout.addWidget(self.summary)
        self.list = QListWidget()
        self.list.setIconSize(QSize(56, 42))
        self.list.setFixedHeight(100)
        self.list.hide()
        layout.addWidget(self.list)
        actions = QHBoxLayout()
        self.upload = button('Add images/PDFs…', self.choose, actions)
        self.remove_button = button('Remove selected', self.remove, actions)
        self.remove_button.setEnabled(False)
        self.list.currentRowChanged.connect(lambda row: self.remove_button.setEnabled(row >= 0))
        actions.addStretch()
        layout.addLayout(actions)

    def refresh(self):
        count = len(self.images)
        self.summary.setText(f'{count} of 5 attachments · PNG, JPG, WebP or PDF · 5 MB each'
                             if count else 'No attachments · PNG, JPG, WebP or PDF · 5 MB each')
        self.list.setVisible(count > 0)
        self.upload.setEnabled(count < 5)
        self.remove_button.setEnabled(self.list.currentRow() >= 0)

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            'Upload report attachments',
            '',
            'Images and PDFs (*.png *.PNG *.jpg *.JPG *.jpeg *.JPEG *.jfif *.JFIF *.webp *.WEBP *.pdf *.PDF);;All files (*)',
        )
        for filename in paths:
            if len(self.images) >= 5:
                QMessageBox.warning(self, 'Attachment limit', 'You can attach up to 5 files.')
                break
            try:
                path = Path(filename)
                if path.stat().st_size > 5 * 1024 * 1024:
                    raise ValueError('Each attachment must be 5 MB or smaller.')
                raw = path.read_bytes()
                if len(raw) > 5 * 1024 * 1024:
                    raise ValueError('Each attachment must be 5 MB or smaller.')
                if path.suffix.lower() == '.pdf':
                    if not raw.startswith(b'%PDF-'):
                        raise ValueError('This file is not a valid PDF.')
                    source = 'data:application/pdf;base64,' + base64.b64encode(raw).decode('ascii')
                    self.images.append({'name': path.name, 'data': source})
                    self.list.addItem(QListWidgetItem(path.name))
                    continue
                # Decode JPEGs independently of Qt image plugins, including
                # CMYK camera exports, and honor phone-photo orientation.
                with Image.open(BytesIO(raw)) as image:
                    if image.width * image.height > 40000000:
                        raise ValueError('Choose an image with at most 40 megapixels.')
                    image = ImageOps.exif_transpose(image)
                    image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
                    normalized = BytesIO()
                    image.convert('RGB').save(normalized, format='JPEG', quality=85)
                jpeg = normalized.getvalue()
                pixmap = QPixmap()
                # PNG preview also works in environments without Qt's JPEG plugin.
                preview = BytesIO()
                image.convert('RGB').save(preview, format='PNG')
                if not pixmap.loadFromData(preview.getvalue(), 'PNG'):
                    raise ValueError('This image could not be previewed.')
                source = 'data:image/jpeg;base64,' + base64.b64encode(jpeg).decode('ascii')
                self.images.append({'name': path.name, 'data': source})
                item = QListWidgetItem(path.name)
                from PySide6.QtGui import QIcon
                item.setIcon(QIcon(pixmap))
                self.list.addItem(item)
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                QMessageBox.warning(self, 'Cannot attach file', str(error))
        self.refresh()

    def remove(self):
        index = self.list.currentRow()
        if index >= 0:
            self.list.takeItem(index)
            self.images.pop(index)
        self.refresh()


class NewIssueDialog(QDialog):
    """Focused report composer with inline validation and optional evidence."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('New issue report')
        self.setObjectName('issueComposer')
        self.setMinimumWidth(560)
        self.resize(620, 680)
        self.setStyleSheet('''
            QDialog#issueComposer { background: #101925; color: #e6edf5; }
            QDialog#issueComposer QLabel { background: transparent; color: #e6edf5; font-size: 12px; }
            QDialog#issueComposer QLabel#heading { font-size: 24px; font-weight: 700; }
            QDialog#issueComposer QLabel#hint { color: #98aabd; font-size: 12px; }
            QDialog#issueComposer QLabel#fieldLabel { font-weight: 600; }
            QDialog#issueComposer QLabel#error { color: #ff9a9a; }
            QDialog#issueComposer QLineEdit, QDialog#issueComposer QTextEdit,
            QDialog#issueComposer QComboBox, QDialog#issueComposer QListWidget {
                background: #172435; color: #eef4fc; border: 1px solid #34485e;
                border-radius: 7px; padding: 10px; font-size: 13px;
                selection-background-color: #275c85;
            }
            QDialog#issueComposer QLineEdit:focus, QDialog#issueComposer QTextEdit:focus,
            QDialog#issueComposer QComboBox:focus { border: 1px solid #65b8ff; }
            QDialog#issueComposer QPushButton { background: #203247; color: #e6edf5;
                border: 1px solid #3b526b; border-radius: 7px; padding: 10px 16px; }
            QDialog#issueComposer QPushButton:hover { background: #2b435d; }
            QDialog#issueComposer QPushButton:disabled { color: #6e8197; border-color: #293a4c; }
            QDialog#issueComposer QPushButton#submit { background: #287cbb;
                border-color: #4698d3; color: white; font-weight: 600; }
            QDialog#issueComposer QPushButton#submit:hover { background: #3292d5; }
        ''')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(10)
        heading = QLabel('Report an issue')
        heading.setObjectName('heading')
        layout.addWidget(heading)
        subtitle = QLabel('Describe the problem so your team can review and resolve it.')
        subtitle.setObjectName('hint')
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
        layout.addSpacing(12)

        def label(text):
            widget = QLabel(text)
            widget.setObjectName('fieldLabel')
            layout.addWidget(widget)
            return widget

        title_label = label('Issue title')
        self.title_input = QLineEdit()
        title_label.setBuddy(self.title_input)
        layout.addWidget(self.title_input)
        description_label = label('Description')
        self.description = QTextEdit()
        self.description.setAcceptRichText(False)
        self.description.setMinimumHeight(140)
        description_label.setBuddy(self.description)
        layout.addWidget(self.description, 1)
        priority_label = label('Priority')
        self.priority = QComboBox()
        self.priority.addItems(['Low', 'Medium', 'High', 'Critical'])
        priority_label.setBuddy(self.priority)
        layout.addWidget(self.priority)
        self.priority_hint = QLabel()
        self.priority_hint.setObjectName('hint')
        self.priority_hint.setWordWrap(True)
        layout.addWidget(self.priority_hint)
        hints = ['Minor issue with little impact on daily operations.',
                 'Affects normal work, but a workaround is available.',
                 'Significant disruption that needs prompt attention.',
                 'Operations are blocked and immediate attention is needed.']
        self.priority.currentIndexChanged.connect(lambda index: self.priority_hint.setText(hints[index]))
        self.priority_hint.setText(hints[0])
        layout.addSpacing(6)
        label('Supporting files · Optional')
        self.attachments = ReportImages()
        layout.addWidget(self.attachments)
        self.error = QLabel('')
        self.error.setObjectName('error')
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch()
        button('Cancel', self.reject, actions)
        submit = button('Create report', self.submit, actions)
        submit.setObjectName('submit')
        submit.setDefault(True)
        layout.addLayout(actions)
        self.title_input.setFocus()

    def submit(self):
        if not self.title_input.text().strip():
            self.error.setText('Enter an issue title before creating the report.')
            self.title_input.setFocus()
        elif not self.description.toPlainText().strip():
            self.error.setText('Add a description so your team can investigate the issue.')
            self.description.setFocus()
        else:
            self.accept()

    def report_data(self):
        return dict(title=self.title_input.text().strip(),
                    description=self.description.toPlainText().strip(),
                    priority=self.priority.currentText(), images=list(self.attachments.images))


def form(parent, title, fields, allow_images=False):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(460)
    layout = QFormLayout(dialog)
    inputs = {}
    for key, label, value in fields:
        if isinstance(value, list):
            control = QComboBox()
            control.addItems(value)
        elif key == 'description':
            control = QTextEdit(str(value))
        else:
            control = QLineEdit(str(value))
            if 'password' in key:
                control.setEchoMode(QLineEdit.EchoMode.Password)
        inputs[key] = control
        layout.addRow(label, control)
    attachments = ReportImages() if allow_images else None
    if attachments is not None:
        layout.addRow('Attachments', attachments)
    actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    actions.accepted.connect(dialog.accept)
    actions.rejected.connect(dialog.reject)
    layout.addRow(actions)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    result = {key: value.currentText() if isinstance(value, QComboBox) else
            value.toPlainText().strip() if isinstance(value, QTextEdit) else
            value.text() if 'password' in key else value.text().strip() for key, value in inputs.items()}
    if attachments is not None:
        result['images'] = attachments.images
    return result


class TablePage(QWidget):
    def __init__(self, title, columns, runner):
        super().__init__()
        self.runner, self.columns, self.rows = runner, columns, []
        self.busy = False
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(28, 24, 28, 24)
        heading = QLabel(title)
        heading.setObjectName('title')
        self.layout.addWidget(heading)
        self.actions = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search records…')
        self.search.textChanged.connect(self.filter_rows)
        self.actions.addWidget(self.search, 1)
        button('Refresh', self.reload, self.actions)
        button('Export CSV', self.export_csv, self.actions)
        self.layout.addLayout(self.actions)
        self.table = QTableWidget(0, len(columns))
        self.table.setHorizontalHeaderLabels([label for _, label in columns])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.layout.addWidget(self.table, 1)
        self.status = QLabel('Ready')
        self.status.setWordWrap(True)
        self.layout.addWidget(self.status)

    def run(self, function, callback):
        if self.busy:
            return
        self.busy = True
        if hasattr(self, 'update_actions'):
            self.update_actions()
        self.status.setText('Working…')
        def complete(result, error):
            from shiboken6 import isValid
            if not isValid(self):
                return
            self.busy = False
            try:
                if error:
                    self.status.setText('Operation failed: ' + error)
                else:
                    callback(result)
            finally:
                if isValid(self) and hasattr(self, 'update_actions'):
                    self.update_actions()
        self.runner.submit(function, complete)

    def display(self, rows):
        self.rows = rows or []
        self.filter_rows()
        self.status.setText(f'{len(self.rows)} records')

    def filter_rows(self):
        query = self.search.text().lower()
        self.visible_rows = [row for row in self.rows if self.include_row(row) and
                            query in ' '.join(str(self.display_value(row, k)) for k, _ in self.columns).lower()]
        self.table.setRowCount(len(self.visible_rows))
        for i, row in enumerate(self.visible_rows):
            for j, (key, _) in enumerate(self.columns):
                self.table.setItem(i, j, QTableWidgetItem(str(self.display_value(row, key))))

    def include_row(self, row):
        return True

    def display_value(self, row, key):
        return row.get(key, '')

    def selected(self):
        index = self.table.currentRow()
        if index < 0:
            QMessageBox.information(self, 'Select a record', 'Select a row first.')
            return None
        return self.visible_rows[index]

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Export CSV', 'optiflow-report.csv', 'CSV (*.csv)')
        if path:
            try:
                with open(path, 'w', newline='', encoding='utf-8-sig') as stream:
                    writer = csv.writer(stream)
                    writer.writerow([label for _, label in self.columns])
                    for row in self.visible_rows:
                        values = [str(self.display_value(row, key)) for key, _ in self.columns]
                        writer.writerow(["'"+v if v.startswith(('=', '+', '-', '@')) else v for v in values])
                self.status.setText('Exported ' + path)
            except OSError as error:
                QMessageBox.warning(self, 'Export failed', str(error))


class RecordsPage(TablePage):
    def __init__(self, kind, db, controller, user, runner):
        self.kind, self.db, self.controller, self.user = kind, db, controller, user
        columns = {'issues': [('title', 'Title'), ('priority', 'Priority'), ('status', 'Status'), ('author_name', 'Author'), ('created_at', 'Created (local)')],
                   'incidents': [('timestamp', 'Time'), ('lane', 'Lane'), ('severity', 'Severity'), ('description', 'Description')],
                   'violations': [('timestamp', 'Time'), ('lane', 'Lane'), ('violation_type', 'Violation'), ('vehicle_id', 'Vehicle')]}
        super().__init__({'issues': 'Issue Reports', 'incidents': 'Incident History', 'violations': 'Violation Logs'}[kind], columns[kind], runner)
        button('View details', self.details, self.actions)
        self.table.cellDoubleClicked.connect(lambda row, col: self.details())
        if kind == 'issues':
            button('New report', self.create_report, self.actions)
        elif kind != 'incidents' and user.get('role') == 'admin':
            button('Clear records', self.clear_records, self.actions)

    def filter_rows(self):
        super().filter_rows()
        if self.kind != 'issues':
            return
        colors = {
            'low': ('#0b2f24', '#14c997'),
            'medium': ('#33290f', '#ffbf00'),
            'high': ('#351414', '#ff4d57'),
            'critical': ('#431219', '#ff6670'),
        }
        for row_index, row in enumerate(self.visible_rows):
            background, foreground = colors.get(
                str(row.get('priority', '')).strip().lower(), ('#172337', '#e6edf5'))
            for column in range(self.table.columnCount()):
                item = self.table.item(row_index, column)
                item.setBackground(QColor(background))
                item.setForeground(QColor(foreground))

    def display_value(self, row, key):
        value = row.get(key, '')
        if key == 'timestamp' and self.kind in ('incidents', 'violations'):
            return local_timestamp_label(value)
        if self.kind != 'violations':
            if self.kind == 'issues' and key == 'created_at':
                return local_timestamp_label(value)
            return value
        if key == 'lane':
            return lane_display_name(value)
        if key == 'vehicle_id':
            return violation_vehicle_label(row)
        return value

    def refresh_local(self):
        """Show newly saved events without waiting for a network request."""
        if self.kind not in ('incidents', 'violations'):
            return
        loader, identity = ((self.controller.accidents.get_incidents, 'accident_id')
                            if self.kind == 'incidents' else (self.controller.violations.get_logs, 'violation_id'))
        merged = {}
        local_rows = loader(include_database=False)
        uploaded_ids = {row['_local_id'] for row in local_rows
                        if row.get('_local_id') and row.get(identity) != row['_local_id']}
        cached_rows = [row for row in self.rows if row.get(identity) not in uploaded_ids]
        for row in local_rows + cached_rows:
            key = row.get(identity) or (row.get('timestamp'), row.get('lane'), row.get('violation_type'))
            merged[key] = row
        self.display(sorted(merged.values(), key=lambda row: row.get('timestamp') or row.get('created_at') or '', reverse=True))

    def reload(self):
        loader = {'issues': self.db.get_all_reports, 'incidents': self.controller.accidents.get_incidents,
                  'violations': self.controller.violations.get_logs}[self.kind]
        def loaded(rows):
            if self.kind == 'incidents':
                # The DB severity enum has no "unassessed" value. Do not present
                # its compatibility value as an AI assessment of crash severity.
                rows = [dict(row, severity='Needs review')
                        if str(row.get('description', '')).startswith('Possible collision - review required.')
                        else row for row in (rows or [])]
            self.display(rows)
            if not self.db.is_connected():
                self.status.setText('Database unavailable. Showing available local records.')
        self.run(loader, loaded)

    def create_report(self):
        dialog = NewIssueDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        data = dialog.report_data()
        self.run(lambda: self.db.create_report(**data, author_id=self.user.get('user_id'),
                 author_name=self.user.get('username', 'User')), self._saved)

    def _saved(self, success):
        if success:
            self.reload()
        else:
            error = getattr(self.db, 'last_report_error', '') if self.kind == 'issues' else ''
            self.status.setText('Save failed. ' + (error or 'Check the database connection and permissions.'))

    def clear_records(self):
        if self.user.get('role') != 'admin':
            return
        if QMessageBox.question(self, 'Clear records', 'Permanently remove these records and their local screenshots?') != QMessageBox.StandardButton.Yes:
            return
        operation = self.controller.accidents.clear_incidents if self.kind == 'incidents' else self.controller.violations.clear_logs
        self.run(operation, self._saved)

    def details(self):
        row = self.selected()
        if row is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle('Record details')
        dialog.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        dialog.setMinimumSize(780, 560)
        dialog.resize(1100, 720)
        layout = QVBoxLayout(dialog)
        attachments = self._record_attachments(row)
        document = self.record_document(row, attachments)
        text = ReportDetailsText()
        text.setHtml(document)
        viewer = None
        if attachments:
            splitter = QSplitter(Qt.Orientation.Vertical)
            splitter.setChildrenCollapsible(False)
            splitter.addWidget(text)
            viewer = EvidenceAttachmentViewer(attachments)
            splitter.addWidget(viewer)
            text.setMinimumHeight(120)
            text.setMaximumHeight(180)
            viewer.setMinimumSize(360, 280)
            splitter.setStretchFactor(0, 0)
            splitter.setStretchFactor(1, 1)
            splitter.setSizes([180, 620])
            layout.addWidget(splitter, 1)
        else:
            layout.addWidget(text, 1)
        actions = QHBoxLayout()
        def export_pdf():
            default_name = self._record_filename(self.kind, row, '.pdf')
            path, _ = QFileDialog.getSaveFileName(dialog, 'Save PDF', default_name, 'PDF (*.pdf)')
            if path:
                printer = QPrinter(QPrinter.PrinterMode.HighResolution)
                printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                printer.setOutputFileName(path)
                try:
                    self._export_pdf(printer, document, attachments)
                except (ValueError, RuntimeError) as error:
                    QMessageBox.warning(dialog, 'Export failed', str(error))
        button('Export PDF', export_pdf, actions)
        if viewer is not None:
            download = button(
                'Download image',
                lambda: self._download_attachment(dialog, viewer.current_attachment(), row),
                actions,
            )

            def update_download_button(index):
                attachment = viewer.attachments[index] if 0 <= index < len(viewer.attachments) else None
                can_download = bool(attachment and 'payload' in attachment)
                download.setEnabled(can_download)
                download.setText(
                    'Download PDF'
                    if attachment and attachment.get('mime') == 'application/pdf'
                    else 'Download image'
                )

            viewer.currentChanged.connect(update_download_button)
            update_download_button(viewer.currentIndex())
        button('Close', dialog.accept, actions)
        layout.addLayout(actions)
        dialog.showMaximized()
        dialog.exec()

    @staticmethod
    def _build_export_document(record_html, attachments):
        document = QTextDocument()
        base_font_size = document.defaultFont().pointSizeF()
        text_increase = 3
        body_font_size = base_font_size + text_increase
        default_font = document.defaultFont()
        default_font.setPointSizeF(body_font_size)
        document.setDefaultFont(default_font)
        document.setDocumentMargin(16)
        record_html = (
            record_html
            .replace(
                '<h1>',
                f'<p style="font-size: {base_font_size * 2 + text_increase:g}pt; font-weight: bold;">',
            )
            .replace('</h1>', '</p>')
            .replace(
                '<h2>',
                f'<p style="font-size: {base_font_size * 1.5 + text_increase:g}pt; font-weight: bold;">',
            )
            .replace('</h2>', '</p>')
        )
        document.setHtml(
            '<html><body style="color: #111111; background-color: #ffffff;">'
            + record_html + RecordsPage._attachment_export_html(attachments)
            + '</body></html>'
        )
        return document

    @staticmethod
    def _export_pdf(printer, record_html, attachments):
        image_attachments = [
            item for item in attachments if item.get('mime', '').startswith('image/')
        ]
        if not image_attachments:
            RecordsPage._build_export_document(record_html, attachments).print_(printer)
            return

        try:
            with Image.open(BytesIO(image_attachments[0]['payload'])) as image:
                orientation = (
                    QPageLayout.Orientation.Landscape
                    if image.width >= image.height
                    else QPageLayout.Orientation.Portrait
                )
        except (OSError, Image.DecompressionBombError) as error:
            raise ValueError(f'Could not read the evidence image: {error}') from error

        printer.setPageOrientation(orientation)
        printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Point)
        page = printer.pageLayout().paintRect(QPageLayout.Unit.Point)
        page_width = page.width() * 96 / 72
        page_height = page.height() * 96 / 72
        image_size = (
            max(1, round(page.width() * 150 / 72)),
            max(1, round(page.height() * 150 / 72)),
        )
        painter = QPainter(printer)
        if not painter.isActive():
            raise RuntimeError('Could not start writing the PDF.')
        try:
            for index, attachment in enumerate(image_attachments):
                try:
                    with Image.open(BytesIO(attachment['payload'])) as image:
                        image = ImageOps.exif_transpose(image).convert('RGB')
                        image = ImageOps.fit(
                            image,
                            image_size,
                            method=Image.Resampling.LANCZOS,
                        )
                        image_data = BytesIO()
                        image.save(image_data, format='JPEG', quality=92)
                except (OSError, Image.DecompressionBombError) as error:
                    name = attachment.get('name') or 'evidence image'
                    raise ValueError(f'Could not prepare {name}: {error}') from error
                if index and not printer.newPage():
                    raise RuntimeError('Could not start the next evidence page.')
                evidence = QImage.fromData(image_data.getvalue())
                if evidence.isNull():
                    raise ValueError(f'Could not render {attachment.get("name") or "evidence image"}.')
                painter.drawImage(QRectF(0, 0, printer.width(), printer.height()), evidence)

            if not printer.newPage():
                raise RuntimeError('Could not start the record details page.')
            details = RecordsPage._build_export_document(
                record_html,
                [item for item in attachments if not item.get('mime', '').startswith('image/')],
            )
            details.setPageSize(QSizeF(page_width, page_height))
            scale = printer.resolution() / 96
            for page_index in range(details.pageCount()):
                if page_index and not printer.newPage():
                    raise RuntimeError('Could not start the next record details page.')
                painter.save()
                painter.fillRect(
                    QRectF(0, 0, printer.width(), printer.height()),
                    QColor('#ffffff'),
                )
                painter.scale(scale, scale)
                painter.translate(0, -page_index * page_height)
                details.drawContents(
                    painter,
                    QRectF(0, page_index * page_height, page_width, page_height),
                )
                painter.restore()
        finally:
            painter.end()

    @staticmethod
    def _record_attachments(row):
        attachments = []
        seen = set()

        def append(name, mime, payload):
            fingerprint = hashlib.sha256(payload).digest()
            if fingerprint in seen:
                return
            seen.add(fingerprint)
            attachments.append({
                'name': name,
                'mime': mime,
                'payload': payload,
            })

        for item in row.get('attachments') or row.get('images') or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get('name') or 'Attachment')
            data = item.get('data')
            if not isinstance(data, str):
                continue
            header, separator, encoded = data.partition(',')
            if not separator or not header.startswith('data:') or ';base64' not in header:
                attachments.append({'name': name, 'error': f'Cannot read attachment: {name}'})
                continue
            mime = header[5:].split(';', 1)[0].lower()
            if mime != 'application/pdf' and not mime.startswith('image/'):
                attachments.append({'name': name, 'error': f'Unsupported attachment type: {name}'})
                continue
            try:
                append(name, mime, base64.b64decode(encoded, validate=True))
            except (ValueError, binascii.Error):
                attachments.append({'name': name, 'error': f'Cannot read attachment: {name}'})

        source = row.get('image_url')
        if source:
            source = str(source)
            if source.startswith('data:'):
                header, separator, encoded = source.partition(',')
                try:
                    mime = header[5:].split(';', 1)[0].lower()
                    if not separator or ';base64' not in header:
                        raise ValueError('Invalid data URL')
                    append('Evidence image', mime, base64.b64decode(encoded, validate=True))
                except (ValueError, binascii.Error):
                    attachments.append({'name': 'Evidence image', 'error': 'Cannot read evidence image.'})
            else:
                path = Path(QUrl(source).toLocalFile()) if source.startswith('file:') else Path(source)
                if not path.is_file():
                    path = Path(__file__).resolve().parents[2] / path
                if path.is_file():
                    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
                    try:
                        append(path.name, mime, path.read_bytes())
                    except OSError:
                        attachments.append({'name': path.name, 'error': f'Cannot read attachment: {path.name}'})
                else:
                    attachments.append({
                        'name': path.name or 'Evidence image',
                        'error': 'Evidence file is not available on this computer.',
                    })
        return attachments

    @staticmethod
    def _attachment_export_html(attachments):
        if not attachments:
            return ''
        content = []
        for attachment in attachments:
            name = html.escape(attachment.get('name') or 'Attachment')
            if attachment.get('error'):
                content.append(
                    '<div style="page-break-before: always;">'
                    f'<h1>Evidence</h1><p>{name}: {html.escape(attachment["error"])}</p></div>'
                )
                continue
            mime = attachment['mime']
            if mime.startswith('image/'):
                data = base64.b64encode(attachment['payload']).decode('ascii')
                source = f'data:{mime};base64,{data}'
                content.append(
                    '<div style="page-break-before: always;">'
                    f'<h1>Evidence</h1><p>{name}</p>'
                    f'<img src="{html.escape(source, quote=True)}" width="700"></div>'
                )
            elif mime == 'application/pdf':
                content.append(
                    '<div style="page-break-before: always;">'
                    f'<h1>Evidence</h1><p>PDF attachment: {name}</p></div>'
                )
            else:
                content.append(
                    '<div style="page-break-before: always;">'
                    f'<h1>Evidence</h1><p>Attachment: {name}</p></div>'
                )
        return ''.join(content)

    @staticmethod
    def _download_category(kind, row):
        if kind == 'incidents':
            return 'accident'
        if kind == 'violations':
            violation = str(row.get('violation_type') or 'violation')
            slug = '_'.join(
                ''.join(char.lower() if char.isalnum() else ' ' for char in violation).split()
            )
            return slug or 'violation'

        record_text = ' '.join(
            str(row.get(key) or '')
            for key in ('category', 'issue_type', 'report_type', 'title', 'description', 'violation_type')
        ).casefold()
        if 'jaywalk' in record_text:
            return 'jaywalking'
        if any(term in record_text for term in ('accident', 'collision', 'crash')):
            return 'accident'
        if 'violation' in record_text:
            return 'violation'
        title = str(row.get('title') or 'issue_report')
        slug = '_'.join(
            ''.join(char.lower() if char.isalnum() else ' ' for char in title).split()
        )
        return slug or 'issue_report'

    @staticmethod
    def _download_timestamp(row):
        value = row.get('timestamp') or row.get('created_at') or row.get('detected_at')
        if value:
            try:
                instant = (
                    value if isinstance(value, datetime)
                    else datetime.fromisoformat(
                        str(value).strip().replace('Z', '+00:00')
                    )
                )
                if instant.tzinfo is None:
                    instant = instant.replace(tzinfo=timezone.utc)
                return instant.astimezone().strftime('%Y-%m-%d_%H-%M-%S')
            except ValueError:
                value = str(value)
        else:
            value = datetime.now().astimezone().strftime('%Y-%m-%d_%H-%M-%S')
        return ''.join(
            char if char.isalnum() or char in '-_+' else '-'
            for char in value
        ).strip('-') or 'unknown-date'

    @classmethod
    def _record_filename(cls, kind, row, extension):
        return (
            f'{cls._download_category(kind, row)}_'
            f'{cls._download_timestamp(row)}{extension}'
        )

    def _download_attachment(self, parent, attachment, row=None):
        if not attachment or 'payload' not in attachment:
            return
        row = row or {}
        mime = attachment.get('mime', '')
        default_extension = mimetypes.guess_extension(mime) or ''
        extension = Path(attachment.get('name') or '').suffix or default_extension
        name = self._record_filename(self.kind, row, extension)
        file_filter = (
            'PDF files (*.pdf);;All files (*)'
            if mime == 'application/pdf'
            else 'Image files (*.png *.jpg *.jpeg *.webp);;All files (*)'
        )
        path, _ = QFileDialog.getSaveFileName(parent, 'Download attachment', name, file_filter)
        if not path:
            return
        if not Path(path).suffix and default_extension:
            path += default_extension
        try:
            Path(path).write_bytes(attachment['payload'])
            self.status.setText(f'Downloaded attachment: {path}')
        except OSError as error:
            QMessageBox.warning(parent, 'Download failed', str(error))

    def record_document(self, row, attachments=None):
        attachments = attachments if attachments is not None else self._record_attachments(row)
        fields = []
        for key, value in row.items():
            if key in (
                'image_url', 'images', 'attachments', 'pdf_attachment',
                'confidence', 'model_confidence', 'accident_confidence',
                'detection_confidence', 'vehicle_type', 'vehicle_class',
            ):
                continue
            if self.kind == 'violations' and (
                key.startswith('_')
                or key in ('status', 'local_id', 'violation_id', 'storage')
            ):
                continue
            label = (
                'Vehicle' if self.kind == 'violations' and key == 'vehicle_id'
                else 'Created At (local)' if self.kind == 'issues' and key == 'created_at'
                else 'Detected (local)' if key == 'timestamp' and self.kind == 'incidents'
                else 'Time' if key == 'timestamp' and self.kind == 'violations'
                else str(key).replace('_', ' ').title()
            )
            value = self.display_value(row, key)
            fields.append(
                f'<p><b>{html.escape(label)}:</b> {html.escape(str(value))}</p>'
            )
        pdf_attachment = has_pdf_attachment(attachments)
        if not (self.kind == 'issues' and pdf_attachment):
            detection = model_detection_summary(row, attachments)
            if detection:
                fields.append(f'<p><b>Model detection:</b> {html.escape(detection)}</p>')
        if not pdf_attachment:
            fields.append(
                f'<p><b>Attachment type:</b> {html.escape(attachment_type_label(attachments))}</p>'
            )
        capture_time = attachment_capture_time(attachments)
        if capture_time:
            fields.append(
                f'<p><b>Evidence captured (local):</b> {html.escape(capture_time)}</p>'
            )
        return '<h1>Optiflow — Record details</h1>' + ''.join(fields)


class TrafficBarChart(QWidget):
    def __init__(self):
        super().__init__()
        self.counts = [0]*4
        self.setMinimumHeight(260)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#172337'))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        plot = self.rect().adjusted(48, 18, -14, -34)
        maximum = max(5, int(math.ceil(max(self.counts, default=0) / 5) * 5))
        painter.setFont(self.font())
        for step in range(6):
            value = maximum * step / 5
            y = plot.bottom() - plot.height() * step / 5
            painter.setPen(QPen(QColor('#29374c'), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor('#71839b'))
            painter.drawText(QRectF(0, y-9, 40, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             str(round(value)))
        colors = ('#12a8e0', '#3987ff', '#10b981', '#f59e0b')
        cell_width = plot.width() / 4
        bar_width = min(54, cell_width * .56)
        names = ('North', 'South', 'East', 'West')
        for index, count in enumerate(self.counts):
            x = plot.left() + cell_width * (index + .5)
            height = plot.height() * count / maximum
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colors[index]))
            painter.drawRect(QRectF(x-bar_width/2, plot.bottom()-height, bar_width, height))
            painter.setPen(QColor('#dce6f3'))
            painter.drawText(QRectF(x-cell_width/2, plot.bottom()-height-23, cell_width, 20),
                             Qt.AlignmentFlag.AlignCenter, str(count))
            painter.setPen(QColor('#8294aa'))
            painter.drawText(QRectF(x-cell_width/2, plot.bottom()+7, cell_width, 22),
                             Qt.AlignmentFlag.AlignCenter, names[index])


class TrafficHistoryChart(QWidget):
    WINDOW_SECONDS = 24 * 60 * 60

    def __init__(self):
        super().__init__()
        self.samples = []
        self.now = time.time()
        self.setMinimumHeight(260)

    def set_samples(self, samples, now):
        self.samples, self.now = samples, now
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#172337'))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        plot = self.rect().adjusted(52, 18, -16, -36)
        visible = [sample for sample in self.samples
                   if self.now - self.WINDOW_SECONDS <= sample['timestamp'] <= self.now]
        maximum = max(5, int(math.ceil(max((sample['load'] for sample in visible), default=0) / 5) * 5))
        for step in range(6):
            value = maximum * step / 5
            y = plot.bottom() - plot.height() * step / 5
            painter.setPen(QPen(QColor('#29374c'), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor('#71839b'))
            painter.drawText(QRectF(0, y-9, 44, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             str(round(value)))
        for step in range(5):
            x = plot.left() + plot.width() * step / 4
            painter.setPen(QPen(QColor('#202d41'), 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            label = 'Now' if step == 4 else (datetime.fromtimestamp(
                self.now - self.WINDOW_SECONDS + self.WINDOW_SECONDS * step / 4
            ).strftime('%I %p').lstrip('0'))
            painter.setPen(QColor('#8294aa'))
            painter.drawText(QRectF(x-36, plot.bottom()+8, 72, 20),
                             Qt.AlignmentFlag.AlignCenter, label)
        if not visible:
            painter.setPen(QColor('#8294aa'))
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter, 'Traffic history will appear as live data is collected.')
            return
        points = []
        for sample in visible:
            fraction = (sample['timestamp'] - (self.now - self.WINDOW_SECONDS)) / self.WINDOW_SECONDS
            x = plot.left() + plot.width() * fraction
            y = plot.bottom() - plot.height() * sample['load'] / maximum
            points.append(QPointF(x, y))
        painter.setPen(QPen(QColor('#3987ff'), 3))
        for first, second in zip(points, points[1:]):
            painter.drawLine(first, second)
        painter.setBrush(QColor('#3987ff'))
        painter.setPen(Qt.PenStyle.NoPen)
        for point in points:
            painter.drawEllipse(point, 2.5, 2.5)


class TrafficMetricCard(QFrame):
    def __init__(self, title, color):
        super().__init__()
        self.setStyleSheet('QFrame { background: #172337; border: 1px solid #293a52; border-radius: 12px; }')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 12, 17, 12)
        caption = QLabel(title)
        caption.setStyleSheet('background: transparent; color: #8193aa; font-weight: 600;')
        layout.addWidget(caption)
        self.value = QLabel('—')
        self.value.setStyleSheet(f'background: transparent; font-size: 25px; font-weight: 700; color: {color};')
        layout.addWidget(self.value)
        self.setMinimumHeight(92)


class TrafficChartPanel(QFrame):
    def __init__(self, title, chart):
        super().__init__()
        self.setStyleSheet('QFrame { background: #172337; border: 1px solid #293a52; border-radius: 12px; }')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        heading = QLabel(title)
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.setStyleSheet('font-size: 14px; font-weight: 700; background: transparent;')
        layout.addWidget(heading)
        layout.addWidget(chart, 1)


class TrafficPage(QWidget):
    SAMPLE_INTERVAL = 5 * 60
    HISTORY_WINDOW = 24 * 60 * 60

    def __init__(self, controller, history_path=None):
        super().__init__()
        self.controller = controller
        self.history_path = Path(history_path or get_data_path('traffic_history.json'))
        self.history = self._load_history()
        self.violations_today = 0
        self._last_violation_refresh = float('-inf')
        self.metrics = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)
        title = QLabel('Traffic Analysis Report')
        title.setStyleSheet('font-size: 23px; font-weight: 700;')
        layout.addWidget(title)
        subtitle = QLabel('Live lane queues and locally recorded 24-hour vehicle counts.')
        subtitle.setStyleSheet('color: #8193aa;')
        layout.addWidget(subtitle)

        metrics_row = QGridLayout()
        metrics_row.setSpacing(10)
        metric_specs = (
            ('active', 'Active Cameras', '#12a8e0'),
            ('load', 'Total Traffic Load', '#10b981'),
            ('busiest', 'Busiest Lane', '#f59e0b'),
            ('violations', 'Violations Today', '#ff4d57'),
        )
        for index, (key, label, color) in enumerate(metric_specs):
            card = TrafficMetricCard(label, color)
            self.metrics[key] = card.value
            metrics_row.addWidget(card, 0, index)
            metrics_row.setColumnStretch(index, 1)
        layout.addLayout(metrics_row)

        charts = QGridLayout()
        charts.setSpacing(12)
        self.lane_chart = TrafficBarChart()
        self.history_chart = TrafficHistoryChart()
        charts.addWidget(TrafficChartPanel('Current Volume (by Lane)', self.lane_chart), 0, 0)
        charts.addWidget(TrafficChartPanel('Traffic Volume (Last 24 Hours)', self.history_chart), 0, 1)
        charts.setColumnStretch(0, 1)
        charts.setColumnStretch(1, 2)
        layout.addLayout(charts, 1)
        self.phase = QLabel()
        self.phase.setStyleSheet('color: #8193aa;')
        layout.addWidget(self.phase)

    def update_live(self, lanes):
        now_monotonic = time.monotonic()
        now = time.time()
        counts = [
            max(0, int(lane.vehicles))
            if lane.source != 'off' and lane.frame is not None
            and 0 <= now_monotonic - lane.frame.captured_at <= 1 else 0
            for lane in lanes
        ]
        active = sum(
            lane.source not in ('off', 'simulation') and lane.frame is not None
            and 0 <= now_monotonic - lane.frame.captured_at <= 1
            for lane in lanes
        )
        total = sum(counts)
        busiest = LANE_NAMES[counts.index(max(counts))].split()[0] if total else '—'
        self.lane_chart.counts = counts
        self.lane_chart.update()
        self._record_sample(now, total)
        self.history_chart.set_samples(self.history, now)
        if now_monotonic - self._last_violation_refresh >= 30:
            self._refresh_violation_count(now_monotonic)
        self.metrics['active'].setText(f'{active}/4')
        self.metrics['load'].setText(str(total))
        self.metrics['busiest'].setText(busiest)
        self.metrics['violations'].setText(str(self.violations_today))
        self.phase.setText(self.controller.store.summary()[3])

    def _load_history(self):
        now = time.time()
        try:
            rows = json.loads(self.history_path.read_text(encoding='utf-8'))
            if not isinstance(rows, list):
                raise ValueError('Traffic history must be a JSON list.')
            history = []
            for row in rows:
                try:
                    timestamp = float(row['timestamp'])
                    load = int(row['load'])
                except (KeyError, TypeError, ValueError):
                    LOGGER.warning('Skipping an invalid traffic history sample.')
                    continue
                if load >= 0 and now - self.HISTORY_WINDOW <= timestamp <= now:
                    history.append({'timestamp': timestamp, 'load': load})
            return sorted(history, key=lambda sample: sample['timestamp'])
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            LOGGER.warning('Could not load traffic history from %s: %s', self.history_path, error)
            return []

    def _record_sample(self, now, total):
        if self.history and now - self.history[-1]['timestamp'] < self.SAMPLE_INTERVAL:
            return
        self.history.append({'timestamp': now, 'load': total})
        cutoff = now - self.HISTORY_WINDOW
        self.history = [sample for sample in self.history if sample['timestamp'] >= cutoff]
        self.history_chart.set_samples(self.history, now)
        temporary = self.history_path.with_suffix('.json.tmp')
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(self.history), encoding='utf-8')
            temporary.replace(self.history_path)
        except OSError:
            LOGGER.exception('Could not save traffic history to %s', self.history_path)

    def _refresh_violation_count(self, now_monotonic):
        self._last_violation_refresh = now_monotonic
        violation_controller = getattr(self.controller, 'violations', None)
        if violation_controller is None:
            recorder = getattr(getattr(self.controller, 'workers', None), 'recorder', None)
            self.violations_today = recorder.violation_count if recorder else 0
            return
        today = datetime.now().astimezone().date()
        try:
            rows = violation_controller.local_records.read()
            count = 0
            for row in rows:
                value = row.get('timestamp') or row.get('created_at')
                if not value:
                    continue
                try:
                    timestamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
                except ValueError:
                    LOGGER.warning('Skipping a violation with an invalid timestamp.')
                    continue
                if timestamp.astimezone().date() == today:
                    count += 1
            self.violations_today = count
        except (OSError, ValueError):
            LOGGER.exception('Could not read local violations for the traffic report.')


class UsersPage(TablePage):
    def __init__(self, auth, user, runner):
        self.auth, self.user = auth, user
        super().__init__('Manage Users', [('full_name', 'Full name'), ('username', 'Username'),
            ('email', 'Email'), ('role', 'Role'), ('approval_status', 'Approval'),
            ('created_at', 'Registered'), ('rejection_reason', 'Rejection reason')], runner)
        self.table.setStyleSheet('QTableWidget { alternate-background-color: #18263a; }')
        review_row = QHBoxLayout()
        self.pending_count = QLabel('Pending approvals: 0')
        self.pending_count.setStyleSheet('color: #ffbf69; font-weight: 600;')
        review_row.addWidget(self.pending_count)
        self.approval_filter = QComboBox()
        for label, value in (('All accounts', ''), ('Pending', 'pending'), ('Approved', 'approved'), ('Rejected', 'rejected')):
            self.approval_filter.addItem(label, value)
        self.approval_filter.currentIndexChanged.connect(self.filter_rows)
        review_row.addWidget(self.approval_filter)
        review_row.addStretch()
        self.approve_button = button('Approve account', lambda: self.review_account('approved'), review_row)
        self.approve_button.setStyleSheet('color: #34d399; border: 1px solid #26735d;')
        self.reject_button = button('Reject account', lambda: self.review_account('rejected'), review_row)
        self.reject_button.setStyleSheet('color: #ff747c; border: 1px solid #763d49;')
        self.layout.insertLayout(2, review_row)
        self.table.itemSelectionChanged.connect(self._review_selection)
        button('Add user', self.add_user, self.actions)
        button('Edit user', self.edit_user, self.actions)
        button('Delete user', self.delete_user, self.actions)
        self._review_selection()

    def display(self, rows):
        rows = [dict(row, full_name=' '.join(filter(None, (row.get('first_name'), row.get('last_name')))),
                     approval_status=User.get_approval_status(row)) for row in (rows or [])]
        rows.sort(key=lambda row: row['approval_status'] != 'pending')
        self.pending_count.setText(f'Pending approvals: {sum(row["approval_status"] == "pending" for row in rows)}')
        super().display(rows)
        self._review_selection()

    def include_row(self, row):
        selected = self.approval_filter.currentData() if hasattr(self, 'approval_filter') else ''
        return not selected or row.get('approval_status') == selected

    def filter_rows(self):
        # Never retain a selection after a filter maps the row index to another user.
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        super().filter_rows()
        for index, row in enumerate(self.visible_rows):
            color = {'pending': '#ffbf69', 'approved': '#34d399', 'rejected': '#ff747c'}.get(row.get('approval_status'))
            if color:
                self.table.item(index, 4).setForeground(QColor(color))
        self._review_selection()

    def _review_selection(self):
        if not hasattr(self, 'approve_button'):
            return
        index = self.table.currentRow()
        rows = getattr(self, 'visible_rows', [])
        row = rows[index] if 0 <= index < len(rows) else {}
        allowed = (self.user.get('role') == 'admin' and row.get('approval_status') == 'pending'
                   and row.get('user_id') != self.user.get('user_id') and not self.busy)
        self.approve_button.setEnabled(allowed)
        self.reject_button.setEnabled(allowed)

    def review_account(self, decision):
        if self.busy or self.user.get('role') != 'admin':
            return
        row = self.selected()
        if not row or row.get('approval_status') != 'pending' or row.get('user_id') == self.user.get('user_id'):
            return
        reason = ''
        if decision == 'rejected':
            data = form(self, f'Reject {row["username"]}', [('reason', 'Reason (shown at sign-in)', '')])
            if data is None:
                return
            reason = data['reason'].strip()
            if not reason or len(reason) > 500:
                QMessageBox.warning(self, 'Rejection reason', 'Enter a reason between 1 and 500 characters.')
                return
        elif QMessageBox.question(self, 'Approve account',
                f'Allow {row["username"]} to sign in as {row.get("role", "operator")}?') != QMessageBox.StandardButton.Yes:
            return
        self.run(lambda: self.auth.review_user(row['user_id'], decision, reason), self.saved)
        self._review_selection()

    def reload(self):
        if self.user.get('role') == 'admin':
            self.run(self.auth.get_all_users, self.display)

    def saved(self, success):
        messages = self.auth.messages.items[:]
        self.auth.messages.items.clear()
        if success:
            self.reload()
        else:
            self.status.setText(messages[-1][2] if messages else 'Operation failed; check database access.')
        self._review_selection()

    def add_user(self):
        if self.user.get('role') != 'admin':
            return
        data = form(self, 'Add user', [('username', 'Username', ''), ('email', 'Email', ''),
                    ('password', 'Password', ''), ('role', 'Role', ['operator', 'admin'])])
        if data:
            if len(data['password']) < 6:
                QMessageBox.warning(self, 'Password', 'Use at least 6 characters.')
                return
            self.run(lambda: self.auth.add_user(**data), self.saved)

    def edit_user(self):
        if self.user.get('role') != 'admin':
            return
        row = self.selected()
        if not row:
            return
        role = row.get('role', 'operator')
        data = form(self, 'Edit user', [('email', 'Email', row.get('email', '')),
                    ('role', 'Role', [role] + [r for r in ('operator', 'admin') if r != role])])
        if data:
            if row['user_id'] == self.user['user_id'] and data['role'] != 'admin':
                QMessageBox.warning(self, 'Current account', 'Use another administrator account to change your own role.')
                return
            self.run(lambda: self.auth.edit_user(row['user_id'], **data), self.saved)

    def delete_user(self):
        if self.user.get('role') != 'admin':
            return
        row = self.selected()
        if not row:
            return
        if row['user_id'] == self.user['user_id']:
            QMessageBox.warning(self, 'Current account', 'You cannot delete the account currently signed in.')
            return
        if QMessageBox.question(self, 'Delete user', f'Delete {row["username"]}?') == QMessageBox.StandardButton.Yes:
            self.run(lambda: self.auth.delete_user(row['user_id']), self.saved)
