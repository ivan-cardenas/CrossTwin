"""Bearer tokens for scripts that call the staff-only operations of /ogc/v1.

    uv run python manage.py ogc_token create <username> --name nightly-price-fit [--days 90]
    uv run python manage.py ogc_token list
    uv run python manage.py ogc_token revoke <id>

The token is printed once and only its hash is stored. Send it as
``Authorization: Bearer <token>`` (never in the URL): it acts as that staff user, with no
session and no CSRF token.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from ogcapi.models import ApiToken


class Command(BaseCommand):
    help = 'Create, list or revoke bearer tokens for the /ogc/v1 staff operations'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='action', required=True)
        create = sub.add_parser('create', help='Issue a token for a staff user')
        create.add_argument('username')
        create.add_argument('--name', required=True, help='What the token is for')
        create.add_argument('--days', type=int, default=settings.OGC_API['TOKEN_DAYS'],
                            help='Lifetime in days (default %(default)s; 0 = never expires)')
        sub.add_parser('list', help='List the tokens (never the secrets)')
        revoke = sub.add_parser('revoke', help='Revoke a token by id')
        revoke.add_argument('id', type=int)

    def handle(self, *args, **opts):
        getattr(self, f'do_{opts["action"]}')(opts)

    def do_create(self, opts):
        User = get_user_model()
        try:
            user = User.objects.get(**{User.USERNAME_FIELD: opts['username']})
        except User.DoesNotExist:
            raise CommandError(f'No user {opts["username"]!r}.') from None
        if not user.is_staff or not user.is_active:
            raise CommandError(f'{user} is not an active staff user: a token would do nothing.')
        row, raw = ApiToken.issue(user, opts['name'], days=opts['days'])
        expiry = row.expires.date().isoformat() if row.expires else 'never'
        self.stdout.write(f'Token #{row.pk} for {user}, expires {expiry}. Shown once, store it now:')
        self.stdout.write(raw)

    def do_list(self, opts):
        for row in ApiToken.objects.select_related('user'):
            state = 'revoked' if row.revoked else ('expired' if not row.usable() else 'active')
            used = row.last_used.isoformat(timespec='minutes') if row.last_used else 'never'
            expiry = row.expires.date().isoformat() if row.expires else 'never'
            self.stdout.write(f'#{row.pk} {row.token_start}... {row.name!r} user={row.user} {state} '
                              f'expires={expiry} last_used={used}')

    def do_revoke(self, opts):
        updated = ApiToken.objects.filter(pk=opts['id']).update(revoked=True)
        if not updated:
            raise CommandError(f'No token #{opts["id"]}.')
        self.stdout.write(f'Token #{opts["id"]} revoked.')
