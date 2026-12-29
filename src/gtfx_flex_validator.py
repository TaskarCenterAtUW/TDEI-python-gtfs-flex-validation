import os
import gc
import logging
import threading
import urllib.parse
from pathlib import Path
from typing import Optional
from .config import Settings
from python_ms_core import Core
from .models.file_upload_msg import FileUploadMsg
from .gtfs_flex_validation import GTFSFlexValidation
from .validation_report import ValidationReport
from python_ms_core.core.queue.models.queue_message import QueueMessage

logging.basicConfig()
logger = logging.getLogger('FLEX_VALIDATOR')
logger.setLevel(logging.INFO)

DOWNLOAD_FILE_PATH = f'{Path.cwd()}/downloads'

class GTFSFlexValidator:
    _settings = Settings()

    def __init__(self):
        # Keep Service Bus receiver and lock renewal in the parent process while
        # long-running validation work runs in a Linux forked child process.
        os.environ['TOPIC_CALLBACK_EXECUTION_MODE'] = 'process'
        os.environ['TOPIC_CALLBACK_PROCESS_START_METHOD'] = 'fork'
        os.environ['TOPIC_CALLBACK_PROCESS_FALLBACK_MODE'] = 'error'
        self.core = Core()
        self.settings = Settings()
        self._subscription_name = self.settings.request_subscription
        self.request_topic = self.core.get_topic(topic_name=self.settings.request_topic_name,
                                                 max_concurrent_messages=self.settings.max_concurrent_messages)
        self.logger = self.core.get_logger()
        self.storage_client = self.core.get_storage_client()
        self.listening_thread = threading.Thread(target=self.subscribe)
        self.listening_thread.start()

    def subscribe(self) -> None:
        # Process the incoming message
        def process(message) -> None:
            if message is not None:
                gtfs_upload_message = QueueMessage.to_dict(message)
                upload_msg = FileUploadMsg.from_dict(gtfs_upload_message)
                logger.info(upload_msg)
                self.process_message(upload_msg)
            else:
                logger.info(' No Message')

        self.request_topic.subscribe(subscription=self._subscription_name, callback=process)

    def process_message(self, upload_msg: FileUploadMsg) -> None:
        try:
            file_upload_path = urllib.parse.unquote(upload_msg.data.file_upload_path)
            logger.info(f' Message ID: {upload_msg.messageId}')
            logger.info(file_upload_path)
            if file_upload_path:
                # Do the validation in the other class
                validator = GTFSFlexValidation(file_path=file_upload_path, storage_client=self.storage_client, prefix=upload_msg.messageId)
                validation = validator.validate()
                self.send_status(
                    valid=validation[0],
                    upload_message=upload_msg,
                    validation_message=validation[1],
                    report=validator.report,
                    report_url=validator.report_url
                )
            else:
                logger.info(' No file Path found in message!')
        except Exception as e:
            logger.error(f' Error processing message: {e}')
            self.send_status(valid=False, upload_message=upload_msg, validation_message=str(e))
        finally:
            folder_to_delete = os.path.join(DOWNLOAD_FILE_PATH, upload_msg.messageId)
            GTFSFlexValidation.clean_up(folder_to_delete)
            gc.collect()


    def send_status(self, valid: bool, upload_message: FileUploadMsg, validation_message: str = '',
                    report: Optional[ValidationReport] = None, report_url: Optional[str] = None) -> None:
        response_message = {
            'file_upload_path': upload_message.data.file_upload_path,
            'user_id': upload_message.data.user_id,
            'tdei_project_group_id': upload_message.data.tdei_project_group_id,
            'success': valid,
            'message': validation_message,
            # The full report (a zip of report.json and report.html), and its summary
            'report_url': report_url,
            'report_summary': report.summary if report else None,
            'package': {
                'python-ms_core': Core.__version__,
                'gtfs-validator': report.validator_version if report else None
            }
        }
        logger.info(
            f' Publishing new message with ID: {upload_message.messageId} with status: {valid} and Message: {validation_message}')
        data = QueueMessage.data_from({
            'messageId': upload_message.messageId,
            'message': 'Validation complete',
            'messageType': upload_message.messageType,
            'data': response_message
        })
        self.send_response(data=data)

    def send_response(self, data: QueueMessage) -> None:
        try:
            response_topic = self.core.get_topic(self.settings.response_topic_name)
            response_topic.publish(data=data)
        except Exception as e:
            logger.error(f'Error sending response: {e}')

    def stop_listening(self):
        self.listening_thread.join(timeout=0)
