"""One job of one Claude agent, in a process of its own.

    python -m ecosim_studio.claude_worker --project DIR --job JOB

The only module that uses the Claude Agent SDK. It prints one JSON line per
event; the last one has the kind "result". The log of the job is
.ecosimstudio/log/<job>.jsonl. ``--sdk FILE`` replaces the SDK by a Python file
that plays recorded messages (tests, no network and no cost).
"""
import argparse
import asyncio
import contextlib
import importlib
import importlib.util
import json
import os
import re
import signal
import sys
from pathlib import Path

from . import guard
from .access import known
from .project import HERE, STATE, digest, now, read_json
from .results import SECRET_RE

PLUGIN = HERE / 'claude'
NAME = 'ecosimstudio'
NO_KEY = ('Claude is not set up yet. With the button "Claude access" you choose between an Anthropic API key and '
          'your Claude plan. On the command line, set the environment variable ANTHROPIC_API_KEY or use '
          'Claude Code (ecosimstudio claude-setup)')
BUILT_IN = ['Read', 'Grep', 'Glob', 'Write', 'Edit', 'Skill']


def available(access=None):
    """None if Claude agents can be started here, or what the user has to do."""
    if importlib.util.find_spec('claude_agent_sdk') is None:
        return ('The Claude functions are not installed. Install them with: '
                'pip install "ecosim-studio[claude]"')
    return None if (access.source if access else known()) else NO_KEY


def agent_file(role):
    """({'tools': [...], 'skills': [...]}, text) of an agent of the plugin."""
    text = (PLUGIN / 'agents' / f'{role}.md').read_text(encoding='utf-8')
    _, head, body = text.split('---\n', 2)
    fields = {}
    for line in head.splitlines():
        name, _, value = line.partition(':')
        fields[name.strip()] = value.strip()
    tools = [t.strip() for t in fields['tools'].split(',')]
    skills = re.findall(r'^  - (\S+)$', head, re.M)
    return {'tools': tools, 'skills': skills}, body.strip()


def role_skills(role):
    """All skills a role may load (docs/09, section 2)."""
    return json.loads((PLUGIN / 'roles.json').read_text(encoding='utf-8'))[role]


class Log:
    """Writes the events of a job, without anything that looks like a key."""

    def __init__(self, root, job):
        self.path = Path(root) / STATE / 'log' / f'{job["job"]}.jsonl'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.job = job
        self.secrets = [v for k, v in os.environ.items() if SECRET_RE.search(k) and len(v) >= 8]

    def write(self, kind, text='', **more):
        event = {'time': now(), 'job': self.job['job'], 'stage': self.job['stage'],
                 'agent': self.job['role'], 'kind': kind, 'text': text,
                 **{k: v for k, v in more.items() if v is not None}}
        line = json.dumps(event, ensure_ascii=False)
        for secret in self.secrets:
            line = line.replace(secret, '***').replace(json.dumps(secret)[1:-1], '***')
        with open(self.path, 'a', encoding='utf-8') as file:
            file.write(line + '\n')
        if kind != 'tool' or more.get('path'):
            print(line, flush=True)


def _shown(tool, arguments):
    """What a tool call does, without the contents of files."""
    kept = {k: v for k, v in arguments.items()
            if k not in ('content', 'old_string', 'new_string') and len(str(v)) < 500}
    return f'{tool} {json.dumps(kept, ensure_ascii=False)}'


def options(sdk, root, job, log):
    """Settings of the session: only the tools, skills and places of the role."""
    head, prompt = agent_file(job['role'])
    role = job['role']

    async def before(data, tool_use_id, context):
        reason = guard.refusal(root, role, data['tool_name'], data.get('tool_input') or {})
        if reason:
            log.write('refused', f'{_shown(data["tool_name"], data["tool_input"])}: {reason}')
            return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                                           'permissionDecisionReason': reason}}
        return {}

    async def after(data, tool_use_id, context):
        path = (data.get('tool_input') or {}).get('file_path')
        relative = guard._inside(root, path) if path else None
        file = Path(root) / relative if relative else None
        log.write('file', f'{data["tool_name"]}: {relative}', path=relative,
                  sha256=digest(file.read_bytes()) if file and file.is_file() else None)
        text = guard.after_write(root, role, data['tool_name'], data.get('tool_input') or {})
        return {'hookSpecificOutput': {'hookEventName': 'PostToolUse',
                                       'additionalContext': text}} if text else {}

    async def ending(data, tool_use_id, context):
        if data.get('stop_hook_active'):
            return {}
        from .workflow import handover_problem
        problem = handover_problem(root)
        return {'decision': 'block', 'reason': problem} if problem else {}
    match = sdk.HookMatcher
    servers = {NAME: {'type': 'stdio', 'command': sys.executable,
                      'args': ['-m', 'ecosim_studio', 'mcp', str(root)],
                      'env': {'PYTHONPATH': str(HERE.parent)}}}
    return sdk.ClaudeAgentOptions(
        cwd=str(root), system_prompt=prompt, model=job['model'], max_budget_usd=job['budget_usd'],
        plugins=[{'type': 'local', 'path': str(PLUGIN)}], setting_sources=[],
        skills=[f'{NAME}:{s}' for s in role_skills(role)],
        tools=[t for t in head['tools'] if t in BUILT_IN],
        allowed_tools=[t for t in head['tools'] if t != 'Skill'],
        mcp_servers=servers, strict_mcp_config=True, permission_mode='dontAsk',
        hooks={'PreToolUse': [match(matcher='Write|Edit|MultiEdit|NotebookEdit|Read|Grep|Glob',
                                    hooks=[before], timeout=30, on_failure='block')],
               'PostToolUse': [match(matcher='Write|Edit', hooks=[after], timeout=60)],
               'Stop': [match(hooks=[ending], timeout=60)]})


