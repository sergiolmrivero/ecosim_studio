"""Replacement for claude_agent_sdk that plays an agent; no network, no cost.

It does with files what Claude would do, one unit at a time, through the same
hooks. The environment variable RECORDED lists things that go wrong, e.g.
"wrong_sign question". See test_workflow.py.
"""
import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import small  # noqa: E402

FLAGS = os.environ.get('RECORDED', '').split()
ADAPT = json.loads(os.environ.get('ADAPT', '[]'))   # [old text, new text]: how to adapt a caller


def body_of(spec, stub):
    """What Claude writes for an equation that is not that of the reference model."""
    name = re.search(r'Equation: (\S+)', stub).group(1)
    equation = next(e for e in spec['equations'] if e['id'] == name)
    return stub[:stub.index('raise NotImplementedError')] + \
        f'return {equation["cases"][0]["expression"]}'


@dataclass
class HookMatcher:
    matcher: str | None = None
    hooks: list = field(default_factory=list)
    timeout: float | None = None
    on_failure: str | None = None


class ClaudeAgentOptions(SimpleNamespace):
    pass


@dataclass
class TextBlock:
    text: str


@dataclass
class ToolUseBlock:
    name: str
    input: dict


@dataclass
class AssistantMessage:
    content: list
    usage: dict | None = None
    message_id: str | None = None


@dataclass
class ResultMessage:
    subtype: str = 'success'
    is_error: bool = False
    num_turns: int = 1
    total_cost_usd: float = 0.01
    usage: dict = field(default_factory=dict)
    result: str = ''
    errors: list = field(default_factory=list)
    api_error_status: int | None = None


