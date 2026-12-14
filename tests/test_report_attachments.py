import base64
import csv
import json
import os
import tempfile
import unittest
from io import BytesIO
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PIL import Image
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QSize
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtGui import QTextCursor
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QApplication

from dashboard.models.database import TrafficDB
from dashboard.views.incidents import IncidentPage
from dashboard.views.pages import (
    EvidenceAttachmentViewer,
    EvidenceImage,
    RecordsPage,
    ReportImages,
)


class ReportAttachmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def pdf_bytes():
        stream = BytesIO()
        Image.new('RGB', (32, 32), 'white').save(stream, format='PDF')
        return stream.getvalue()

    def test_issue_report_accepts_pdf_attachments(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'evidence.pdf'
            path.write_bytes(self.pdf_bytes())
            widget = ReportImages()
            with patch(
                'dashboard.views.pages.QFileDialog.getOpenFileNames',
                return_value=([str(path)], 'PDF'),
            ):
                widget.choose()

        self.assertEqual(len(widget.images), 1)
        self.assertTrue(widget.images[0]['data'].startswith('data:application/pdf;base64,'))
        self.assertEqual(widget.images[0]['name'], 'evidence.pdf')

    def test_legacy_report_attachment_storage_decodes_pdf(self):
        attachment = {
            'name': 'evidence.pdf',
            'data': 'data:application/pdf;base64,' + base64.b64encode(self.pdf_bytes()).decode('ascii'),
        }
        row = {
            'description': 'Report details' + TrafficDB._REPORT_IMAGES_MARKER + json.dumps([attachment]),
        }

        decoded = TrafficDB._decode_report_images(row)

        self.assertEqual(decoded['description'], 'Report details')
        self.assertEqual(decoded['images'], [attachment])

    def test_common_attachment_viewer_displays_images_and_pdfs(self):
        pdf = self.pdf_bytes()
        image = BytesIO()
        Image.new('RGB', (64, 48), 'white').save(image, format='JPEG')
        viewer = EvidenceAttachmentViewer([
            {'name': 'photo.jpg', 'mime': 'image/jpeg', 'payload': image.getvalue()},
            {'name': 'evidence.pdf', 'mime': 'application/pdf', 'payload': pdf},
        ])

        self.assertEqual(viewer.count(), 2)
        self.assertIsInstance(viewer.widget(0), EvidenceImage)
        self.assertIsInstance(viewer.widget(1), QPdfView)
        self.assertEqual(viewer.widget(1).zoomMode(), QPdfView.ZoomMode.FitInView)

    def test_record_details_keep_report_information_separate_from_attachments(self):
        page = RecordsPage(
            'issues',
            db=object(),
            controller=object(),
            user={},
            runner=object(),
        )
        image_data = 'data:image/jpeg;base64,encoded-evidence'
        row = {
            'report_id': 'report-1',
            'title': 'Accident',
            'description': 'Review the collision',
            'priority': 'High',
            'status': 'Open',
            'author_name': 'Operator',
            'images': [{'name': 'evidence.jpg', 'data': image_data}],
        }

        document = page.record_document(row)

        for value in ('report-1', 'Accident', 'Review the collision', 'High', 'Open', 'Operator'):
            self.assertIn(value, document)
        self.assertNotIn(image_data, document)

    def test_issue_report_creation_time_is_readable_local_time(self):
        page = RecordsPage(
            'issues',
            db=object(),
            controller=object(),
            user={},
            runner=object(),
        )
        timestamp = '2026-12-12T09:18:29.123456+00:00'
        expected = datetime.fromisoformat(timestamp).astimezone().strftime(
            '%Y-%m-%d %H:%M:%S'
        )
        row = {
            'title': 'Accident report',
            'created_at': timestamp,
        }

        page.display([row])
        self.assertEqual(page.table.item(0, 4).text(), expected)
        self.assertEqual(page.columns[4][1], 'Created (local)')

        details = page.record_document(row, [])
        self.assertIn(f'<b>Created At (local):</b> {expected}', details)
        self.assertIn(
            f'Created At (local): {expected}',
            RecordsPage._build_export_document(details, []).toPlainText(),
        )

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'issues.csv'
            with patch(
                'dashboard.views.pages.QFileDialog.getSaveFileName',
                return_value=(str(output), 'CSV (*.csv)'),
            ):
                page.export_csv()
            with output.open(newline='', encoding='utf-8-sig') as stream:
                exported = list(csv.reader(stream))
        self.assertEqual(exported[0][4], 'Created (local)')
        self.assertEqual(exported[1][4], expected)

    def test_issue_pdf_hides_redundant_labels_and_shows_evidence_capture_time(self):
        page = RecordsPage(
            'issues',
            db=object(),
            controller=object(),
            user={},
            runner=object(),
        )
        report_created = '2026-12-12T09:18:21.057918+00:00'
        capture_utc = '2026-12-12T09:16:14.900623+00:00'
        expected_capture = datetime.fromisoformat(capture_utc).astimezone().strftime(
            '%Y-%m-%d %H:%M:%S'
        )
        row = {
            'title': 'Accident report',
            'description': 'Possible accident',
            'created_at': report_created,
        }
        attachment = {
            'name': 'accident_2026-12-12T09-16-14-900623+00-00.pdf',
            'mime': 'application/pdf',
        }

        document = page.record_document(row, [attachment])

        self.assertNotIn('Model detection:', document)
        self.assertNotIn('Attachment type:', document)
        self.assertIn(
            f'<b>Evidence captured (local):</b> {expected_capture}',
            document,
        )
        self.assertNotIn('+00:00', document)

    def test_pdf_report_text_increases_by_three_points(self):
        document = RecordsPage._build_export_document(
            '<h1>Title</h1><h2>Section</h2><p><b>Details:</b> text</p>',
            [],
        )
        font_sizes = []
        block = document.begin()
        while block.isValid():
            cursor = QTextCursor(document)
            cursor.setPosition(block.position())
            cursor.movePosition(
                QTextCursor.MoveOperation.NextCharacter,
                QTextCursor.MoveMode.KeepAnchor,
            )
            font_sizes.append(cursor.charFormat().font().pointSizeF())
            block = block.next()

        self.assertEqual(len(font_sizes), 3)
        for actual, expected in zip(font_sizes, (21.0, 16.5, 12.0)):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(document.defaultFont().pointSizeF(), 12.0)

    def test_export_places_full_bleed_evidence_before_record_details(self):
        image = BytesIO()
        Image.new('RGB', (640, 480), 'orange').save(image, format='JPEG')
        attachment = {
            'name': 'accident.jpg',
            'mime': 'image/jpeg',
            'payload': image.getvalue(),
        }
        incident_timestamp = '2026-12-12T07:00:00Z'
        expected_local_time = IncidentPage.time_label(incident_timestamp)
        incident_document = IncidentPage.record_document(
            None,
            {
                'lane_name': 'North Gate',
                'timestamp': incident_timestamp,
                'description': 'Possible accident. Model confidence: 85.0%.',
                'workflow_history': [],
            },
            [attachment],
        )
        self.assertIn(f'<b>Detected (local):</b> {expected_local_time}', incident_document)
        self.assertIn('Accident 85% detected by the Model', incident_document)
        self.assertIn('<b>Attachment type:</b> Image', incident_document)
        exported_details = RecordsPage._build_export_document(
            incident_document,
            [],
        ).toPlainText()
        self.assertIn('Detected (local):', exported_details)
        self.assertIn(expected_local_time, exported_details)
        self.assertNotIn('2026-12-12T07:00:00Z', exported_details)

        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'incident.pdf'
            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(output))
            RecordsPage._export_pdf(
                printer,
                incident_document,
                [attachment],
            )

            buffer = QBuffer()
            buffer.setData(QByteArray(output.read_bytes()))
            self.assertTrue(buffer.open(QIODevice.OpenModeFlag.ReadOnly))
            pdf = QPdfDocument(None)
            pdf.load(buffer)

            self.assertEqual(pdf.status(), QPdfDocument.Status.Ready)
            self.assertEqual(pdf.pageCount(), 2)
            page_size = pdf.pagePointSize(0)
            self.assertGreater(page_size.width(), page_size.height())
            rendered = pdf.render(0, QSize(320, 220))
            self.assertGreater(rendered.pixelColor(5, 5).red(), 200)
            self.assertGreater(rendered.pixelColor(5, 5).green(), 80)
            self.assertLess(rendered.pixelColor(5, 5).blue(), 70)
            details_page = pdf.render(1, QSize(320, 220))
            dark_pixels_at_top = sum(
                details_page.pixelColor(x, y).alpha() > 0
                and max(details_page.pixelColor(x, y).red(),
                        details_page.pixelColor(x, y).green(),
                        details_page.pixelColor(x, y).blue()) < 100
                for y in range(40)
                for x in range(details_page.width())
            )
            self.assertGreater(dark_pixels_at_top, 100)

        self.assertIn('width="700"', RecordsPage._attachment_export_html([attachment]))

    def test_incident_details_omit_storage_internal_metadata(self):
        document = IncidentPage.record_document(
            None,
            {
                'lane_name': 'North Gate',
                'timestamp': '2026-12-12T07:00:00Z',
                'description': 'Possible accident. Model confidence: 85.0%.',
                '_storage': 'local',
                'workflow_history': [],
            },
            [{'name': 'incident.jpg', 'mime': 'image/jpeg'}],
        )

        self.assertIn('Accident 85% detected by the Model', document)
        self.assertIn('<b>Attachment type:</b> Image', document)
        self.assertLess(document.index('Model detection'), document.index('Review'))
        self.assertNotIn('Storage:', document)
        self.assertNotIn('This computer only', document)

    def test_record_details_can_download_image_bytes(self):
        page = RecordsPage(
            'violations',
            db=object(),
            controller=object(),
            user={},
            runner=object(),
        )
        attachment = {
            'name': 'violation.jpg',
            'mime': 'image/jpeg',
            'payload': b'image evidence',
        }
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'download.jpg'
            with patch(
                'dashboard.views.pages.QFileDialog.getSaveFileName',
                return_value=(str(output), 'Image files (*.jpg)'),
            ):
                page._download_attachment(page, attachment)

            self.assertEqual(output.read_bytes(), attachment['payload'])

    def test_attachment_download_names_include_record_category_and_timestamp(self):
        timestamp = '2026-12-10T16:15:43.456769+00:00'
        local_time = datetime.fromisoformat(timestamp).astimezone().strftime(
            '%Y-%m-%d_%H-%M-%S'
        )
        cases = (
            ('incidents', {'timestamp': timestamp}, 'accident', 'evidence.pdf'),
            ('violations', {'timestamp': timestamp, 'violation_type': 'Jaywalking'}, 'jaywalking', 'evidence.jpg'),
            ('issues', {'created_at': timestamp, 'title': 'Accident report'}, 'accident', 'evidence.pdf'),
        )
        for kind, row, category, attachment_name in cases:
            with self.subTest(kind=kind, attachment_name=attachment_name):
                page = RecordsPage(
                    kind,
                    db=object(),
                    controller=object(),
                    user={},
                    runner=object(),
                )
                attachment = {
                    'name': attachment_name,
                    'mime': 'application/pdf' if attachment_name.endswith('.pdf') else 'image/jpeg',
                    'payload': b'evidence',
                }
                with patch(
                    'dashboard.views.pages.QFileDialog.getSaveFileName',
                    return_value=('', ''),
                ) as save_dialog:
                    page._download_attachment(page, attachment, row)

                self.assertEqual(
                    save_dialog.call_args.args[2],
                    f'{category}_{local_time}{Path(attachment_name).suffix}',
                )
                self.assertEqual(
                    RecordsPage._record_filename(kind, row, '.pdf'),
                    f'{category}_{local_time}.pdf',
                )


if __name__ == '__main__':
    unittest.main()
