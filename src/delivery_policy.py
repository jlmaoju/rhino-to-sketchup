"""Shared export policy: explicit curve disposition and readable Outliner labels."""
from collections import Counter
import re

CHOICES = ('keep', 'omit')
_GENERATED = re.compile(
    r'^\s*(?:\*?[AU]\d+(?:\s*\(.*\))?|(?:group|block|component|群组|组件)[ _#-]*\d*|'
    r'(?:brep|extrusion|mesh|subd|surface|[a-z]*curve|instancereference|group|block|component|群组|组件)'
    r'[ _#-]+[0-9a-f-]{6,}|(?:[0-9a-f]{8}|[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]+){4}))\s*$', re.I)
_SERIAL_LABEL = re.compile(r'^\*?[AU]\d+\s*\((.+)\)$', re.I)

def clean(value):
    s = ' '.join((value or '').split())
    match = _SERIAL_LABEL.fullmatch(s)
    if match:
        s = match.group(1).strip()
    return '' if not s or _GENERATED.fullmatch(s) else s

def collect_linework(path):
    from runtime import rhino3dm as rh
    m = rh.File3dm.Read(str(path))
    if m is None:
        raise ValueError('Could not read 3DM')
    layers = {layer.Index: layer for layer in m.Layers}
    by_id = {str(layer.Id): layer for layer in m.Layers}
    owners = {str(oid): str(d.Id) for d in m.InstanceDefinitions for oid in d.GetObjectIds()}
    rows = []
    for o in m.Objects:
        if not isinstance(o.Geometry, rh.Curve):
            continue
        a = o.Attributes
        layer = layers[a.LayerIndex]
        chain = []
        shown = bool(a.Visible)
        seen = set()
        while layer is not None and str(layer.Id) not in seen:
            seen.add(str(layer.Id))
            chain.append(layer.Name)
            shown = shown and layer.Visible
            layer = by_id.get(str(layer.ParentLayerId))
        oid = str(a.Id)
        rows.append(dict(id=oid, source_name=a.Name or '', source_layer='::'.join(reversed(chain)),
                         source_hidden=not shown, definition_id=owners.get(oid)))
    counts = Counter(r['source_layer'] for r in rows)
    return dict(standalone_curve_count=len(rows), by_layer=dict(sorted(counts.items())),
                inside_definitions=sum(r['definition_id'] is not None for r in rows), objects=rows,
                scope='Source curve objects, including curves inside block definitions; not face edges or placed-instance counts.')

def apply(scene, linework):
    if linework not in (*CHOICES, None):
        raise ValueError('Invalid linework policy')
    records = scene['records']; defs = scene['definitions']; report = scene['report']
    curves = {oid for oid, rec in records.items() if rec.get('line_only')}
    if curves and linework is None:
        raise ValueError('Standalone curves require explicit --linework keep or omit')
    removed = set()
    emptied = set()
    if linework == 'omit':
        removed.update(curves)
        for did in scene['definition_order']:
            original = defs[did]['object_ids']
            live = [oid for oid in original if oid not in removed
                    and records[oid].get('definition') not in emptied]
            removed.update(set(original) - set(live))
            if original and not live:
                emptied.add(did)
            defs[did]['object_ids'] = live
        removed.update(oid for oid, rec in records.items() if rec.get('definition') in emptied)
        def prune(nodes):
            out = []
            for n in nodes:
                if n['kind'] == 'object_ref':
                    if n['id'] not in removed: out.append(n)
                else:
                    n['children'] = prune(n['children'])
                    n['source_members'] = [oid for oid in n['source_members'] if oid not in removed]
                    if n['children']: out.append(n)
            return out
        scene['root'] = prune(scene['root'])
        for did in emptied: del defs[did]
        for d in defs.values(): d['nodes'] = prune(d['nodes'])
        scene['definition_order'] = [did for did in scene['definition_order'] if did not in emptied]
        for oid in removed: del records[oid]
        for key in ('failures', 'approximations'):
            report[key] = [r for r in report[key] if r.get('id') not in removed | emptied]
        tags_used = {r['layer'] for r in records.values()}
        scene['tags'] = {name: val for name, val in scene['tags'].items() if name in tags_used}
    report['delivery_linework'] = dict(choice=linework or 'none-present', curve_ids=sorted(curves),
        omitted_object_ids=sorted(removed), omitted_empty_definition_ids=sorted(emptied))

    def assign(entries):
        used = set()
        for entry, base in entries:
            name = base
            i = 2
            while name.casefold() in used:
                name = f'{base} ({i})'
                i += 1
            used.add(name.casefold())
            entry['display_name'] = name

    def layer_label(rec):
        name = clean(rec['layer'].split('::')[-1])
        return name if name.casefold() not in {'0', 'default', 'layer0', 'untagged'} else ''

    assign((d, clean(d['name']) or 'Assembly') for d in defs.values())
    def base(rec):
        result = clean(rec.get('source_name'))
        if result: return result
        if rec['kind'] == 'instance':
            return defs.get(rec.get('definition'), {}).get('display_name', 'Assembly')
        layer = layer_label(rec)
        return layer or ('Reference line' if rec.get('line_only') else 'Part')
    def items(nodes):
        for node in nodes:
            if node['kind'] == 'object_ref':
                rec = records[node['id']]
                yield rec, base(rec)
            else:
                labels = {layer_label(records[oid]) for oid in node['source_members']}
                label = labels.pop() if len(labels) == 1 else ''
                yield node, clean(node['name']) or label or 'Assembly'
    def label(nodes):
        assign(items(nodes))
        for node in nodes:
            if node['kind'] == 'rhino_group': label(node['children'])
    label(scene['root'])
    for d in defs.values(): label(d['nodes'])
    report['delivery_names'] = 'Verified human-readable Outliner labels; source names and IDs retained as provenance.'
