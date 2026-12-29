import os
import json
import shutil
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from src.gtfs_flex_validation import GTFSFlexValidation

DOWNLOAD_FILE_PATH = f'{Path.cwd()}/downloads'


def notice(code, severity, **sample):
    return {'code': code, 'severity': severity, 'totalNotices': 1, 'sampleNotices': [sample] if sample else []}


def md_result(error=None, info=None, version='8.0.1', output_dir=None):
    result = MagicMock()
    result.error = error
    result.info = info if info is not None else (error or [])
    result.validator_version = version
    result.output_dir = output_dir
    return result


def make_validator(file_relative_path='feed.zip'):
    with patch.object(GTFSFlexValidation, '__init__', return_value=None):
        validator = GTFSFlexValidation()
    validator.file_path = f'gtfsflex/tests/{file_relative_path}'
    validator.file_relative_path = file_relative_path
    validator.container_name = 'gtfsflex'
    validator.client = MagicMock()
    validator.settings = MagicMock()
    validator.report = None
    validator.report_url = None
    return validator


class TestCheckFeed(unittest.TestCase):

    @patch('src.gtfs_flex_validation.MobilityDataValidator')
    def test_error_in_flex_data_fails_the_upload(self, mock_validator):
        mock_validator.return_value.validate.return_value = md_result(
            error=[notice('duplicate_key', 'ERROR', filename='location_groups.txt')])

        is_valid, message, report = GTFSFlexValidation.check_feed('feed.zip', 'feed.zip', '/out')

        self.assertFalse(is_valid)
        self.assertIn('duplicate_key', message)
        self.assertFalse(report.summary['valid'])

    @patch('src.gtfs_flex_validation.MobilityDataValidator')
    def test_downgradable_non_flex_error_passes(self, mock_validator):
        mock_validator.return_value.validate.return_value = md_result(
            error=[notice('decreasing_or_equal_stop_time_distance', 'ERROR', filename='stop_times.txt')])

        is_valid, message, report = GTFSFlexValidation.check_feed('feed.zip', 'feed.zip', '/out')

        self.assertTrue(is_valid)
        self.assertEqual(message, '')

    @patch('src.gtfs_flex_validation.MobilityDataValidator')
    def test_flex_fatal_code_fails(self, mock_validator):
        mock_validator.return_value.validate.return_value = md_result(
            error=[notice('invalid_geometry', 'ERROR', filename='trips.txt')])

        is_valid, _, _ = GTFSFlexValidation.check_feed('feed.zip', 'feed.zip', '/out')

        self.assertFalse(is_valid)

    @patch('src.gtfs_flex_validation.MobilityDataValidator')
    def test_no_errors_passes(self, mock_validator):
        mock_validator.return_value.validate.return_value = md_result(
            error=None, info=[notice('expired_calendar', 'WARNING')])

        is_valid, message, report = GTFSFlexValidation.check_feed('feed.zip', 'feed.zip', '/out')

        self.assertTrue(is_valid)
        self.assertEqual(message, '')
        self.assertEqual(report.validator_version, '8.0.1')
        self.assertEqual([n['code'] for n in report.notices], ['expired_calendar'])


class TestValidate(unittest.TestCase):

    @patch('src.gtfs_flex_validation.MobilityDataValidator')
    def test_validate_runs_md_uploads_report_and_returns_result(self, mock_validator):
        mock_validator.return_value.validate.return_value = md_result(
            error=[notice('foreign_key_violation', 'ERROR', childFilename='stops.txt')])
        validator = make_validator('feed.zip')
        report_file = MagicMock()
        report_file.get_remote_url.return_value = 'https://blob/gtfsflex/tests/feed-validation-report-abcd1234.zip'
        validator.client.create_file.return_value = report_file
        validator.download_single_file = MagicMock(
            return_value=os.path.join(DOWNLOAD_FILE_PATH, 'p', 'feed.zip'))
        validator.clean_up = MagicMock()

        is_valid, message = validator.validate()

        self.assertFalse(is_valid)
        self.assertIn('foreign_key_violation', message)
        self.assertIsNotNone(validator.report)
        self.assertEqual(validator.report_url,
                         'https://blob/gtfsflex/tests/feed-validation-report-abcd1234.zip')
        report_file.upload.assert_called_once()

    def test_non_zip_is_invalid(self):
        validator = make_validator('feed.txt')
        validator.download_single_file = MagicMock()

        is_valid, _ = validator.validate()

        self.assertFalse(is_valid)
        validator.download_single_file.assert_not_called()


