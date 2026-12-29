import os
import json
import uuid
import shutil
import logging
import traceback
import urllib.parse
from pathlib import Path
from typing import Any, Optional
from .config import Settings
from .mobility_data_validator import MobilityDataValidator
from .validation_report import ValidationReport, error_fails_upload

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
# Path used for download file generation.
DOWNLOAD_FILE_PATH = f'{Path.cwd()}/downloads'

logging.basicConfig()
logger = logging.getLogger('FLEX_VALIDATION')
logger.setLevel(logging.INFO)


class FeedDownloadError(Exception):
    pass


class GTFSFlexValidation:
    def __init__(self, file_path=None, storage_client=None, prefix=None):
        self.settings = Settings()
        self.container_name = self.settings.storage_container_name
        self.storage_client = storage_client
        self.file_path = file_path
        self.file_relative_path = file_path.split('/')[-1]
        self.client = self.storage_client.get_container(container_name=self.container_name)
        self.prefix = prefix if prefix else self.settings.get_unique_id()
        self.report: Optional[ValidationReport] = None
        self.report_url: Optional[str] = None

    # Facade function to validate the file
    def validate(self) -> tuple[bool, str]:
        return self.is_gtfs_flex_valid()

    def is_gtfs_flex_valid(self) -> tuple[bool, str]:
        is_valid = False
        validation_message = ''
        root, ext = os.path.splitext(self.file_relative_path)
        if ext and ext.lower() == '.zip':
            downloaded_file_path = self.download_single_file(self.file_path)
            logger.info(f' Downloaded file path: {downloaded_file_path}')
            download_folder = os.path.dirname(downloaded_file_path)
            try:
                # MobilityData writes into the download folder, so cleaning it removes its output too
                is_valid, validation_message, self.report = self.check_feed(
                    downloaded_file_path, self.file_relative_path,
                    os.path.join(download_folder, 'mobilitydata'))
                self.report_url = self.upload_report(self.report)
            finally:
                GTFSFlexValidation.clean_up(download_folder)
        else:
            logger.error(f' Failed to validate because unknown file format')

        return is_valid, validation_message

    @classmethod
    def check_feed(cls, zip_path: str, feed_name: str, output_dir: str) -> tuple[bool, str, ValidationReport]:
        """
        Validates a feed zip on disk with MobilityData's validator (writing its reports to output_dir),
        then applies TDEI's flex rules (flex_config.py): errors in flex data and flex-fatal codes fail
        the upload; some non-flex errors are downgraded to warnings. Returns whether it passes, the
        errors that failed it as JSON, and the report. The service and scripts/validate_feed.py both use it.
        """
        validation_message = ''
        result = MobilityDataValidator(zip_file=zip_path, output_dir=output_dir).validate()

        validation_errors = cls.parse_validation_errors(result.error)
        validation_info = cls.parse_validation_errors(result.info)
        mobility_data_notices = list(validation_info) if isinstance(validation_info, list) \
            else list(validation_errors) if isinstance(validation_errors, list) else []

        # Every error fails the upload unless flex_config.py downgrades it (see validation_report.error_fails_upload)
        if validation_errors is None or isinstance(validation_errors, list):
            failing_errors = [error for error in (validation_errors or []) if error_fails_upload(error)]
        else:
            # An error that isn't a list of notices can't be judged, so it fails the upload
            failing_errors = validation_errors
        is_valid = not failing_errors
        if failing_errors:
            validation_message = cls.format_validation_errors(failing_errors)
            logger.error(f' Error While Validating File: {validation_message}')

        report = ValidationReport(
            feed_name=feed_name,
            is_valid=bool(is_valid),
            mobility_data_notices=mobility_data_notices,
            validator_version=getattr(result, 'validator_version', None),
            mobility_data_dir=getattr(result, 'output_dir', None),
        )
        return is_valid, validation_message, report

    def report_blob_name(self) -> Optional[str]:
        """
        Where the report goes: next to the uploaded feed, e.g. `a/b/feed.zip` ->
        `a/b/feed-validation-report-1a2b3c4d.zip`. Uploads can't overwrite, so each report
        gets its own name, in case a feed is validated again.
        """
        path = urllib.parse.unquote(urllib.parse.urlparse(self.file_path or '').path).lstrip('/')
        container_prefix = f'{self.container_name}/'
        if self.container_name and path.startswith(container_prefix):
            path = path[len(container_prefix):]
        if not path:
            return None
        root, _ = os.path.splitext(path)
        return f'{root}-validation-report-{uuid.uuid4().hex[:8]}.zip'

    def upload_report(self, report: ValidationReport) -> Optional[str]:
        """Uploads the report zip, and returns its URL, or None if it couldn't be uploaded."""
        name = self.report_blob_name()
        container = getattr(self, 'client', None)
        if not name or container is None:
            return None
        try:
            report_file = container.create_file(name)
            report_file.upload(report.to_zip())
            url = report_file.get_remote_url()
            logger.info(f' Validation report uploaded to: {url}')
            return url
        except Exception as e:
            traceback.print_exc()
            logger.error(f' Could not upload the validation report: {e}')
            return None

    @staticmethod
    def parse_validation_errors(errors: Any) -> Any:
        if isinstance(errors, str):
            try:
                return json.loads(errors)
            except json.JSONDecodeError:
                return errors

        return errors

    @staticmethod
    def format_validation_errors(errors: Any) -> str:
        if isinstance(errors, str):
            return errors

        return json.dumps(errors, default=str)

    # Downloads the file to local folder of the server.
    # file_upload_path is the fullUrl of where the file is uploaded.
    def download_single_file(self, file_upload_path=None) -> str:
        is_exists = os.path.exists(DOWNLOAD_FILE_PATH)
        if not is_exists:
            os.makedirs(DOWNLOAD_FILE_PATH)
        unique_folder = self.prefix
        dl_folder_path = os.path.join(DOWNLOAD_FILE_PATH, unique_folder)

        os.makedirs(dl_folder_path, exist_ok=True)

        file = self.storage_client.get_file_from_url(self.container_name, file_upload_path)
        try:
            if file.file_path:
                file_path = os.path.basename(file.file_path)
                with open(f'{dl_folder_path}/{file_path}', 'wb') as blob:
                    blob.write(file.get_stream())
                logger.info(f' File downloaded to location: {dl_folder_path}/{file_path}')
                return f'{dl_folder_path}/{file_path}'
            else:
                logger.info(' File not found!')
                raise Exception('File not found!')
        except Exception as e:
            traceback.print_exc()
            logger.error(e)
            raise e

    @staticmethod
    def clean_up(path):
        if not path or not os.path.exists(path):
            return
        if os.path.isfile(path):
            logger.info(f' Removing File: {path}')
            os.remove(path)
        else:
            logger.info(f' Removing Folder: {path}')
            shutil.rmtree(path, ignore_errors=False)
