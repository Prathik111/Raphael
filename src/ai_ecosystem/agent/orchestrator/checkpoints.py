"""Operator-selected file checkpoints; restore executes only through ToolRunner/Docker."""
from __future__ import annotations

import base64
import hashlib
import json
import stat
import threading
import uuid
from pathlib import Path

from ai_ecosystem.agent.executor.cancellation import CancellationToken
from ai_ecosystem.agent.orchestrator.completion import ArtifactCriterion
from ai_ecosystem.core.models.domain import ToolCall
from ai_ecosystem.core.models.enums import TaskState
from ai_ecosystem.intelligence.models.providers import ModelMessage
from ai_ecosystem.security.data_policy import DataPolicy, DataClass
from ai_ecosystem.security.file_snapshot import read_snapshot

RESTORE_SCRIPT = '''import base64, hashlib, json, os, sys, tempfile
from pathlib import Path
root = Path('/workspace').resolve()
raw = sys.stdin.buffer.read(1000001)
if len(raw) > 1000000 or hashlib.sha256(raw).hexdigest() != sys.argv[1]: raise RuntimeError('Checkpoint payload changed')
record = json.loads(raw)
target = root / record['path']
if not target.parent.resolve().is_relative_to(root) or target.is_symlink(): raise RuntimeError('Invalid restore path')
parts = target.resolve().relative_to(root).parts
if any(p.lower() == '.git' or p.lower().startswith('.env') or p.lower() == 'api_credential' or p.lower().endswith(('.db','.db-wal','.db-shm')) for p in parts): raise RuntimeError('Protected restore path')
if target.exists() and (not target.is_file() or target.stat().st_nlink != 1 or target.stat().st_size > 65536): raise RuntimeError('Unsafe restore target')
current = target.read_bytes() if target.exists() else None
digest = hashlib.sha256(current).hexdigest() if current is not None else None
if digest != record['after_hash']: raise RuntimeError('File changed since checkpoint was sealed; restore refused')
before = record['before']
if before is None:
    if target.exists(): target.unlink()
else:
    data = base64.b64decode(before, validate=True)
    fd, name = tempfile.mkstemp(prefix='.restore-', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), record.get('mode', 0o600))
        os.replace(name, target)
    finally:
        if os.path.exists(name): os.unlink(name)
print('Restored selected workspace checkpoint')
'''