class ClaudeSDKClient:
    def __init__(self, options):
        self.options, self.root = options, Path(options.cwd)

    async def connect(self):
        with open(self.root / 'options.json', 'w') as file:  # looked at by the tests
            json.dump({k: v for k, v in vars(self.options).items() if k != 'hooks'}, file)

    async def disconnect(self):
        pass

    async def interrupt(self):
        pass

    async def query(self, prompt):
        name = re.match(r'Job (\S+)\.', prompt).group(1)
        self.job = json.loads((self.root / f'.ecosimstudio/jobs/{name}.json').read_text())

    async def tool(self, tool, path, **arguments):
        """One tool call through the hooks; returns False if refused."""
        arguments['file_path'] = str(path) if Path(path).is_absolute() else str(self.root / path)
        self.messages.append(AssistantMessage([ToolUseBlock(tool, arguments)]))
        data = {'tool_name': tool, 'tool_input': arguments}
        for matcher in self.options.hooks['PreToolUse']:
            for hook in matcher.hooks:
                answer = await hook({**data, 'hook_event_name': 'PreToolUse'}, None, None)
                if answer.get('hookSpecificOutput', {}).get('permissionDecision') == 'deny':
                    return False
        target = Path(arguments['file_path'])
        if tool == 'Write':
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(arguments['content'], encoding='utf-8')
        elif tool == 'Edit':
            text = target.read_text(encoding='utf-8')
            target.write_text(text.replace(arguments['old_string'], arguments['new_string'], 1),
                              encoding='utf-8')
        for matcher in self.options.hooks['PostToolUse']:
            for hook in matcher.hooks:
                await hook({**data, 'hook_event_name': 'PostToolUse'}, None, None)
        return True

    async def receive_response(self):
        self.messages = []
        job, stage = self.job, self.job['stage']
        usage = {'input_tokens': 1000, 'output_tokens': 200, 'cache_read_input_tokens': 10000,
                 'cache_creation_input_tokens': 0}
        for part in ('Working', 'Still working'):  # one answer in two parts, counted once
            yield AssistantMessage([TextBlock(f'{part} on {stage}')], usage, 'message_1')
        if 'slow' in FLAGS:
            await asyncio.sleep(60)
        if 'offline' in FLAGS:
            yield ResultMessage('error_during_execution', True, errors=['network unreachable'])
            return
        handover = {'result': 'done', 'summary': f'{job["role"]} finished {stage}.',
                    'completed_items': [], 'next': {'to': 'none'}}
        await getattr(self, stage)(job, handover)
        for message in self.messages:
            yield message
        if 'no_handover' not in FLAGS:
            await self.tool('Write', f'.ecosimstudio/handoff/{job["job"]}.json',
                            content=json.dumps(handover))
        for matcher in self.options.hooks['Stop']:
            for hook in matcher.hooks:
                await hook({'hook_event_name': 'Stop', 'stop_hook_active': False}, None, None)
        yield ResultMessage()

    # the agents -------------------------------------------------------------

    async def intake(self, job, handover):
        data = small.inventory(self.root)
        if 'skip_function' in FLAGS and not job['findings']:
            data['items'].pop()
        if 'difference' in FLAGS:
            place = next(p for i in data['items'] if i['id'] == 'firm_inventories'
                         for p in i['locations'] if p['format'] == 'pdf')
            data['differences'].append({'main_item': 'firm_inventories', 'other_location': place,
                                        'difference': 'The PDF adds sales, LaTeX subtracts them'})
        await self.tool('Write', 'docs/extraction/inventory.json', content=json.dumps(data))

    async def formalize(self, job, handover):
        data = self.specification()
        path = self.root / 'docs/extraction/inventory.json'
        found = json.loads(path.read_text(encoding='utf-8'))
        places = {i['id']: i['locations'] for i in found['items']}
        for e in data['equations']:
            if e['provenance'].get('locations') and e['id'].replace('.', '_') in places:
                e['provenance']['locations'] = places[e['id'].replace('.', '_')]
        data['metadata']['documents'] = [{k: d[k] for k in ('path', 'format', 'sha256', 'main')}
                                         for d in found['documents']]
        if found['documents'][0]['format'] == 'pdf' and 'lines' not in FLAGS:
            self.on_pages(data, found['documents'][0]['path'])
        elif found['documents'][0]['format'] in ('docx', 'odt', 'markdown', 'code'):
            self.in_text(data, found['documents'][0])
        if found['differences'] and ('unasked' not in FLAGS or job['findings']):
            found['differences'][0]['issue'] = 'inventories_sign'
            data['issues'].append({
                'id': 'inventories_sign', 'category': 'source_difference', 'blocking': True,
                'status': 'open', 'question': 'Do sales reduce inventories, as in the LaTeX file?',
                'items': ['firm.inventories'], 'options': [
                    {'id': 'latex', 'label': 'Yes, as in LaTeX', 'recommended': True},
                    {'id': 'pdf', 'label': 'No, as in the PDF'}]})
            await self.tool('Write', path, content=json.dumps(found))
        await self.tool('Write', 'docs/model_spec.json', content=json.dumps(data, indent=2))

    def on_pages(self, value, path):
        """Values and definitions in the text: the recorded agent knows no exact page for them."""
        for v in value.values() if isinstance(value, dict) else value:
            if isinstance(v, (dict, list)):
                self.on_pages(v, path)
        if isinstance(value, dict) and any(p['format'] != 'pdf' for p in value.get('locations', [])):
            value['locations'] = [{'document': path, 'format': 'pdf', 'page': 1,
                                   'anchor_text': 'recorded'}]

    def in_text(self, value, entry):
        """The same for Markdown and a converted document."""
        for v in value.values() if isinstance(value, dict) else value:
            if isinstance(v, (dict, list)):
                self.in_text(v, entry)
        if isinstance(value, dict) and any(p['format'] == 'latex' for p in value.get('locations', [])):
            value['locations'] = [{'document': entry['path'], 'format': entry['format'], 'line_start': 1,
                                   'file': entry['path'] if entry['format'] in ('markdown', 'code') else
                                   'docs/extraction/converted/document.tex'}]

    def specification(self):
        data = small.read_spec('read')
        for scenario in data['scenarios']:
            scenario['runs'] = 3
        for v in [x for part in ('variables', 'equations', 'phases', 'markets', 'agents',
                                 'transactions') for x in data[part]]:
            if v['provenance']['status'] == 'inferred':
                data['issues'].append({
                    'id': f'supplied_{len(data["issues"]) + 1}', 'category': 'missing',
                    'blocking': False, 'status': 'open', 'question': f'Is {v["id"]} right?',
                    'items': [v['id']], 'options': [{'id': 'yes', 'label': 'Yes'}]})
        return data

    async def check(self, job, handover):
        path = self.root / 'docs/model_spec.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        if job['role'] == 'document-reader':
            issue = next((i for i in data['issues'] if i['id'] == 'markup'), None)
            if issue and issue['decision']['option'] == 'change':
                price = next(e for e in data['equations'] if e['id'] == 'firm.price')
                price['cases'] = [{'expression': 'markup + wage / productivity'}]
                price['examples'] = []
                price['provenance'].update(status='decided', issue='markup')
                await self.tool('Write', path, content=json.dumps(data, indent=2))
            return  # the other answer keeps the equation
        if {'question', 'optional'} & set(FLAGS) and not any(i['id'] == 'markup' for i in data['issues']):
            data['issues'].append({
                'id': 'markup', 'category': 'contradiction', 'blocking': 'question' in FLAGS,
                'status': 'open',
                'question': 'Is the markup added to unit labor cost?', 'items': ['firm.price'],
                'options': [{'id': 'keep', 'label': 'Keep the equation', 'recommended': True},
                            {'id': 'change', 'label': 'Change it'}]})
            await self.tool('Write', path, content=json.dumps(data, indent=2))
            if 'question' in FLAGS:
                handover.update(result='needs_user', issues_raised=['markup'], next={'to': 'user'})

    async def generate_code(self, job, handover):
        written = 0
        items = list(job['items'])
        if not items:  # a repair: write the named functions again
            items = [f'agents/equations/{i.split(".")[0]}.py: '
                     f'{i.split(".")[0].capitalize()}Equations.{i.split(".")[1]}'
                     for f in job['findings'] for i in f['items']]
        for item in items:
            path, _, name = item.partition(': ')
            source = (self.root / path).read_text(encoding='utf-8')
            old = small.function(source, name)
            spec = json.loads((self.root / 'docs/model_spec.json').read_text(encoding='utf-8'))
            if 'NotImplementedError' not in old and not job['findings']:   # exists already and uses a changed item
                if ADAPT and ADAPT[0] in old:
                    await self.tool('Edit', path, old_string=old, new_string=old.replace(*ADAPT))
                continue
            path_in_model = path.removeprefix('.ecosimstudio/proposals/')
            known = {e['id']: e['cases'] for e in small.read_spec()['equations']}
            equation = re.search(r'Equation: (\S+)', old)
            if equation and next(e['cases'] for e in spec['equations'] if e['id'] == equation.group(1)
                                 ) != known.get(equation.group(1)):
                new = body_of(spec, old)
            else:
                new = small.reference(path_in_model, name)
                if ADAPT:
                    new = new.replace(*ADAPT)
            if name == 'FirmEquations.price' and (
                    'always_wrong' in FLAGS or 'wrong_sign' in FLAGS and not job['findings']):
                new = new.replace('1 + markup', '1 - markup')
            await self.tool('Edit', path, old_string=old, new_string=new)
            if 'meddle' in FLAGS:   # an agent that also "improves" what it was not asked to
                text = (self.root / path).read_text(encoding='utf-8')
                await self.tool('Write', path, content=text.replace('productivity * workers',
                                                                    'workers * productivity'))
            handover['completed_items'].append(item)
            written += 1
            if 'crash' in FLAGS and written == 5:
                os._exit(9)

    async def verify(self, job, handover):
        if job['role'] == 'code-generator':
            return await self.generate_code(job, handover)
        if job['group'] == 'tests':  # the values of a changed equation, calculated again
            for item in job['items']:
                path, _, _ = item.partition(': ')
                text = (self.root / path).read_text(encoding='utf-8')
                await self.tool('Write', path, content=text.replace('0.625)', '0.635)'))
            return
        if 'forbidden' in FLAGS:
            refused = not await self.tool('Write', 'agents/household.py', content='')
            handover['summary'] += ' Refused.' if refused else ' Written.'
        await self.tool('Write', 'tests/test_more.py', content=(
            'import sys\nimport unittest\nfrom pathlib import Path\n\n'
            'sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n\n'
            'from agents import equations  # noqa: E402\n\n\nclass More(unittest.TestCase):\n'
            '    def test_output(self):\n        """Equation: firm.output"""\n'
            '        self.assertEqual(equations.FirmEquations.output(2, 9), 18)\n'))

    async def run_analyse(self, job, handover):
        await self.tool('Write', 'results/reports/scenarios.md', content='# Scenarios\n')
