"""pygeoapi's PostgreSQL job manager, adapted to CrossTwin.

* Read-only what-ifs (sync-only processes) run without a job: nothing is stored
  for them, so open what-ifs cannot fill the table.
* Async jobs run in a thread that gets its own database connection, closed when
  the job ends.
* Every job row also gets the reproducibility record: inputs, process version
  and the staff user who submitted it (ogcapi.models.Job).
"""
import json
import logging
import threading
from multiprocessing import dummy

from django.db import connections
from pygeoapi.process.manager.postgresql import PostgreSQLManager
from pygeoapi.util import JobStatus, RequestedResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from ogcapi import auth

LOGGER = logging.getLogger(__name__)

_context = threading.local()
# pygeoapi keeps the processor of a submission on the shared manager (self.processor) between
# choosing it and starting the job: one submission at a time, or two requests could swap them.
_submit = threading.Lock()


class CrossTwinManager(PostgreSQLManager):

    def execute_process(self, process_id, data_dict, execution_mode=None, requested_outputs=None,
                        subscriber=None, requested_response=RequestedResponse.raw.value):
        processor = self.get_processor(process_id)
        if 'async-execute' not in processor.metadata.get('jobControlOptions', []):
            return self._execute_untracked(processor, data_dict, requested_outputs, requested_response)
        _context.process_id, _context.inputs = process_id, data_dict
        try:
            with _submit:
                return super().execute_process(process_id, data_dict, execution_mode, requested_outputs,
                                               subscriber, requested_response)
        finally:
            _context.process_id = _context.inputs = None

    def _execute_untracked(self, processor, data_dict, requested_outputs, requested_response):
        """Run a read-only process in the request: no job row. job_id None (the dispatcher drops the Location)."""
        kwargs = {'outputs': requested_outputs} if processor.supports_outputs else {}
        try:
            mimetype, outputs = processor.execute(data_dict, **kwargs)
            status = JobStatus.successful
            if requested_response == RequestedResponse.document.value:
                outputs = {'outputs': [outputs]}
        except Exception as err:
            LOGGER.exception(err)
            mimetype, status = 'application/json', JobStatus.failed
            outputs = {'type': 'InvalidParameterValue', 'code': 'InvalidParameterValue',
                       'description': f'Error executing process: {err}'}
        return None, mimetype, outputs, status, {'Preference-Applied': 'wait'}

    def add_job(self, job_metadata):
        job_id = super().add_job(job_metadata)
        process_id = getattr(_context, 'process_id', None)
        if process_id is not None:
            self._record_provenance(job_id, process_id, getattr(_context, 'inputs', None))
        return job_id

    def _record_provenance(self, job_id, process_id, inputs):
        """Inputs, process version and submitting user, through the manager's own connection (not Django's)."""
        version = self.get_processor(process_id).metadata.get('version', '')
        with Session(self._engine) as session:
            session.execute(
                text('UPDATE jobs SET process_version = :version, inputs = CAST(:inputs AS jsonb), '
                     'requested_by_id = :user WHERE identifier = :id'),
                {'version': version, 'inputs': json.dumps(inputs), 'user': auth.current_user_id(), 'id': job_id})
            session.commit()

    def _execute_handler_async(self, p, job_id, data_dict, requested_outputs=None, subscriber=None,
                               requested_response=RequestedResponse.raw.value):
        args = (p, job_id, data_dict, requested_outputs, subscriber, requested_response)
        dummy.Process(target=self._run_job, args=args).start()
        return 'application/json', None, JobStatus.accepted

    def _run_job(self, *args):
        """The job thread: the sync handler (records success or failure), then release this thread's connections."""
        try:
            self._execute_handler_sync(*args)
        finally:
            connections.close_all()
