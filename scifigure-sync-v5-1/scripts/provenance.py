"""Resolve original element paths before CSS flattening. Never invent a source fragment."""
from pathlib import Path
from urllib.parse import unquote

from common import inside, need, sha
from draw import parse, tag


def locators(raw):
    """Index exactly the same temporary selectors as scan, including ID collisions."""
    digest = sha(raw)
    original = parse(raw)
    indexed = parse(raw, auto=True)
    paths = {original: []}
    result = {}
    for element, scanned in zip(original.iter(), indexed.iter()):
        path = paths.pop(element)
        key = scanned.get('id')
        loc = dict(sha256=digest, path=path, tag=tag(element))
        loc['id' if element.get('id') else 'scan_id'] = key
        result[key] = loc
        paths.update((child, path+[i]) for i, child in enumerate(element))
    return result


def locate(raw, target):
    """target is a real ID or scan selector, without a leading #."""
    need(isinstance(target, str) and target, 'expected an SVG selector')
    result = locators(raw)
    need(target in result, 'unknown source selector '+target)
    return result[target]


def verify(raw, loc, target=None):
    """Verify the binding against exact original bytes and optional expected selector."""
    need(isinstance(loc, dict) and loc.get('sha256') == sha(raw), 'source digest mismatch')
    need(isinstance(loc.get('path'), list) and all(type(i) is int and i >= 0 for i in loc['path']),
         'invalid source element path')
    key = loc.get('id', loc.get('scan_id'))
    need(target is None or key == target, 'selector mismatch')
    need(locate(raw, key) == loc, 'source locator changed for '+key)
    return True


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)


def _resolve(name, src, out):
    for prefix, root in (('/input/',src), ('input/',src), ('/app/output/',out), ('output/',out)):
        if name.startswith(prefix):
            p = inside(root, name[len(prefix):])
            need(p.is_file(), 'missing SVG '+name)
            return p
    paths = {inside(root,name) for root in (src,out)}
    found = [p for p in paths if p.is_file()]
    need(found, 'missing SVG '+name)
    need(len(found) == 1, 'ambiguous SVG, specify input/ or output/ for '+name)
    return found[0]


def check_links(mapping, input_root, output_root):
    """Check standalone SVG fragment strings with real IDs from the named files."""
    src, out = Path(input_root), Path(output_root)
    cache, errors, count = {}, [], 0
    for ref in _strings(mapping):
        if not isinstance(ref, str) or '.svg#' not in ref.lower():
            continue
        try:
            name, _, ident = ref.strip().partition('#')
            name, ident = unquote(name, errors='strict'), unquote(ident, errors='strict')
            need(name.lower().endswith('.svg') and ident and '#' not in ident and
                 not any(c.isspace() for c in ident), 'invalid SVG fragment')
            p = _resolve(name, src, out)
            if p not in cache:
                cache[p] = {e.get('id') for e in parse(p.read_bytes()).iter() if e.get('id')}
            need(ident in cache[p], 'missing original ID in named SVG')
            count += 1
        except (ValueError, OSError, RuntimeError) as err:
            errors.append(f'{ref[:160]} ({err})')
    need(not errors, f'{len(errors)} invalid SVG links: '+', '.join(errors[:8]))
    return count
