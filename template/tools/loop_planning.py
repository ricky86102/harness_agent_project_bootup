"""Draft, independently review and adopt a candidate for the active phase ledger."""
from contextlib import ExitStack
import json
import re
import uuid

import check_loop_plan as schema
from loop_hosts import HostAdapter, resolve_role
from loop_process import Stopped, supervised
from loop_records import LoopError, PhaseRecords, atomic_write, digest, inputs, json_bytes, locked
from phase import PhaseError, git

ROUNDS = 3


def candidate_errors(candidate, scaffold):
    errors = schema.validate_ledger(candidate)
    if not errors:
        if (candidate['plan'], candidate['host']) != (scaffold['plan'], scaffold['host']):
            errors.append('candidate must keep the active plan and host')
        if not candidate['tasks']:
            errors.append('candidate must include the L1 dry run')
    return errors


def review_issues(reply):
    verdict, issues = reply.get('verdict'), reply.get('issues')
    if (verdict not in ('pass', 'fail') or not isinstance(issues, list) or (verdict == 'fail') != bool(issues)
            or not all(isinstance(i, dict) and all(schema.nonempty(i.get(k)) for k in ('task', 'problem', 'fix'))
                       for i in issues)):
        raise ValueError('review requires pass with no issues or fail with task, problem and fix per issue')
    return [f"{i['task']}: {i['problem']} (fix: {i['fix']})" for i in issues]


def plan(phase, *, settings=None, host=None):
    records = PhaseRecords(phase)
    with locked(records.control / 'lock'), ExitStack() as rationales:
        paths = inputs(records.phase)
        plan_bytes = paths['plan.md'].read_bytes()
        scaffold = json.loads(paths['tasks.json'].read_bytes())
        engine = scaffold['host']
        adapter = host if host is not None else HostAdapter(engine, settings)
        directory = records.root / 'plans' / uuid.uuid4().hex
        directory.mkdir(parents=True)
        atomic_write(directory / 'phase.json', json_bytes({'branch': records.branch, 'plan': scaffold['plan'],
                                                           'plan_sha256': digest(plan_bytes)}))
        timeout = scaffold['budget']['launch_timeout_min'] * 60
        phase_plan = plan_bytes.decode('utf-8-sig')

        def ask(role, sections):
            definition = resolve_role(engine, role)
            prompt = json.dumps(sections, ensure_ascii=False)
            args = (role, definition.model, definition.effort, prompt, records.phase, timeout)
            try:
                reply = supervised(adapter.launch, args, directory / 'PAUSE', timeout)
            except Stopped as error:
                raise LoopError(f'{role}: {error}') from error
            return reply if isinstance(reply, dict) else {}

        planner = {'phase_plan': phase_plan, 'scaffold': scaffold}
        for number in range(1, ROUNDS + 1):
            folder = directory / f'round-{number}'
            folder.mkdir()
            draft = ask('loop-planner', planner)
            candidate = draft.get('candidate')
            rationale = draft.get('rationale')
            if isinstance(candidate, str):
                try:
                    candidate = json.loads(candidate)
                except ValueError:
                    pass  # Preserve the unusable candidate for diagnosis.
            path = folder / 'candidate.json'
            candidate_bytes = json_bytes(candidate)
            atomic_write(path, candidate_bytes)
            # Read-only shell sandboxes can still read Git metadata. Publish these
            # only after every fresh reviewer for this planning session has exited.
            rationale_bytes = rationale.encode('utf-8') if isinstance(rationale, str) else b''
            rationales.callback(atomic_write, folder / 'rationale.txt', rationale_bytes)
            issues = candidate_errors(candidate, scaffold)
            if not schema.nonempty(rationale):
                issues.append('planner must return a short rationale')
            review = {'candidate_sha256': digest(candidate_bytes), 'reviewed': False, 'validation': issues.copy()}
            if not issues:
                # Construct a fresh input, without the planner envelope, rationale or earlier feedback.
                try:
                    reply = ask('loop-reviewer', {'phase_plan': phase_plan, 'candidate': candidate})
                except LoopError as error:
                    atomic_write(folder / 'review.json', json_bytes(dict(review, error=str(error))))
                    raise type(error)(f'{path}: {error}') from error
                try:
                    issues = review_issues(reply)
                    review.update(reviewed=True, verdict=reply['verdict'], issues=reply['issues'])
                except ValueError as error:
                    issues = [str(error)]
                    review['error'] = str(error)
            atomic_write(folder / 'review.json', json_bytes(review))
            if not issues:
                break
            planner.update(previous_candidate=candidate, feedback=issues)
        return path, issues


def adopt(phase, plan_id, round_number=None):
    if not re.fullmatch('[0-9a-f]{32}', plan_id):
        raise LoopError('invalid plan id')
    records = PhaseRecords(phase)
    with locked(records.control / 'lock'):
        paths = inputs(records.phase)
        directory = records.root / 'plans' / plan_id
        identity = json.loads((directory / 'phase.json').read_bytes())
        target = paths['tasks.json']
        original = target.read_bytes()
        scaffold = json.loads(original)
        if identity != {'branch': records.branch, 'plan': scaffold['plan'],
                        'plan_sha256': digest(paths['plan.md'].read_bytes())}:
            raise LoopError('candidate belongs to a different phase or phase plan revision')
        if round_number is None:
            round_number = max((n for n in range(1, ROUNDS + 1) if (directory / f'round-{n}').exists()), default=0)
        if round_number not in range(1, ROUNDS + 1):
            raise LoopError('invalid plan round')
        folder = directory / f'round-{round_number}'
        review = json.loads((folder / 'review.json').read_bytes())
        data = (folder / 'candidate.json').read_bytes()
        if not review.get('reviewed') or digest(data) != review.get('candidate_sha256'):
            raise LoopError('adopt requires the exact reviewed revision')
        errors = candidate_errors(json.loads(data), scaffold)
        if errors:
            raise LoopError('\n'.join(errors))
        name = target.relative_to(records.phase).as_posix()
        if git('status', '--porcelain', '--', name, cwd=records.phase):
            raise LoopError('active ledger has uncommitted changes')
        atomic_write(target, data)
        try:
            git('commit', '--only', '--allow-empty', '-m', 'loop: adopt ledger', '--', name, cwd=records.phase)
        except (PhaseError, OSError):
            atomic_write(target, original)
            raise
        return target
