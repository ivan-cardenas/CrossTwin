"""The OGC API - Processes job table.

pygeoapi's PostgreSQL job manager reads and writes a table named ``jobs`` with a
fixed set of columns (pygeoapi/process/manager/postgresql.py::get_table_model).
Django owns that table here, so it is created by a migration and exists in the
test database; pygeoapi only finds it already there. The columns below the
marker are CrossTwin's own (nullable, never touched by pygeoapi): the
reproducibility record of a job (which inputs, which process version, who asked).
"""
from django.conf import settings
from django.db import models


class Job(models.Model):
    # -- pygeoapi's columns (names and types as its Table definition) --
    identifier = models.CharField(max_length=64, primary_key=True)
    type = models.CharField(max_length=32, db_default='process')
    process_id = models.CharField(max_length=128)
    created = models.DateTimeField(null=True, blank=True)
    started = models.DateTimeField(null=True, blank=True)
    finished = models.DateTimeField(null=True, blank=True)
    updated = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=32)
    location = models.TextField(null=True, blank=True)
    mimetype = models.CharField(max_length=128, null=True, blank=True)
    message = models.TextField(null=True, blank=True)
    progress = models.IntegerField(default=0)
    output = models.BinaryField(null=True, blank=True, help_text="The job's result (JSON), stored by pygeoapi")
    # -- CrossTwin's: what produced the result --
    process_version = models.CharField(max_length=20, blank=True, db_default='', help_text='Version of the process description that ran')
    inputs = models.JSONField(null=True, blank=True, help_text='The inputs the job was submitted with')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.DO_NOTHING,
                                     db_constraint=False, related_name='+', help_text='The staff user who submitted it')

    class Meta:
        db_table = 'jobs'
        ordering = ['-created']

    def __str__(self):
        return f'{self.process_id} {self.identifier} ({self.status})'
