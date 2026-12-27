"""Compare immutable design snapshots using the same environment in each trial."""
import copy
import csv
import json
import math
from pathlib import Path
from statistics import mean, stdev

from . import __version__
from .project import ProjectError, validate_project, without_source_fields


def snapshot(project):
    return copy.deepcopy(without_source_fields({k: v for k, v in project.items() if k != 'variants'}))


def validate_variants(project):
    variants = project['variants']
    if not isinstance(variants, list) or len(variants) > 8:
        raise ProjectError('一个工程最多保存 8 个对照方案。')
    names = {'当前方案'}
    for v in variants:
        if (not isinstance(v, dict) or set(v) != {'name', 'project'}
                or not isinstance(v['project'], dict) or 'variants' in v['project']
                or not isinstance(v['name'], str) or not 0 < len(v['name'].strip()) <= 60
                or v['name'].strip() in names):
            raise ProjectError('方案名须唯一且不超过 60 字，方案不允许嵌套。')
        names.add(v['name'].strip())
        validate_project(v['project'])


def _summary(name, rows, random):
    import numpy as np
    good = [r for r in rows if r['delta_height_m'] is not None]
    diff = [r['delta_height_m'] for r in good]
    distances = [r['landing_distance_m'] for r in good]
    return dict(name=name, paired=len(good), excluded=len(rows)-len(good),
                valid_pairs=sum(r['both_valid'] for r in good),
                mean_delta_height_m=mean(diff) if good else None,
                standard_error_m=stdev(diff)/math.sqrt(len(diff)) if random and len(diff)>1 else None,
                p95_landing_distance_m=float(np.quantile(distances, .95)) if good else None)


def _paired(base, rows):
    for a, b in zip(base, rows, strict=True):
        if a['index'] != b['index'] or a['inputs'] != b['inputs']:
            raise ProjectError('配对工况不一致，已停止比较。')
        usable = a['status'] == b['status'] == 'landed'
        yield dict(index=a['index'], status_base=a['status'], status_variant=b['status'],
                   both_valid=bool(a['valid'] and b['valid']), base_height_m=a['apogee_m'],
                   variant_height_m=b['apogee_m'],
                   delta_height_m=b['apogee_m']-a['apogee_m'] if usable else None,
                   landing_distance_m=math.hypot(b['east_m']-a['east_m'], b['north_m']-a['north_m'])
                   if usable else None, base_error=a.get('error'), variant_error=b.get('error'))


def compare(project, config=None, cancel=None, progress=None):
    from .dispersion import project_config, run_dispersion
    validate_project(project)
    if not project.get('variants'):
        raise ProjectError('请先保存或导入至少一个对照方案。')
    base = snapshot(project)
    settings = project_config(base, {**(base.get('montecarlo') or {}), **(config or {}),
                                     'auto_stop': False, 'compare_models': False})
    if 'numerical_preset' not in (config or {}) and 'numerical_preset' not in base['montecarlo']:
        settings['numerical_preset'] = 'fast'
    plans = [dict(name='当前方案', project=base), *project['variants']]
    output = dict(version=__version__, config=settings, summary=[], comparisons=[], plans=plans,
                  cancelled=False, inputs=[])
    for i, plan in enumerate(plans):
        def update(done, total, offset=i):
            if progress:
                progress(offset*total+done, len(plans)*total)
        result = run_dispersion(snapshot(plan['project']), settings, cancel=cancel, progress=update)
        if result['cancelled']:
            output['cancelled'] = True
            break
        if not i:
            reference = result['trials']
            output['inputs'] = [r['inputs'] for r in reference]
        else:
            rows = list(_paired(reference, result['trials']))
            output['comparisons'].append(dict(name=plan['name'], rows=rows))
            output['summary'].append(_summary(plan['name'], rows, settings['sampling']=='random'))
    return output


def export_comparison(result, folder):
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    (folder/'paired.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False),
                                      encoding='utf-8')
    with (folder/'paired.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        for i, plan in enumerate(result['comparisons']):
            if not i:
                writer.writerow(['variant', *plan['rows'][0]])
            name = plan['name']
            if name.lstrip().startswith(('=', '+', '-', '@')):
                name = "'"+name
            for row in plan['rows']:
                writer.writerow([name, *row.values()])
