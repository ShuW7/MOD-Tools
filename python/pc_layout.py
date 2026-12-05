"""PC resource paths, with installed bundles taking precedence over downloaded data."""
import json
import re
from functools import lru_cache
from pathlib import Path, PurePosixPath

from bundle_paths import HOT, INSTALL, logical_name, resolve_bundle
from appearance_assets import appearance_bundles
from ui_cosmetics import resolve_bundles as cosmetic_bundles
import voice as voice_assets

RESOURCE_MANIFEST = '.qaqr-resources.json'
CHARACTER = re.compile(r'char_\d+_[a-z0-9]+', re.I)
CHARACTER_DIRS = ('chararts', 'skinpack', 'charpack', 'arts/dynchars', 'refs/fx/texture/overseas')
SHARED_BUNDLES = ('arts/charavatars/avatar_hub.ab', 'arts/charportraits/portraits_hub.ab', 'arts/dynchars/effect.ab')


def relative_path(value):
    if not isinstance(value, str) or not value or '\\' in value or ':' in value or any(ord(c) < 32 for c in value):
        raise ValueError('Invalid resource-relative path')
    parts = value.split('/')
    if any(part in ('', '.', '..') or part.endswith((' ', '.')) for part in parts):
        raise ValueError('Invalid resource-relative path')
    return PurePosixPath(value).as_posix()


def checked_file(root, relative):
    file = root / relative_path(relative)
    current = file
    while current != root:
        if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
            raise ValueError('Linked resource is not supported')
        current = current.parent
    if not file.resolve().is_relative_to(root.resolve()):
        raise ValueError('Resource escaped its root')
    return file


def game_roots(game_path):
    if not game_path:
        return []
    exe = Path(game_path).resolve()
    if exe.name.lower() != 'arknights.exe' or not exe.is_file():
        raise ValueError('Select Arknights.exe')
    return [exe.parent / INSTALL, exe.parent / HOT]


def character_hints(request):
    values = request.get('characterIds', [])
    if not isinstance(values, list) or len(values) > 1000 or any(not isinstance(value, str) or not CHARACTER.fullmatch(value) for value in values):
        raise ValueError('Invalid operator identities')
    return {value.lower() for value in values}


@lru_cache(maxsize=4)
def _bundle_index(root_values):
    # Keep complete logical paths; a basename alone may identify audio, art and
    # battle packages simultaneously. The first root wins for the same logical path.
    found = {}
    owners = {}
    for value in root_values:
        root = Path(value)
        if root.is_dir():
            for file in root.rglob('*.ab'):
                relative = file.relative_to(root).as_posix()
                if owners.setdefault(logical_name(relative), root) == root:
                    found.setdefault(relative.casefold(), (relative, file))
    return tuple(found.values())


def preferred_bundle(roots, relative):
    for root in roots:
        checked_file(root, relative)
        match = resolve_bundle([root], relative)
        if match:
            checked_file(root, match[0])
            return match
    return None


def requested_bundles(roots, requested):
    found = {}
    unresolved = []
    for value in requested:
        if not isinstance(value, str) or not value.lower().endswith('.ab'):
            continue
        value = relative_path(value)
        match = preferred_bundle(roots, value)
        if match:
            found[match[0].casefold()] = match
        else:
            unresolved.append(value)
    if not unresolved:
        return list(found.values())
    indexed = _bundle_index(tuple(str(root) for root in roots))
    by_name = {}
    for relative, file in indexed:
        by_name.setdefault(logical_name(file.name), []).append((relative, file))
    for value in unresolved:
        if not isinstance(value, str) or not value.lower().endswith('.ab'):
            continue
        value = relative_path(value).casefold()
        candidates = by_name.get(logical_name(PurePosixPath(value).name), [])
        exact_name = PurePosixPath(value).name
        value = logical_name(value)
        exact = [item for item in candidates if value == logical_name(item[0]) or value.endswith('/' + logical_name(item[0]))]
        if len(exact) == 1:
            candidates = exact
        elif len(candidates) > 1:
            parts = value.split('/')
            def score(item):
                other = logical_name(item[0]).split('/')
                count = 0
                for a, b in zip(reversed(parts), reversed(other)):
                    if a != b: break
                    count += 1
                return count
            best = max(map(score, candidates))
            candidates = [item for item in candidates if score(item) == best]
        if len({logical_name(item[0]) for item in candidates}) == 1:
            candidates = [item for item in candidates if item[1].name.casefold() == exact_name] or candidates
        if len(candidates) == 1:
            relative, file = candidates[0]
            root = next(root for root in roots if file.is_relative_to(root))
            checked_file(root, relative)
            found[relative.casefold()] = (relative, file)
    return list(found.values())