class Cost:
    """Estimate while a job runs. The SDK reports the sum only at the end."""
    PARTS = {'input': 'input_tokens', 'output': 'output_tokens',
             'cache_read': 'cache_read_input_tokens', 'cache_write': 'cache_creation_input_tokens'}

    def __init__(self, model):
        models = json.loads((PLUGIN / 'models.json').read_text(encoding='utf-8'))
        self.price = next((m['price'] for m in models['choices'] if m['id'] == model), None)
        self.answers = {}

    def add(self, message):
        """The new estimate in USD, or None if nothing is known."""
        usage = getattr(message, 'usage', None)
        if not self.price or not usage:
            return None
        # one answer comes in several messages with the same id; each has the count so far
        name = getattr(message, 'message_id', None) or len(self.answers)
        cost = sum(self.price[k] * (usage.get(field) or 0) for k, field in self.PARTS.items()) / 1e6
        self.answers[name] = max(cost, self.answers.get(name, 0))
        return round(sum(self.answers.values()), 4)


def _reason(message):
    if message.subtype == 'error_max_budget_usd':
        return 'budget', ('The budget is used up. Everything finished is kept; raise the budget to '
                          'continue')
    if message.is_error:
        code = message.api_error_status
        text = '; '.join(message.errors or []) or message.result or message.subtype
        if code in (401, 403):
            return 'failed', (f'Claude refused the key (error {code}). Enter another one with the button "Claude access", '
                              'or correct ANTHROPIC_API_KEY')
        return 'failed', f'The connection to Claude or the job failed: {text}'
    return None, None


async def work(sdk, root, job, log):
    log.write('job', f'Model {job["model"]}', inputs=job['inputs'], attempt=job['attempt'],
              items=job['items'])
    client, cost, known = sdk.ClaudeSDKClient(options=options(sdk, root, job, log)), \
        Cost(job['model']), 0
    result = None
    loop, cancelled = asyncio.get_running_loop(), asyncio.Event()
    with contextlib.suppress(NotImplementedError):  # Windows has no signal handlers here
        loop.add_signal_handler(signal.SIGTERM, cancelled.set)

    async def talk():
        nonlocal result, known
        await client.query(job['prompt'])
        async for message in client.receive_response():
            kind = type(message).__name__
            if kind == 'AssistantMessage':
                for block in message.content:
                    if type(block).__name__ == 'TextBlock' and block.text.strip():
                        log.write('text', block.text.strip()[:2000])
                    elif type(block).__name__ == 'ToolUseBlock':
                        log.write('tool', _shown(block.name, block.input))
                estimate = cost.add(message)
                if estimate and estimate != known:
                    known = estimate
                    log.write('cost', cost_usd=estimate)
            elif kind == 'ResultMessage':
                result = message
    await client.connect()
    try:
        conversation = asyncio.ensure_future(talk())
        waiter = asyncio.ensure_future(cancelled.wait())
        await asyncio.wait({conversation, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if cancelled.is_set() and not conversation.done():
            with contextlib.suppress(Exception):
                await asyncio.wait_for(client.interrupt(), 2)
            conversation.cancel()
            log.write('result', 'Cancelled', error='Cancelled', reason='cancelled')
            return 4
        waiter.cancel()
        await conversation
    finally:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(client.disconnect(), 3)
    if result is None:
        log.write('result', 'No answer', error='The connection to Claude ended without an answer')
        return 1
    reason, error = _reason(result)
    log.write('result', 'Finished' if not error else error, error=error, reason=reason,
              cost_usd=result.total_cost_usd, usage=result.usage, turns=result.num_turns)
    return 1 if error else 0


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True)
    parser.add_argument('--job', required=True)
    parser.add_argument('--sdk', help='file that replaces the SDK (tests)')
    args = parser.parse_args(argv)
    root = Path(args.project).resolve()
    job = read_json(root / STATE / 'jobs' / f'{args.job}.json')
    log = Log(root, job)
    try:
        if args.sdk:
            spec = importlib.util.spec_from_file_location('recorded_sdk', args.sdk)
            sdk = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(sdk)
        else:
            problem = available()
            if problem:
                raise RuntimeError(problem)
            sdk = importlib.import_module('claude_agent_sdk')
        return asyncio.run(work(sdk, root, job, log))
    except Exception as error:
        log.write('result', str(error), error=str(error))
        return 1


if __name__ == '__main__':
    sys.exit(main())
