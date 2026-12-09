"""Qt report, incident, settings and administration pages."""
import csv
import html
import base64
from io import BytesIO
from PIL import Image, ImageOps
from pathlib import Path
from PySide6.QtCore import Qt, QUrl, QRectF, QSize
from PySide6.QtGui import QPixmap, QPainter, QColor, QTextDocument, QTextCursor
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QTableWidget, QTableWidgetItem, QHeaderView, QLineEdit,
    QTextEdit, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QMessageBox, QFileDialog, QAbstractItemView, QListWidget, QListWidgetItem, QSplitter)
from dashboard.views.widgets import LANE_NAMES
from dashboard.models.user import User


def button(text, callback, layout):
    widget = QPushButton(text)
    widget.clicked.connect(callback)
    layout.addWidget(widget)
    return widget


class EvidenceImage(QWidget):
    """Fit the original evidence image to the resizable review area."""
    def __init__(self, pixmap):
        super().__init__()
        self.original = pixmap
        self.setMinimumSize(160, 140)

    def sizeHint(self):
        return QSize(680, 400)

    def image_rect(self):
        size = self.original.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF((self.width()-size.width())/2, (self.height()-size.height())/2,
                      size.width(), size.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().window())
        if not self.original.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(self.image_rect(), self.original, QRectF(self.original.rect()))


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
    """Optional report attachments, stored with the report for other computers."""
    def __init__(self):
        super().__init__()
        self.images = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.summary = QLabel('No images attached · Up to 5 images, 5 MB each')
        self.summary.setObjectName('hint')
        layout.addWidget(self.summary)
        self.list = QListWidget()
        self.list.setIconSize(QSize(56, 42))
        self.list.setFixedHeight(100)
        self.list.hide()
        layout.addWidget(self.list)
        actions = QHBoxLayout()
        self.upload = button('Add images…', self.choose, actions)
        self.remove_button = button('Remove selected', self.remove, actions)
        self.remove_button.setEnabled(False)
        self.list.currentRowChanged.connect(lambda row: self.remove_button.setEnabled(row >= 0))
        actions.addStretch()
        layout.addLayout(actions)

    def refresh(self):
        count = len(self.images)
        self.summary.setText(f'{count} of 5 images attached · PNG, JPG or WebP · 5 MB each'
                             if count else 'No images attached · PNG, JPG or WebP · 5 MB each')
        self.list.setVisible(count > 0)
        self.upload.setEnabled(count < 5)
        self.remove_button.setEnabled(self.list.currentRow() >= 0)

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self, 'Upload report images', '',
                                               'Images (*.png *.PNG *.jpg *.JPG *.jpeg *.JPEG *.jfif *.JFIF *.webp *.WEBP);;All files (*)')
        for filename in paths:
            if len(self.images) >= 5:
                QMessageBox.warning(self, 'Image limit', 'You can attach up to 5 images.')
                break
            try:
                path = Path(filename)
                if path.stat().st_size > 5 * 1024 * 1024:
                    raise ValueError('Each image must be 5 MB or smaller.')
                raw = path.read_bytes()
                if len(raw) > 5 * 1024 * 1024:
                    raise ValueError('Each image must be 5 MB or smaller.')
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
                QMessageBox.warning(self, 'Cannot attach image', str(error))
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
        label('Supporting images · Optional')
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
        layout.addRow('Images', attachments)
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
                            query in ' '.join(str(row.get(k, '')) for k, _ in self.columns).lower()]
        self.table.setRowCount(len(self.visible_rows))
        for i, row in enumerate(self.visible_rows):
            for j, (key, _) in enumerate(self.columns):
                self.table.setItem(i, j, QTableWidgetItem(str(row.get(key, ''))))

    def include_row(self, row):
        return True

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
                        values = [str(row.get(key, '')) for key, _ in self.columns]
                        writer.writerow(["'"+v if v.startswith(('=', '+', '-', '@')) else v for v in values])
                self.status.setText('Exported ' + path)
            except OSError as error:
                QMessageBox.warning(self, 'Export failed', str(error))