class TestReportUpload(unittest.TestCase):

    def test_report_blob_name_is_next_to_the_feed(self):
        validator = make_validator('feed.zip')
        validator.file_path = 'gtfsflex/tdei/a/feed.zip'
        name = validator.report_blob_name()
        self.assertTrue(name.startswith('tdei/a/feed-validation-report-'))
        self.assertTrue(name.endswith('.zip'))

    def test_upload_report_returns_none_without_a_container(self):
        validator = make_validator('feed.zip')
        validator.client = None
        self.assertIsNone(validator.upload_report(MagicMock()))


class TestHelpers(unittest.TestCase):

    def test_parse_validation_errors_reads_json_text(self):
        self.assertEqual(GTFSFlexValidation.parse_validation_errors('[{"code": "X", "sampleNotices": []}]'),
                         [{'code': 'X', 'sampleNotices': []}])

    def test_parse_validation_errors_passes_through_lists(self):
        value = [{'code': 'X'}]
        self.assertIs(GTFSFlexValidation.parse_validation_errors(value), value)

    def test_format_validation_errors_serializes_as_json_text(self):
        message = GTFSFlexValidation.format_validation_errors([{'code': 'X'}])
        self.assertEqual(json.loads(message), [{'code': 'X'}])
        self.assertFalse(message.startswith('"'))

    def test_clean_up_ignores_a_missing_path(self):
        GTFSFlexValidation.clean_up(f'{DOWNLOAD_FILE_PATH}/does-not-exist')  # must not raise


class TestInit(unittest.TestCase):

    @patch('src.gtfs_flex_validation.Settings')
    def test_initialization_generates_a_prefix(self, mock_settings):
        mock_storage_client = MagicMock()
        mock_settings.return_value.storage_container_name = 'test_container'
        mock_settings.return_value.get_unique_id.return_value = 'unique_prefix'

        validator = GTFSFlexValidation(file_path='path/to/file.zip', storage_client=mock_storage_client, prefix=None)

        self.assertEqual(validator.file_relative_path, 'file.zip')
        self.assertEqual(validator.container_name, 'test_container')
        self.assertEqual(validator.prefix, 'unique_prefix')
        self.assertIsNone(validator.report)
        self.assertIsNone(validator.report_url)

    @patch('src.gtfs_flex_validation.Settings')
    def test_initialization_with_prefix(self, mock_settings):
        mock_settings.return_value.storage_container_name = 'test_container'

        validator = GTFSFlexValidation(file_path='path/to/file.zip', storage_client=MagicMock(), prefix='custom')

        self.assertEqual(validator.prefix, 'custom')
        mock_settings.return_value.get_unique_id.assert_not_called()


class TestDownload(unittest.TestCase):

    def setUp(self):
        os.makedirs(DOWNLOAD_FILE_PATH, exist_ok=True)

    def test_download_single_file_writes_the_feed(self):
        validator = make_validator('feed.zip')
        validator.prefix = 'test-prefix'
        file = MagicMock()
        file.file_path = 'feed.zip'
        file.get_stream.return_value = b'content'
        validator.storage_client = MagicMock()
        validator.storage_client.get_file_from_url.return_value = file

        path = validator.download_single_file(file_upload_path='mock')

        self.assertEqual(path, f'{DOWNLOAD_FILE_PATH}/test-prefix/feed.zip')
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), b'content')
        shutil.rmtree(f'{DOWNLOAD_FILE_PATH}/test-prefix', ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
