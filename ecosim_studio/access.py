"""The key for Claude that the user types in the interface (decision 014).

It stays in the memory of this process. It is never written to a file, returned
by a route or put into os.environ, from where every program started here would get it.
"""
import os
import urllib.error
import urllib.request

from .project import ProjectError

CLOUD = ('CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY')
API_VERSION = '2026-10-21'
# stages in which Claude agents can work
STAGES = ('intake', 'formalize', 'check', 'generate_code', 'calibrate', 'verify', 'run_analyse')
NOT_CHECKED = ('The key is in use, but Anthropic could not be asked whether it is valid. '
               'If it is not, the next step says so')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the key to another address."""

    def redirect_request(self, *args, **kwargs):
        return None


def known(environ=None):
    """Where the credentials in the environment come from: 'environment', 'cloud' or None."""
    environ = os.environ if environ is None else environ
    if any(environ.get(k) for k in CLOUD):
        return 'cloud'
    return 'environment' if environ.get('ANTHROPIC_API_KEY') else None


def cleaned(key):
    """The key without spaces around it; ProjectError if it cannot be one."""
    key = key.strip() if isinstance(key, str) else ''
    if key.startswith('sk-ant-admin'):
        raise ProjectError('BAD_INPUT', 'This is an administration key, which cannot run Claude agents. '
                                        'Create an ordinary API key')
    if key.startswith('sk-ant-oat'):
        raise ProjectError('BAD_INPUT', 'This belongs to a claude.ai subscription, which may be used only '
                                        'in Claude Code. Create an API key')
    if not 20 <= len(key) <= 500 or not all('!' <= c <= '~' for c in key):
        raise ProjectError('BAD_INPUT', 'This is not a complete API key. Copy the whole key; it starts with sk-ant-')
    return key


def accepted(key):
    """Asks Anthropic for the list of models, which costs nothing.

    True: valid; False: refused; None: no usable answer.
    """
    address = (os.environ.get('ANTHROPIC_BASE_URL') or 'https://api.anthropic.com').rstrip('/')
    try:
        request = urllib.request.Request(f'{address}/v1/models?limit=1', headers={
            'x-api-key': key, 'anthropic-version': API_VERSION, 'User-Agent': 'EcoSimStudio'})
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=10) as answer:
            return True if answer.status == 200 else None
    except urllib.error.HTTPError as error:
        error.close()
        return False if error.code in (401, 403) else None
    except (OSError, ValueError):
        return None


class Access:
    def __init__(self):
        self._key = None
        self.local = True  # False if other computers can reach this server

    def __repr__(self):
        return f'<Access {self.source}>'

    @property
    def source(self):
        return 'typed' if self._key else known()

    def set(self, key):
        """Checks a key and keeps it. Returns a note for the user or None."""
        if not self.local:
            raise ProjectError('BAD_INPUT', 'Other computers can reach this server, and a key typed here would travel '
                                            'unprotected. Set the environment variable ANTHROPIC_API_KEY instead')
        key = cleaned(key)
        valid = accepted(key)
        if valid is False:
            raise ProjectError('BAD_INPUT', 'Anthropic refused this key. Copy it again, or create a new one')
        self._key = key
        return None if valid else NOT_CHECKED

    def forget(self):
        self._key = None

    def state(self):
        """What the page may know: never the key itself."""
        source = self.source
        key = self._key or os.environ.get('ANTHROPIC_API_KEY') or ''
        return {'source': source, 'local': self.local,
                'ending': key[-4:] if source in ('typed', 'environment') and len(key) >= 20 else None}

    def environment(self, stage):
        """Environment for the process of a stage; None: that of this server."""
        if not self._key or stage not in STAGES:
            return None
        others = (*CLOUD, 'ANTHROPIC_AUTH_TOKEN')  # would be used instead of the key
        return {**{k: v for k, v in os.environ.items() if k not in others}, 'ANTHROPIC_API_KEY': self._key}