def current_bundles(roots, ids, requested=()):
    """Return one physical source for each full logical bundle path."""
    ids = {value.lower() for value in ids}
    requested = set(requested)
    found = {relative.casefold(): (relative, file) for relative, file in requested_bundles(roots, requested)}
    for root in roots:
        for category in CHARACTER_DIRS:
            directory = checked_file(root, category)
            if not directory.is_dir():
                continue
            iterator = directory.rglob('*.ab') if category.startswith('refs/') else directory.glob('*.ab')
            for file in iterator:
                if not ids.intersection(match.lower() for match in CHARACTER.findall(file.stem)):
                    continue
                relative = file.relative_to(root).as_posix()
                checked_file(root, relative)
                found.setdefault(relative.lower(), (relative, file))
        for relative in SHARED_BUNDLES:
            prefix = 'charavatars_' if 'charavatars' in relative else 'charportraits_' if 'charportraits' in relative else 'effect__texture_'
            if relative not in requested and PurePosixPath(relative).name not in requested and not any(value.startswith(prefix) for value in requested):
                continue
            file = checked_file(root, relative)
            if file.is_file():
                found.setdefault(relative.lower(), (relative, file))
    # Avatars and half-body portraits live in shared page bundles
    # (spritepack/ui_char_avatar_N.ab, spritepack/char_portrait_N.ab), so the
    # page that owns a requested asset has to be resolved from those bundles.
    if ids or requested:
        for relative, file in appearance_bundles(roots, ids, requested):
            found.setdefault(relative.casefold(), (relative, file))
    # Name card styles and home themes are one bundle per style/theme and are
    # selected by their resource name, not by an operator identity.
    if requested:
        for relative, file in cosmetic_bundles(roots, requested):
            found.setdefault(relative.casefold(), (relative, file))
        # Voice lines live in one bundle per character and language group.
        for relative, file in voice_assets.resolve_bundles(roots, ids, requested):
            found.setdefault(relative.casefold(), (relative, file))
    selected = {}
    for relative, _ in found.values():
        match = preferred_bundle(roots, relative)
        if match:
            selected[match[0].casefold()] = match
    return [selected[key] for key in sorted(selected)]


def read_bindings(root, roots=(), *, max_manifests=1000, voice_bindings=None, voice_dirs=()):
    """Read metadata next to each imported Mod, including deployed Mod subfolders."""
    bindings = {}
    resolved = {}
    manifests = sorted(root.rglob(RESOURCE_MANIFEST))
    if len(manifests) > max_manifests:
        raise ValueError('Too many resource manifests')
    for manifest in manifests:
        if any(part.lower().startswith(('disable_', 'disabled_')) for part in manifest.relative_to(root).parts[:-1]):
            continue
        checked_file(root, manifest.relative_to(root).as_posix())
        if manifest.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('Resource manifest is too large')
        data = json.loads(manifest.read_text(encoding='utf-8'))
        if data.get('schemaVersion') != 1 or not isinstance(data.get('resources'), list) or len(data['resources']) > 20000:
            raise ValueError('Invalid resource manifest')
        for item in data['resources']:
            file = checked_file(manifest.parent, item['file'])
            if (voice_bindings is not None and file in voice_bindings) or (file.suffix.lower() == '.wav' and manifest.parent in voice_dirs):
                continue
            bundle = relative_path(item['bundle'])
            target = relative_path(item['target'])
            if '/' in target or not bundle.lower().endswith('.ab'):
                raise ValueError('Invalid resource binding')
            if not file.is_file() or file in bindings:
                raise ValueError('Missing or duplicate resource binding')
            if roots and bundle not in resolved:
                match = preferred_bundle(roots, bundle)
                resolved[bundle] = match[0] if match else bundle
            bindings[file] = {'bundle': resolved.get(bundle, bundle), 'target': target}
    for file, binding in (voice_bindings or {}).items():
        if binding is None:
            continue
        bundle = binding['bundle']
        if roots and bundle not in resolved:
            match = preferred_bundle(roots, bundle)
            resolved[bundle] = match[0] if match else bundle
        bindings[file] = {**binding, 'bundle': resolved.get(bundle, bundle)}
    return bindings
