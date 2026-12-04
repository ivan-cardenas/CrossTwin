"""The OGC API - Processes job table and the bearer tokens of machine clients.

pygeoapi's PostgreSQL job manager reads and writes a table named ``jobs`` with a
fixed set of columns (pygeoapi/process/manager/postgresql.py::get_table_model).
Django owns that table here, so it is created by a migration and exists in the
test database; pygeoapi only finds it already there. The columns below the
marker are CrossTwin's own (nullable, never touched by pygeoapi): the
reproducibility record of a job (which inputs, which process version, who asked).
"""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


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


class ApiToken(models.Model):
    """A bearer token a staff user's script sends as ``Authorization: Bearer <token>`` (API Strategie API-13).

    Only the SHA-256 of the token is stored: the token itself is shown once, by
    ``manage.py ogc_token create``, and cannot be recovered. A token acts as its
    user (staff-only operations need a staff user) and, not being a cookie, needs
    no CSRF token. It is accepted only at /ogc/v1.
    """
    PREFIX = 'ct_'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='ogc_tokens')
    name = models.CharField(max_length=100, help_text='What the token is for (script, machine)')
    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    token_start = models.CharField(max_length=12, editable=False, help_text='First characters, to tell tokens apart')
    created = models.DateTimeField(auto_now_add=True)
    expires = models.DateTimeField(null=True, blank=True, help_text='Empty = never expires')
    last_used = models.DateTimeField(null=True, blank=True)
    revoked = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created']

    def __str__(self):
        return f'{self.token_start}... {self.name} ({self.user})'

    @staticmethod
    def hash(raw):
        return hashlib.sha256(raw.encode('utf8')).hexdigest()

    @classmethod
    def issue(cls, user, name, days=None):
        """Create a token; returns ``(row, raw token)``. ``days`` None/0 = no expiry."""
        raw = cls.PREFIX + secrets.token_urlsafe(32)
        expires = timezone.now() + timedelta(days=days) if days else None
        row = cls.objects.create(user=user, name=name, token_hash=cls.hash(raw), token_start=raw[:8], expires=expires)
        return row, raw

    def usable(self, now=None):
        now = now or timezone.now()
        return (not self.revoked and self.user.is_active
                and (self.expires is None or self.expires > now))
