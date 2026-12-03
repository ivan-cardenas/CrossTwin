"""Shared plumbing of the CrossTwin processors.

A processor declares ``metadata_def`` (built with :func:`process_metadata`) and
implements ``compute(inputs) -> dict``. ``execute`` validates the inputs against
the declared JSON Schemas, runs ``compute``, and stamps the result with its
provenance (process id, process version, code commit) so a stored result can be
traced back to the method that produced it.
"""
import json
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from pygeoapi.process.base import BaseProcessor

from ogcapi.config import API_VERSION

# Version of every process description. Bump it when a process's inputs, outputs
# or equations change, so results of different versions are told apart.
PROCESS_VERSION = '1.0.0'


def process_metadata(pid, title, description, keywords, inputs, outputs, example,
                     job_control=('sync-execute',)):
    base = f"{settings.OGC_API_BASE_URL}/v{API_VERSION.split('.')[0]}"
    return {
        'version': PROCESS_VERSION,
        'id': pid,
        'title': {'en': title},
        'description': {'en': description},
        'jobControlOptions': list(job_control),
        'outputTransmission': ['value'],
        'keywords': keywords,
        'links': [{'type': 'application/geo+json', 'rel': 'describedby', 'title': 'Catalogue record',
                   'href': f'{base}/collections/catalogue/items/process-{pid}'}],
        'inputs': inputs,
        'outputs': outputs,
        'example': example,
    }


def literal(title, description, schema, required=False):
    """One input description; ``schema`` is the JSON Schema the value is validated against."""
    return {'title': title, 'description': description, 'schema': schema,
            'minOccurs': 1 if required else 0, 'maxOccurs': 1}


def json_output(title, description):
    return {'title': title, 'description': description,
            'schema': {'type': 'object', 'contentMediaType': 'application/json'}}


def to_plain_json(value):
    """Round-trip through JSON so the result holds only JSON types (Decimal, dates, ...)."""
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder, default=str))


@lru_cache(maxsize=1)
def _code_state():
    """(commit, dirty) of the running code; commit is None when git is unavailable. Read once per process."""
    import subprocess
    root = Path(__file__).resolve().parents[2]

    def git(*args):
        try:
            return subprocess.check_output(['git', *args], cwd=root, stderr=subprocess.DEVNULL, text=True).strip()
        except (subprocess.CalledProcessError, FileNotFoundError):
            return None

    commit = git('rev-parse', '--short', 'HEAD')
    status = git('status', '--porcelain', '--untracked-files=no')
    return commit, bool(status) if status is not None else None


def provenance(metadata, inputs):
    """What produced a result: the process and its version, the code (commit, uncommitted changes) and the inputs."""
    commit, dirty = _code_state()
    return {'process': metadata['id'], 'version': metadata['version'],
            'crosstwin_commit': commit, 'uncommitted_changes': dirty, 'inputs': inputs}


class CrossTwinProcessor(BaseProcessor):
    metadata_def = None   # set by the subclass

    def __init__(self, processor_def):
        import copy

        # A copy: pygeoapi appends 'async-execute' to the jobControlOptions list it describes, which
        # would otherwise change the class-level definition for every later request.
        super().__init__(processor_def, copy.deepcopy(self.metadata_def))
        self.supports_outputs = True

    def compute(self, inputs):
        raise NotImplementedError

    @classmethod
    def documented_functions(cls):
        """The functions whose docstrings list the process's ``DAG edges:`` (for its catalogue record)."""
        return []

    def validate(self, data):
        """The inputs checked against the declared schemas; ValueError with a readable message."""
        import jsonschema

        declared = self.metadata['inputs']
        unknown = sorted(set(data) - set(declared))
        if unknown:
            raise ValueError(f"Unknown input(s): {', '.join(unknown)}; "
                             f"allowed: {', '.join(sorted(declared))}")
        for name, spec in declared.items():
            if name not in data:
                if spec['minOccurs'] >= 1:
                    raise ValueError(f"Missing required input '{name}'")
                continue
            try:
                jsonschema.validate(data[name], spec['schema'])
            except jsonschema.ValidationError as exc:
                raise ValueError(f"Invalid input '{name}': {exc.message}")
        return dict(data)

    def execute(self, data, outputs=None):
        inputs = self.validate(data or {})
        result = self.compute(inputs)
        return 'application/json', to_plain_json({**result, 'provenance': provenance(self.metadata, inputs)})