class RecordsPage(TablePage):
    def __init__(self, kind, db, controller, user, runner):
        self.kind, self.db, self.controller, self.user = kind, db, controller, user
        columns = {'issues': [('title', 'Title'), ('priority', 'Priority'), ('status', 'Status'), ('author_name', 'Author'), ('created_at', 'Created')],
                   'incidents': [('timestamp', 'Time'), ('lane', 'Lane'), ('severity', 'Severity'), ('description', 'Description')],
                   'violations': [('timestamp', 'Time'), ('lane', 'Lane'), ('violation_type', 'Violation'), ('vehicle_id', 'Vehicle')]}
        super().__init__({'issues': 'Issue Reports', 'incidents': 'Incident History', 'violations': 'Violation Logs'}[kind], columns[kind], runner)
        button('View details', self.details, self.actions)
        self.table.cellDoubleClicked.connect(lambda row, col: self.details())
        if kind == 'issues':
            button('New report', self.create_report, self.actions)
        elif kind != 'incidents' and user.get('role') == 'admin':
            button('Clear records', self.clear_records, self.actions)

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
        dialog.resize(760, 650)
        layout = QVBoxLayout(dialog)
        document = self.record_document(row)
        text = ReportDetailsText()
        text.setHtml(document)
        layout.addWidget(text, 1)
        source = row.get('image_url')
        if source:
            path = Path(source)
            if not path.is_file():
                path = Path(__file__).resolve().parents[2] / source
            if path.is_file():
                path = path.resolve()
                preview = EvidenceImage(QPixmap(str(path)))
                splitter = QSplitter(Qt.Orientation.Vertical)
                splitter.setChildrenCollapsible(False)
                layout.removeWidget(text)
                splitter.addWidget(text)
                splitter.addWidget(preview)
                splitter.setStretchFactor(0, 1)
                splitter.setStretchFactor(1, 3)
                splitter.setSizes([170, 430])
                layout.addWidget(splitter, 1)
                document += f'<img src="{html.escape(path.as_uri())}" width="580">'
            else:
                layout.addWidget(QLabel('Screenshot is not available on this computer.'))
        actions = QHBoxLayout()
        def export_pdf():
            path, _ = QFileDialog.getSaveFileName(dialog, 'Save PDF', 'optiflow-record.pdf', 'PDF (*.pdf)')
            if path:
                printer = QPrinter(QPrinter.PrinterMode.HighResolution)
                printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                printer.setOutputFileName(path)
                report = QTextDocument()
                report.setHtml(document)
                report.print_(printer)
        button('Export PDF', export_pdf, actions)
        button('Close', dialog.accept, actions)
        layout.addLayout(actions)
        dialog.exec()

    def record_document(self, row):
        return '<h1>Optiflow — Record details</h1>' + ''.join(
            f'<p><b>{html.escape(str(key).replace("_", " ").title())}:</b> {html.escape(str(value))}</p>'
            for key, value in row.items() if key not in ('image_url', 'images')) + ''.join(
                f'<p>{html.escape(str(image.get("name", "Image")))}</p>'
                f'<img src="{html.escape(image["data"], quote=True)}" width="580">'
                for image in (row.get('images') or [])
                if isinstance(image, dict) and str(image.get('data', '')).startswith('data:image/jpeg;base64,'))


class TrafficChart(QWidget):
    def __init__(self):
        super().__init__()
        self.counts = [0]*4
        self.setMinimumHeight(240)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width()/4
        maximum = max(10, max(self.counts))
        for i, count in enumerate(self.counts):
            height = (self.height()-70)*count/maximum
            x = int(i*width+width*.23)
            painter.fillRect(x, int(self.height()-40-height), int(width*.54), int(height), QColor('#3987ff'))
            painter.setPen(QColor('#b9cce4'))
            painter.drawText(x, self.height()-15, LANE_NAMES[i])
            painter.drawText(x, int(self.height()-48-height), str(count))


class TrafficPage(QWidget):
    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 26, 30, 26)
        title = QLabel('Traffic Reports')
        title.setObjectName('title')
        layout.addWidget(title)
        layout.addWidget(QLabel('Live queue counts by approach'))
        self.summary = QLabel()
        self.summary.setStyleSheet('font-size: 20px; padding: 20px 0;')
        layout.addWidget(self.summary)
        self.chart = TrafficChart()
        layout.addWidget(self.chart, 1)
        self.phase = QLabel()
        layout.addWidget(self.phase)

    def update_live(self, lanes):
        counts = [lane.vehicles for lane in lanes]
        self.chart.counts = counts
        self.chart.update()
        busiest = LANE_NAMES[counts.index(max(counts))] if sum(counts) else 'None'
        recorder = self.controller.workers.recorder
        self.summary.setText(f'Vehicles: {sum(counts)}     Busiest: {busiest}     Session violations: {recorder.violation_count if recorder else 0}')
        self.phase.setText(self.controller.store.summary()[3])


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
