# DigitalTwin/test_runner.py
from django.test.runner import DiscoverRunner
from django.contrib.gis.db.backends.postgis.base import DatabaseWrapper
import psycopg


EXTENSIONS = [
    "postgis",
    "postgis_raster",
    "postgis_topology",
    "fuzzystrmatch",
]


def _patched_prepare_database(self):
    """
    Replace the PostGIS backend's prepare_database so it does NOT try to
    CREATE EXTENSION postgis — our runner handles that before Django touches
    the DB. Without this patch Django recreates the DB bare and tries to
    install extensions itself, failing on non-superuser accounts.
    """
    pass  # intentionally empty


SLOW_TAG = "slow"


class PostGISTestRunner(DiscoverRunner):
    """
    Test classes tagged @tag("slow") (whole-pipeline tests: neighbourhood generation, network accessibility,
    price-model fits, ...) are left out unless --slow is given or the tag is asked for (--tag slow). Run them
    before a commit: `manage.py test --slow --parallel 12 ...`.
    """

    def __init__(self, *args, slow=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.include_slow = slow or SLOW_TAG in self.tags
        if not self.include_slow:
            self.exclude_tags.add(SLOW_TAG)

    @classmethod
    def add_arguments(cls, parser):
        super().add_arguments(parser)
        parser.add_argument("--slow", action="store_true",
                            help=f"Also run the tests tagged '{SLOW_TAG}' (left out by default).")

    def run_tests(self, test_labels, **kwargs):
        if not self.include_slow:
            print(f"  [TestRunner] Tests tagged '{SLOW_TAG}' are skipped; add --slow to run them.")
        return super().run_tests(test_labels, **kwargs)

    def _get_db_settings(self):
        from django.conf import settings
        return settings.DATABASES['default']

    def _get_connection_params(self, db):
        return {
            'host':     db.get('HOST', 'localhost'),
            'port':     int(db.get('PORT', 5432)),
            'user':     db.get('USER', 'postgres'),
            'password': db.get('PASSWORD', ''),
        }

    def _get_test_db_name(self, db):
        """
        Return the exact test DB name — respecting explicit TEST.NAME.
        Do NOT add 'test_' prefix here; Django does that automatically
        when TEST.NAME is not set. Since we set TEST.NAME explicitly,
        use it as-is.
        """
        return db.get('TEST', {}).get('NAME') or f"test_{db['NAME']}"

    def _install_extensions(self, dbname, params):
        with psycopg.connect(dbname=dbname, autocommit=True, **params) as conn:
            with conn.cursor() as cur:
                for ext in EXTENSIONS:
                    try:
                        cur.execute(f"CREATE EXTENSION IF NOT EXISTS {ext}")
                        print(f"  [TestRunner] Extension '{ext}' ready.")
                    except psycopg.errors.InsufficientPrivilege:
                        print(f"  [TestRunner] WARNING: No permission for '{ext}'. "
                              f"Ask your DBA: CREATE EXTENSION {ext} ON {dbname};")
                    except Exception as e:
                        print(f"  [TestRunner] WARNING: Could not create '{ext}': {e}")

    def setup_databases(self, **kwargs):
        db     = self._get_db_settings()
        params = self._get_connection_params(db)
        test_db = self._get_test_db_name(db)

        # --- Step 1: Create the test DB if it doesn't exist ---
        with psycopg.connect(dbname='postgres', autocommit=True, **params) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (test_db,))
                if not cur.fetchone():
                    print(f"\n  [TestRunner] Creating '{test_db}'...")
                    cur.execute(f'CREATE DATABASE "{test_db}"')
                else:
                    print(f"\n  [TestRunner] '{test_db}' exists, reusing.")

        # --- Step 2: Install extensions BEFORE Django runs migrations ---
        self._install_extensions(test_db, params)

        # --- Step 3: Patch PostGIS backend to skip its own CREATE EXTENSION ---
        # This prevents Django from wiping our work when it calls prepare_database()
        DatabaseWrapper.prepare_database = _patched_prepare_database

        # --- Step 4: Worker clones for --parallel ---
        # Django clones test_<db> into test_<db>_1..N for the workers, and with --keepdb it reuses a clone
        # that already exists. Reusing is what makes a parallel run start fast (a clone takes 5-10 s), but a
        # clone made before the last migration has an old schema: drop only those, Django re-clones them
        # from the migrated template. Extensions come along with the template.
        if self.parallel > 1:
            self._drop_stale_clones(test_db, params)

        # --- Step 5: Hand off to Django ---
        return super().setup_databases(**kwargs)

    def _drop_stale_clones(self, test_db, params):
        from django.db.migrations.loader import MigrationLoader

        on_disk = set(MigrationLoader(None, ignore_no_migrations=True).disk_migrations)
        with psycopg.connect(dbname='postgres', autocommit=True, **params) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT datname FROM pg_database WHERE datname ~ %s", (f"^{test_db}_[0-9]+$",))
                clones = [name for (name,) in cur.fetchall()]
                for name in clones:
                    try:
                        with psycopg.connect(dbname=name, **params) as clone, clone.cursor() as c:
                            c.execute("SELECT app, name FROM django_migrations")
                            applied = set(c.fetchall())
                    except psycopg.Error:
                        applied = set()
                    if on_disk - applied:
                        cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
                        print(f"  [TestRunner] Dropped worker clone '{name}' (missing migrations): it is cloned again.")
