"""Persistent path and resource-name index for the installed Windows bundles."""
import json
import os
import re
import uuid
from collections import defaultdict
from pathlib import Path, PurePosixPath

import appearance_assets as appearance
import ui_cosmetics as cosmetics
import voice
from bundle_paths import logical_name
from pc_layout import CHARACTER, CHARACTER_DIRS, checked_file, relative_path
from worker import bundle_records, normalized


class OriginalIndex:
    def __init__(self, file, roots, version):
        self.file = Path(file)
        self.roots = roots
        self.version = version
        self.dirty = False
        self.names = {}
        paths = None
        try:
            data = json.loads(self.file.read_text(encoding='utf-8'))
            stored_version = data['version']
            # Earlier schema-1 indexes appended the worker package fingerprint.
            previous_game, _, component = stored_version.rpartition('|')
            game_matches = stored_version == version or (previous_game == version and re.fullmatch('[0-9a-f]{64}', component))
            if (game_matches and data['schema'] == 1 and data['roots'] == list(map(str, roots))
                    and isinstance(data['paths'], list) and isinstance(data['names'], dict)):
                paths, self.names = data['paths'], data['names']
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        if paths is None:
            paths = []
            for number, root in enumerate(roots):
                for directory, folders, files in os.walk(root):
                    folders[:] = sorted(name for name in folders if not os.path.isjunction(Path(directory, name)) and not Path(directory, name).is_symlink())
                    paths.extend((number, (Path(directory) / name).relative_to(root).as_posix())
                                 for name in sorted(files) if name.lower().endswith('.ab'))
            self.dirty = True
        self.paths = paths
        self.by_path = defaultdict(list)
        self.by_character = defaultdict(list)
        self.by_area = defaultdict(list)
        self.by_stem = defaultdict(list)
        self.cosmetics = defaultdict(list)
        self.voices = defaultdict(dict)
        for number, relative in paths:
            key = logical_name(relative)
            self.by_path[key].append((number, relative))
        for key, choices in self.by_path.items():
            row = choices[0]
            stem = PurePosixPath(key).stem
            self.by_stem[normalized(stem)].append(row)
            physical_stem = normalized(PurePosixPath(row[1]).stem)
            if physical_stem != normalized(stem):
                self.by_stem[physical_stem].append(row)
            for area in (*CHARACTER_DIRS, 'spritepack'):
                if key.startswith(area + '/'):
                    self.by_area[area].append(row)
                    for character in CHARACTER.findall(stem):
                        self.by_character[area, character].append(row)
                    break
            family = cosmetics.family_of_bundle(key)
            if family:
                self.cosmetics[family].append(cosmetics.bundle_id(key))
            group = voice.family_of_bundle(key)
            if group:
                self.voices[group][normalized(stem)] = stem
        self.cosmetics = {family: sorted(names, key=len, reverse=True) for family, names in self.cosmetics.items()}
        self.voice_names = {group: sorted(names, key=len, reverse=True) for group, names in self.voices.items()}

    def save(self):
        if not self.dirty:
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        stage = self.file.with_name(f'.{self.file.name}-{uuid.uuid4().hex}')
        try:
            stage.write_text(json.dumps({'schema': 1, 'version': self.version, 'roots': list(map(str, self.roots)),
                                         'paths': self.paths, 'names': self.names}, separators=(',', ':')), encoding='utf-8')
            stage.replace(self.file)
        finally:
            stage.unlink(missing_ok=True)

    def exact(self, relative):
        relative = relative_path(relative)
        choices = self.by_path.get(logical_name(relative), [])
        for number, path in choices:
            if path.casefold() == relative.casefold() and number == choices[0][0]:
                return number, path
        first = [row for row in choices if row[0] == choices[0][0]]
        if len(first) > 1:
            raise ValueError('Ambiguous AssetBundle target: ' + relative)
        return first[0] if first else None

    def original(self, row):
        number, relative = row
        return checked_file(self.roots[number], relative)

    def targets(self, row, *, page=False):
        original = self.original(row)
        stat = original.stat()
        key = str(row[0]) + '/' + row[1]
        version = [stat.st_size, stat.st_mtime_ns, stat.st_ino, page]
        cached = self.names.get(key)
        if cached and cached[0] == version:
            return cached[1]
        targets = ([record[4] for record in appearance.read_page(original)] if page else
                   [record['target'] for record in bundle_records(original)[0]])
        self.names[key] = [version, targets]
        self.dirty = True
        return targets

    def aliases(self, value):
        parsed = cosmetics.split_target(value, self.cosmetics, with_original=True)
        if not parsed:
            return []
        family, identifier, role, alias = parsed
        prefixes = cosmetics.role_prefixes(family, alias)
        default = [cosmetics.target_name(family, identifier, role)]
        row = self.exact(cosmetics.bundle_relative(family, identifier))
        if not row or not prefixes:
            return default
        prefix = cosmetics.target_name(family, identifier, '')[:-4]
        return [target for target in self.targets(row) if target.startswith(prefix) and
                any(target[len(prefix):-4] == role or target[len(prefix):-4].startswith(role + '_') for role in prefixes)] or default

    def candidates(self, key, bundle, ids):
        if bundle:
            row = self.exact(bundle)
            if not row:
                logical = logical_name(bundle)
                matches = self.by_stem[normalized(PurePosixPath(logical).stem)]
                specific = [entry for entry in matches if logical.endswith('/' + logical_name(entry[1]))]
                chosen = specific or matches
                row = chosen[0] if len(chosen) == 1 else None
            return [[row]] if row else []
        if parsed := cosmetics.split_target(key, self.cosmetics):
            row = self.exact(cosmetics.bundle_relative(*parsed[:2]))
            return [[row]] if row else []
        if parsed := voice.split_target(key, self.voice_names):
            group, character, _clip = parsed
            row = self.exact(voice.bundle_relative(group, self.voices[group][character]))
            return [[row]] if row else []
        for family, meta in appearance.FAMILIES.items():
            if key.startswith(meta['prefix'] + '_'):
                prefix = meta['bundle'].split('{page}')[0]
                return [[row for row in self.by_area['spritepack'] if row[1].lower().startswith(prefix)]]
        if '__texture_' in key:
            return [self.by_stem[key.split('__texture_', 1)[0]]]
        characters = set(CHARACTER.findall(key)) or ids
        static = re.fullmatch(r'(?:sp_)?char_\d+_[a-z0-9]+(?:_[a-z0-9]+)*\.png', key)
        if static:
            areas = ('chararts', 'skinpack') if re.fullmatch(r'char_\d+_[a-z0-9]+(?:_\d+)?\.png', key) else ('skinpack', 'chararts')
        elif key.startswith(('front_', 'back_', 'build_', 'token_', 'trap_')):
            areas = ('charpack', 'skinpack', 'refs/fx/texture/overseas')
        elif key.startswith(('dyn_', 'sp_dyn_', 'entry_')):
            areas = ('arts/dynchars', 'skinpack', 'chararts')
        else:
            return [[row for area in CHARACTER_DIRS for character in sorted(characters)
                     for row in self.by_character[area, character]]]
        return [[row for character in sorted(characters) for row in self.by_character[area, character]] for area in areas]

    def find(self, key, bundle, ids):
        for group in self.candidates(key, bundle, ids):
            matches = []
            for row in dict.fromkeys(group):
                page = not bundle and row[1].lower().startswith(('spritepack/ui_char_avatar_', 'spritepack/char_portrait_'))
                for target in dict.fromkeys(self.targets(row, page=page)):
                    if normalized(target) == key:
                        matches.append((row[1], self.original(row), target))
            if matches:
                return matches
        return []
