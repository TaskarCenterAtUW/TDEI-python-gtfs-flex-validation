import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile

from src.validation_report import (ValidationReport, is_flex_notice, error_fails_upload, notice_outcome,
                                    FAILS_UPLOAD, DOWNGRADED, WARNING, INFO)


def notice(code, severity, **sample):
    return {'code': code, 'severity': severity, 'totalNotices': 1, 'sampleNotices': [sample] if sample else []}


class TestIsFlexNotice(unittest.TestCase):

    def test_flex_file_is_flex(self):
        self.assertTrue(is_flex_notice({'filename': 'locations.geojson'}))
        self.assertTrue(is_flex_notice({'filename': 'booking_rules.txt'}))
        self.assertTrue(is_flex_notice({'filename': 'location_groups.txt'}))

    def test_flex_column_in_a_gtfs_file_is_flex(self):
        self.assertTrue(is_flex_notice({'filename': 'stop_times.txt', 'fieldName': 'start_pickup_dropoff_window'}))

    def test_reference_into_a_flex_file_is_flex(self):
        self.assertTrue(is_flex_notice({'childFilename': 'location_groups.txt'}))

    def test_ordinary_gtfs_notice_is_not_flex(self):
        self.assertFalse(is_flex_notice({'filename': 'stops.txt', 'fieldName': 'stop_id'}))
        self.assertFalse(is_flex_notice({'filename': 'trips.txt'}))


class TestErrorFailsUpload(unittest.TestCase):

    def test_errors_in_flex_data_fail(self):
        self.assertTrue(error_fails_upload(notice('duplicate_key', 'ERROR', filename='location_groups.txt')))

    def test_flex_fatal_codes_fail(self):
        self.assertTrue(error_fails_upload(notice('invalid_geometry', 'ERROR', filename='trips.txt')))

    def test_non_flex_downgradable_codes_do_not_fail(self):
        self.assertFalse(error_fails_upload(
            notice('decreasing_or_equal_stop_time_distance', 'ERROR', filename='stop_times.txt')))

    def test_a_downgradable_code_in_flex_data_still_fails(self):
        # is_flex wins over the downgrade list, as in the original flex validator
        self.assertTrue(error_fails_upload(
            notice('decreasing_or_equal_stop_time_distance', 'ERROR', filename='locations.geojson')))

    def test_other_errors_fail(self):
        self.assertTrue(error_fails_upload(notice('foreign_key_violation', 'ERROR', childFilename='stops.txt')))

    def test_unreadable_feeds_fail(self):
        self.assertTrue(error_fails_upload({**notice('i_o_error', 'ERROR'), 'feedUnreadable': True}))


class TestNoticeOutcome(unittest.TestCase):

    def test_outcomes(self):
        self.assertEqual(notice_outcome(notice('duplicate_key', 'ERROR', filename='location_groups.txt')),
                         FAILS_UPLOAD)
        self.assertEqual(
            notice_outcome(notice('decreasing_or_equal_stop_time_distance', 'ERROR', filename='stop_times.txt')),
            DOWNGRADED)
        self.assertEqual(notice_outcome(notice('expired_calendar', 'WARNING')), WARNING)
        self.assertEqual(notice_outcome(notice('unknown_file', 'INFO')), INFO)


class TestValidationReport(unittest.TestCase):

    def setUp(self):
        self.report = ValidationReport(
            feed_name='feed.zip',
            is_valid=False,
            mobility_data_notices=[notice('unknown_file', 'INFO', filename='x.txt'),
                                   notice('duplicate_key', 'ERROR', filename='location_groups.txt')],
            validator_version='8.0.1')

    def test_lists_every_notice_with_its_source_and_outcome_worst_first(self):
        notices = self.report.to_json()['notices']

        self.assertEqual([(n['code'], n['source'], n['outcome']) for n in notices], [
            ('duplicate_key', 'mobilitydata', FAILS_UPLOAD),
            ('unknown_file', 'mobilitydata', INFO),
        ])

    def test_summarizes(self):
        summary = self.report.summary

        self.assertFalse(summary['valid'])
        self.assertEqual(summary['feed'], 'feed.zip')
        self.assertEqual(summary['gtfsValidatorVersion'], '8.0.1')
        self.assertEqual(summary['codesByOutcome'], {FAILS_UPLOAD: 1, DOWNGRADED: 0, WARNING: 0, INFO: 1})

    def test_renders_html_with_escaped_values(self):
        report = ValidationReport(feed_name='feed.zip', is_valid=False,
                                  mobility_data_notices=[notice('foreign_key_violation', 'ERROR', fieldValue='<x>')])
        page = report.to_html()

        self.assertIn('Failed', page)
        self.assertIn('foreign_key_violation', page)
        self.assertIn('&lt;x&gt;', page)
        self.assertNotIn('<x>', page)

    def test_zips_the_reports_with_mobility_datas_own(self):
        mobility_data_dir = tempfile.mkdtemp()
        try:
            for name in ['report.json', 'report.html']:
                with open(os.path.join(mobility_data_dir, name), 'w') as f:
                    f.write('{}')
            self.report.mobility_data_dir = mobility_data_dir

            with zipfile.ZipFile(io.BytesIO(self.report.to_zip())) as archive:
                names = sorted(archive.namelist())
                report = json.loads(archive.read('report.json'))
        finally:
            shutil.rmtree(mobility_data_dir)

        self.assertEqual(names, ['mobilitydata/report.html', 'mobilitydata/report.json', 'report.html', 'report.json'])
        self.assertEqual(len(report['notices']), 2)


if __name__ == '__main__':
    unittest.main()
