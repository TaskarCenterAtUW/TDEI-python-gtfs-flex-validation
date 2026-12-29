import unittest
from unittest.mock import MagicMock, patch
from src.gtfx_flex_validator import GTFSFlexValidator
import python_ms_core


class TestGTFSFlexValidator(unittest.TestCase):

    @patch('src.gtfx_flex_validator.Settings')
    @patch('src.gtfx_flex_validator.Core')
    def setUp(self, mock_core, mock_settings):
        mock_settings.return_value.request_subscription = 'test_subscription'
        mock_settings.return_value.request_topic_name = 'test_request_topic'
        mock_settings.return_value.response_topic_name = 'test_response_topic'
        mock_settings.return_value.max_concurrent_messages = 10
        mock_settings.return_value.get_unique_id.return_value = '123'

        mock_core.return_value.get_topic.return_value = MagicMock()
        mock_core.return_value.get_storage_client.return_value = MagicMock()

        self.validator = GTFSFlexValidator()
        self.validator.storage_client = MagicMock()
        self.validator.container_name = 'test_container'

    def test_init_configures_process_callback_execution(self):
        import os
        self.assertEqual(os.environ.get('TOPIC_CALLBACK_EXECUTION_MODE'), 'process')
        self.assertEqual(os.environ.get('TOPIC_CALLBACK_PROCESS_START_METHOD'), 'fork')
        self.assertEqual(os.environ.get('TOPIC_CALLBACK_PROCESS_FALLBACK_MODE'), 'error')

    @patch('src.gtfx_flex_validator.QueueMessage')
    @patch('src.gtfx_flex_validator.FileUploadMsg')
    def test_subscribe_with_valid_message(self, mock_request_message, mock_queue_message):
        mock_message = MagicMock()
        mock_queue_message.to_dict.return_value = {'messageId': '1234'}
        mock_request_message.from_dict.return_value = mock_request_message
        self.validator.process_message = MagicMock()

        self.validator.subscribe()
        callback = self.validator.request_topic.subscribe.call_args[1]['callback']
        callback(mock_message)

        self.validator.process_message.assert_called_once_with(mock_request_message)

    @patch('src.gtfx_flex_validator.GTFSFlexValidation')
    def test_process_message_passes_report_to_send_status(self, mock_gtfs_flex_validation):
        mock_request_message = MagicMock()
        mock_request_message.data.file_upload_path = 'test_dataset_url'
        instance = mock_gtfs_flex_validation.return_value
        instance.validate.return_value = (True, 'Validation successful')
        instance.report = MagicMock()
        instance.report_url = 'https://blob/report.zip'
        self.validator.send_status = MagicMock()

        self.validator.process_message(mock_request_message)

        self.validator.send_status.assert_called_once_with(
            valid=True, upload_message=mock_request_message, validation_message='Validation successful',
            report=instance.report, report_url='https://blob/report.zip')

    @patch('src.gtfx_flex_validator.GTFSFlexValidation')
    def test_process_message_reports_failure(self, mock_gtfs_flex_validation):
        mock_request_message = MagicMock()
        mock_request_message.data.file_upload_path = 'test_dataset_url'
        instance = mock_gtfs_flex_validation.return_value
        instance.validate.return_value = (False, 'Validation error')
        instance.report = None
        instance.report_url = None
        self.validator.send_status = MagicMock()

        self.validator.process_message(mock_request_message)

        self.validator.send_status.assert_called_once_with(
            valid=False, upload_message=mock_request_message, validation_message='Validation error',
            report=None, report_url=None)

    @patch('src.gtfx_flex_validator.GTFSFlexValidation')
    def test_process_message_when_exception_is_raised(self, mock_gtfs_flex_validation):
        mock_request_message = MagicMock()
        mock_request_message.data.file_upload_path = 'test_dataset_url'
        self.validator.send_status = MagicMock()
        mock_gtfs_flex_validation.side_effect = Exception('Some error occurred')

        self.validator.process_message(mock_request_message)

        self.validator.send_status.assert_called_once_with(
            valid=False, upload_message=mock_request_message, validation_message='Some error occurred')

    @patch('src.gtfx_flex_validator.QueueMessage')
    def test_send_status_includes_report_url_and_summary(self, mock_queue_message):
        mock_request_message = MagicMock()
        mock_request_message.data.file_upload_path = 'path/feed.zip'
        mock_request_message.data.user_id = 'u'
        mock_request_message.data.tdei_project_group_id = 'g'
        mock_request_message.messageId = '1234'
        report = MagicMock()
        report.summary = {'valid': True}
        report.validator_version = '8.0.1'

        self.validator.send_status(
            valid=True, upload_message=mock_request_message, validation_message='ok',
            report=report, report_url='https://blob/report.zip')

        payload = mock_queue_message.data_from.call_args[0][0]
        data = payload['data']
        self.assertEqual(data['report_url'], 'https://blob/report.zip')
        self.assertEqual(data['report_summary'], {'valid': True})
        self.assertEqual(data['package']['gtfs-validator'], '8.0.1')
        self.assertEqual(data['package']['python-ms_core'], python_ms_core.__version__)
        self.validator.core.get_topic.return_value.publish.assert_called_once()


if __name__ == '__main__':
    unittest.main()