class WorkspaceCheckpoints:
    def __init__(self, runtime, workspace: str, runner=None, conversations=None,
                 enabled=False, guard=None, tokens=None, tokens_lock=None, shutdown_token=None):
        self.runtime, self.root, self.runner = runtime, Path(workspace).resolve(), runner
        self.conversations, self.enabled, self.guard = conversations, enabled, guard
        self.tokens, self.tokens_lock = tokens, tokens_lock
        self.shutdown_token = shutdown_token or CancellationToken()
        self._restore_lock = threading.Lock()

    @staticmethod
    def paths(values) -> list[str]:
        if not isinstance(values, list) or len(values) > 16 or any(not isinstance(v, str) for v in values):
            raise ValueError("Select at most 16 workspace-relative files")
        paths = list(dict.fromkeys(ArtifactCriterion(path=value).path for value in values))
        for raw in paths:
            parts = raw.replace('\\', '/').split('/')
            if any(p.endswith(('.', ' ')) or p.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]} for p in parts):
                raise ValueError("Ambiguous or reserved file path")
            if any(part.lower() == '.git' or part.lower().startswith('.env') or part.lower() == 'api_credential'
                   or part.lower().endswith(('.db', '.db-wal', '.db-shm')) for part in raw.replace('\\', '/').split('/')):
                raise ValueError("Credential, database and repository internals cannot be checkpointed")
        return paths

    def _read(self, path):
        try:
            return read_snapshot(str(self.root), path, 65536,
                path_guard=lambda target: self.paths([str(target.relative_to(self.root))]))
        except FileNotFoundError:
            target = (self.root / path).resolve()
            if not target.is_relative_to(self.root):
                raise ValueError("Checkpoint path escapes the workspace") from None
            return None

    def capture(self, task_id, paths):
        context = self.runtime.manager.get_context(task_id)
        if context is None:
            raise ValueError("Unknown checkpoint task")
        records = []
        for path in self.paths(paths):
            data = self._read(path)
            if data is not None:
                text = data.decode('utf-8')
                if DataPolicy().classify(text) is DataClass.SECRET or (self.guard and self.guard(text)):
                    raise ValueError("Credential content cannot be checkpointed")
            records.append({'id': uuid.uuid4().hex, 'path': path,
                'before': base64.b64encode(data).decode() if data is not None else None,
                'before_hash': hashlib.sha256(data).hexdigest() if data is not None else None,
                'mode': stat.S_IMODE((self.root / path).stat().st_mode) & 0o777 if data is not None else 0o600,
                'after_hash': None, 'sealed': False, 'restored': False})
        context.metadata['workspace_checkpoints'] = records
        self.runtime.contexts_repo.save(context)

    def finish(self, task_id):
        context = self.runtime.manager.get_context(task_id)
        if context is None or context.metadata.get('agent_result', {}).get('termination_unknown'):
            return
        for record in context.metadata.get('workspace_checkpoints', []):
            if record['sealed']:
                continue
            try:
                data = self._read(record['path'])
                record['after_hash'] = hashlib.sha256(data).hexdigest() if data is not None else None
                record['sealed'] = True
            except (ValueError, OSError):
                record['sealed'] = False
        self.runtime.contexts_repo.save(context)

    def list(self, task_id):
        context = self.runtime.manager.get_context(task_id)
        return [{"id": r['id'], "path": r['path'], "changed": r['sealed'] and r['before_hash'] != r['after_hash'],
                 "can_restore": self.enabled and r['sealed'] and not r['restored'], "restored": r['restored']}
                for r in (context.metadata.get('workspace_checkpoints', []) if context else [])]

    def restore(self, task_id, checkpoint_id):
        if not self.enabled or self.runner is None or self.conversations is None:
            raise ValueError("Checkpoint restoration requires the configured Docker backend")
        with self._restore_lock:
            source = self.runtime.manager.get_context(task_id)
            if source is None or source.metadata.get('agent_result', {}).get('termination_unknown'):
                raise ValueError("Reconcile unknown work before restoration")
            record = next((r for r in source.metadata.get('workspace_checkpoints', []) if r['id'] == checkpoint_id), None)
            if not record or not record['sealed'] or record['restored']:
                raise ValueError("Checkpoint unavailable or already restored")
            if self.runtime.manager.get_task(task_id).state not in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}:
                raise ValueError("Stop and settle the source task before restoring")
            sid = self.conversations.session_for(task_id)
            if not sid:
                raise ValueError("Checkpoint has no operator conversation")
            task, _ = self.runtime.manager.create_task('Restore checkpoint', 'Restore selected file ' + record['path'])
            try:
                self.conversations.attach(task.id, sid, 'Restore selected file ' + record['path'])
            except ValueError:
                self.runtime.manager.transition(task.id, TaskState.FAILED)
                raise
            token = self.shutdown_token.child(900)
            if self.tokens is not None:
                with self.tokens_lock:
                    self.tokens[task.id] = token
            unknown = False
            try:
                for state in (TaskState.UNDERSTANDING, TaskState.AWARENESS, TaskState.PLANNING, TaskState.WAITING_PERMISSION, TaskState.EXECUTING):
                    self.runtime.manager.transition(task.id, state)
                payload = json.dumps({k: record[k] for k in ('path', 'before', 'after_hash', 'mode')}).encode()
                with self.runner.input_bytes(payload) as digest:
                    call = ToolCall(task_id=task.id, tool='terminal.execute', arguments={'command': [
                        'python', '-c', RESTORE_SCRIPT, digest], 'stdin_sha256': digest})
                    result = self.runner.run(call, cancel_token=token)
                unknown = result.termination_unknown
                if not result.success or unknown or token.cancelled:
                    raise ValueError("Restore failed, was denied or requires reconciliation")
                restored = self._read(record['path'])
                actual = hashlib.sha256(restored).hexdigest() if restored is not None else None
                if actual != record['before_hash']:
                    raise ValueError("Restore completion could not be independently verified")
                record['restored'] = True
                self.runtime.contexts_repo.save(source)
                context = self.runtime.manager.get_context(task.id)
                context.metadata['agent_result'] = {'task_id': task.id, 'session_id': sid,
                    'status': 'COMPLETED', 'reply': 'Restored and checked ' + record['path'],
                    'summary': 'Selected file checkpoint restored', 'verification_status': 'ARTIFACT_CHECKED',
                    'termination_unknown': False, 'sources': [], 'timings': {}, 'error': None}
                self.runtime.contexts_repo.save(context)
                self.runtime.manager.transition(task.id, TaskState.VERIFYING)
                self.runtime.manager.transition(task.id, TaskState.COMPLETED)
                self.conversations.append(sid, task.id, ModelMessage(role='assistant', content='Restored and checked ' + record['path']))
                return {'restored': True, 'task_id': task.id, 'path': record['path']}
            except Exception:
                current = self.runtime.manager.get_task(task.id)
                if current and current.state not in {TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED}:
                    self.runtime.manager.transition(task.id, TaskState.FAILED)
                context = self.runtime.manager.get_context(task.id)
                if context:
                    context.metadata['agent_result'] = {'termination_unknown': unknown, 'status': 'FAILED'}
                    self.runtime.contexts_repo.save(context)
                raise
            finally:
                if not unknown:
                    self.conversations.release(sid, task.id)
                if self.tokens is not None:
                    with self.tokens_lock:
                        self.tokens.pop(task.id, None)
