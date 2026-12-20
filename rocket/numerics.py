"""Explicit solver presets. Persist the actual numbers so custom projects round-trip."""
from .project import ProjectError

PRESETS = {'reference': (1e-7, .01), 'fast': (1e-5, .02), 'fixed': (1e-5, .02)}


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
