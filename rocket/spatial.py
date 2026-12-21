"""Monte Carlo adapter; physics and events are shared with ordinary flight."""
from .model_sensitivity import product_flight


def simulate_spatial(project, motor, environment, cancel=None, models=None, *, check_grid=False, check_reference=False):
    compare = (project.get('montecarlo') or {}).get('compare_models',False)
    result = product_flight(project,motor,environment,cancel,models,compare,retain_samples=False)
    diagnostics = {}
    if check_grid or check_reference:
        from .grid_check import check_trial
        if check_grid:
            diagnostics['grid_check'] = check_trial(project, motor, environment, result, cancel)
        if check_reference:
            diagnostics['reference_check'] = check_trial(project, motor, environment, result, cancel, reference=True)
    return {**diagnostics, **{key: result[key] for key in ('calc_path','solver_id','period_retries','period_caps',
            'state_dependent','fixed_fallback','friction_nodes')},
            'status': result['status'], 'valid_subsonic': result['valid_subsonic'],
            'east_m': result['east_m'], 'north_m': result['north_m'], 'warnings': result['warnings'],
            'statically_stable':result['statically_stable'], 'assessment':result['assessment'],
            **result['summary']}
