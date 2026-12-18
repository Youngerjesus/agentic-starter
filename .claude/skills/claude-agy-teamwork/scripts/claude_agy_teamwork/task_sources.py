"""Exact selected task documents and shared direct-reading instructions."""
from pathlib import Path
from claude_agy_teamwork.engine_contracts import EngineExecutionError


def source_paths(config):
    return tuple(config.get('task_source_paths') or ([config['requirements_path']] if config.get('requirements_path') else []))


def select_sources(root, requirements_path, user_intent_path, root_dispatch_path, scopes):
    selected = [requirements_path] if requirements_path else []
    for explicit, name in ((user_intent_path, 'User Intent.md'), (root_dispatch_path, 'root-dispatch.md')):
        candidate = explicit
        if candidate is None and requirements_path:
            optional = Path(requirements_path).parent / name
            if (root / optional).exists() or (root / optional).is_symlink():
                candidate = str(optional)
        if candidate:
            selected.append(candidate)
    for raw in selected:
        path = Path(raw)
        if path.is_absolute() or not path.parts or '..' in path.parts:
            raise EngineExecutionError('task source path must be a relative contained path')
        if not any(path == Path(scope) or Path(scope) in path.parents for scope in scopes):
            raise EngineExecutionError('task source path must be within task scope')
    return tuple(dict.fromkeys(selected))


def source_instructions(paths):
    if not paths:
        return ''
    return ('Selected task source paths (workspace-relative): ' + repr(list(paths)) + '\n'
        'Read every selected file completely and directly before work or review. Pass these exact paths '
        'to every WORK, resume, repair, handoff, fallback worker and independent CRO; require direct reading. '
        'User Intent.md preserves objectives, strict targets, non-goals and exception boundaries; '
        'root-dispatch.md supplies task dispatch instructions. Report material conflicts among these sources '
        'and accepted requirements explicitly rather than silently choosing one. Sources do not expand '
        'modification scopes. Historical completion or reviews cannot establish conformity to newly supplied '
        'sources; require fresh independent current full-source review.')
