"""Explicit solver presets. Persist the actual numbers so custom projects round-trip."""
from .project import ProjectError

PRESETS = {'reference': (1e-7, .01), 'fast': (1e-5, .02), 'fixed': (1e-5, .02)}
AUDIT_LSODA = dict(method='LSODA', rtol=1e-11, atol=1e-12, max_step_s=.002)


def tight_lsoda(project):
    """Private replay settings, never persisted over the requested project preset."""
    p = with_preset(project, 'reference')
    p['solver'].update(AUDIT_LSODA)
    p['attitude']['max_step_s'] = AUDIT_LSODA['max_step_s']
    return p


def with_preset(project, name):
    if name == 'project':
        return project
    if name not in PRESETS:
        raise ProjectError('未知数值档位')
    rtol, step = PRESETS[name]
    solver = dict(project['solver'], rtol=rtol)
    # A caller may have passed an undecoded project file.
    if solver.get('preset') == 'fixed':
        solver.pop('preset')
    if name == 'fixed':
        solver['method'] = 'fixed-DOP853'
    elif solver['method'] == 'fixed-DOP853':
        solver['method'] = 'LSODA'
    return dict(project, solver=solver,
                attitude=dict(project['attitude'], max_step_s=step))
