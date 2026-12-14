import csv
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from dashboard.views.pages import RecordsPage, local_timestamp_label
from dashboard.views.incidents import IncidentPage


class ViolationRecordLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.page = RecordsPage(
            'violations',
            db=SimpleNamespace(),
            controller=SimpleNamespace(),
            user={},
            runner=SimpleNamespace(submit=lambda *args: None),
        )
        self.rows = [
            {'timestamp': 't0', 'lane': 0, 'violation_type': 'Red Light Violation',
             'vehicle_id': None, 'vehicle_type': 'car'},
            {'timestamp': 't1', 'lane': 1, 'violation_type': 'Jaywalking', 'vehicle_id': None},
            {'timestamp': 't2', 'lane': 2, 'violation_type': 'Possible Jaywalking',
             'vehicle_id': None},
            {'timestamp': 't3', 'lane': 3, 'violation_type': 'Red Light Violation',
             'vehicle_id': None, 'vehicle_type': 'emergency_vehicle'},
        ]
        self.page.display(self.rows)

    def test_violation_rows_use_lane_names_and_subject_categories(self):
        expected = (
            ('North Gate', 'Car'),
            ('South Junction', 'Non-vehicle (Person)'),
            ('East Portal', 'Non-vehicle (Person)'),
            ('West Avenue', 'Emergency vehicle'),
        )
        for row_index, (lane, subject) in enumerate(expected):
            self.assertEqual(self.page.table.item(row_index, 1).text(), lane)
            self.assertEqual(self.page.table.item(row_index, 3).text(), subject)

    def test_search_details_and_csv_use_the_same_friendly_values(self):
        self.page.search.setText('South Junction')
        self.assertEqual(self.page.table.rowCount(), 1)
        self.assertEqual(self.page.table.item(0, 1).text(), 'South Junction')

        document = self.page.record_document(self.rows[1])
        self.assertIn('South Junction', document)
        self.assertIn('<b>Vehicle:</b> Non-vehicle (Person)', document)

        self.page.search.clear()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'violations.csv'
            with patch(
                'dashboard.views.pages.QFileDialog.getSaveFileName',
                return_value=(str(path), 'CSV (*.csv)'),
            ):
                self.page.export_csv()
            with path.open(newline='', encoding='utf-8-sig') as stream:
                exported = list(csv.reader(stream))

        self.assertEqual(
            [(row[1], row[3]) for row in exported[1:]],
            [
                ('North Gate', 'Car'),
                ('South Junction', 'Non-vehicle (Person)'),
                ('East Portal', 'Non-vehicle (Person)'),
                ('West Avenue', 'Emergency vehicle'),
            ],
        )

    def test_local_suffix_is_removed_from_violation_and_incident_lanes(self):
        self.page.display([
            {'timestamp': 't', 'lane': 'East Portal (local)',
             'violation_type': 'Jaywalking', 'vehicle_id': None},
        ])
        self.assertEqual(self.page.table.item(0, 1).text(), 'East Portal')

        incidents = IncidentPage(
            db=SimpleNamespace(),
            controller=SimpleNamespace(),
            user={},
            runner=SimpleNamespace(submit=lambda *args: None),
        )
        incidents.display([
            {'timestamp': 't0', 'lane': 0, '_storage': 'local'},
            {'timestamp': 't1', 'lane': 'North Gate (local)'},
        ])
        self.assertEqual(incidents.table.item(0, 1).text(), 'North Gate')
        self.assertEqual(incidents.table.item(1, 1).text(), 'North Gate')
        self.assertNotIn('Local records stay on this computer', incidents.status.text())

    def test_incident_and_violation_times_are_displayed_in_local_time(self):
        timestamp = '2026-12-14T02:50:01+00:00'
        expected = local_timestamp_label(timestamp)

        self.page.display([
            {'timestamp': timestamp, 'lane': 0, 'violation_type': 'Red Light Violation',
             'vehicle_id': None},
        ])
        self.assertEqual(self.page.table.horizontalHeaderItem(0).text(), 'Time')
        self.assertEqual(self.page.table.item(0, 0).text(), expected)
        details = self.page.record_document(
            {
                **self.page.rows[0],
                'status': 'Saved locally',
                'violation_id': 'local-123',
                '_local_id': 'local-123',
                '_storage': 'local',
            },
            [],
        )
        self.assertIn(f'<b>Time:</b> {expected}', details)
        self.assertNotIn('local', details.casefold())

        incidents = IncidentPage(
            db=SimpleNamespace(),
            controller=SimpleNamespace(),
            user={},
            runner=SimpleNamespace(submit=lambda *args: None),
        )
        incidents.display([{'timestamp': timestamp, 'lane': 0}])
        self.assertEqual(incidents.table.horizontalHeaderItem(0).text(), 'Detected (local)')
        self.assertEqual(incidents.table.item(0, 0).text(), expected)
        self.assertEqual(incidents.status.text().endswith('Times shown in local time'), True)
        self.assertEqual(IncidentPage.time_label(timestamp), expected)

    def test_record_details_summarize_detection_and_attachment_type(self):
        image_document = self.page.record_document(
            {
                'title': 'Accident evidence',
                'description': 'Model confidence: 87.0%.',
                'pdf_attachment': None,
            },
            [{'name': 'evidence.jpg', 'mime': 'image/jpeg'}],
        )
        self.assertIn(
            '<b>Model detection:</b> Accident 87% detected by the Model',
            image_document,
        )
        self.assertIn('<b>Attachment type:</b> Image', image_document)
        self.assertNotIn('Pdf Attachment: None', image_document)

        jaywalking_document = self.page.record_document(
            {'title': 'Jaywalking', 'confidence': 0.91},
            [{'name': 'evidence.jpg', 'mime': 'image/jpeg'}],
        )
        self.assertIn(
            '<b>Model detection:</b> Jaywalking detected by the Model',
            jaywalking_document,
        )
        self.assertNotIn('% detected by the Model', jaywalking_document)
        self.assertIn('<b>Attachment type:</b> Image', jaywalking_document)

        violation_document = self.page.record_document(
            {'violation_type': 'Red Light Violation'},
            [{'name': 'evidence.jpg', 'mime': 'image/jpeg'}],
        )
        self.assertIn(
            '<b>Model detection:</b> Violation detected by the Model',
            violation_document,
        )

    def test_violation_details_and_pdf_use_detected_vehicle_class(self):
        row = {
            'violation_type': 'Red Light Violation',
            'vehicle_id': None,
            'vehicle_type': 'truck',
        }
        document = self.page.record_document(row)
        self.assertIn('<b>Vehicle:</b> Truck', document)

        pdf_document = RecordsPage._build_export_document(document, [])
        self.assertIn('Vehicle: Truck', pdf_document.toPlainText())

        person_document = self.page.record_document({
            'violation_type': 'Jaywalking',
            'vehicle_id': None,
        })
        self.assertIn('<b>Vehicle:</b> Non-vehicle (Person)', person_document)


if __name__ == '__main__':
    unittest.main()
