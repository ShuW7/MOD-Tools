"""Bundle reuse is local to verified inputs and the selected game original."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python'))
from bundle_builder import build_bundles, digest, loose_bundle_plan


class BundleReuse(unittest.TestCase):
    def test_prebuilt_reuses_untouched_bundle_and_rebuilds_missing_or_stale_entries(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('QAQR_TEST_TMP')) as directory:
            root = Path(directory)
            game = root / 'game' / 'Arknights.exe'
            bundle_dir = 'Arknights_Data/StreamingAssets/AB/Windows/arts/dynchars'
            originals = game.parent / bundle_dir
            originals.mkdir(parents=True)
            game.touch()
            source = root / 'Resources'
            mod = source / 'mod-id'
            mod.mkdir(parents=True)
            (mod / 'mod.ini').write_text(f'[mod]\ntype=assetbundle\nkey_root={bundle_dir}\n')
            names = ('changed.ab', 'corrupt.ab', 'original_changed.ab', 'removed.ab', 'same.ab')
            for name in names:
                (originals / name).write_bytes(b'UnityFS game ' + name.encode())
                (mod / name).write_bytes(b'UnityFS mod ' + name.encode())
            request = {'gamePath': str(game), 'source': str(source)}
            previous = root / 'PC-Bundles'
            initial = build_bundles(dict(request, output=str(previous)))
            self.assertEqual(initial['reusedBundleCount'], 0)
            self.assertEqual(initial['rebuiltBundleCount'], len(names))
            (previous / '.qaqr-generated').write_text('arknights-bundles-v1')
            (mod / 'changed.ab').write_bytes(b'UnityFS changed')
            (previous / 'bundles' / bundle_dir / 'corrupt.ab').write_bytes(b'invalid cache')
            (originals / 'original_changed.ab').write_bytes(b'UnityFS game update')
            (mod / 'removed.ab').unlink()

            output = root / 'bundle-build-stage'
            reuse = {'root': str(previous), 'bundles': initial['bundles']}
            with patch.object(Path, 'hardlink_to', side_effect=OSError('no hardlink support')):
                result = build_bundles(dict(request, output=str(output), reuse=reuse))
            self.assertEqual(result['reusedBundleCount'], 1)
            self.assertEqual(result['rebuiltBundleCount'], 3)
            old = {Path(row['logical']).name: row for row in initial['bundles']}
            new = {Path(row['logical']).name: row for row in result['bundles']}
            self.assertNotIn('removed.ab', new)
            self.assertEqual(new['same.ab'], old['same.ab'])
            self.assertEqual(new['corrupt.ab'], old['corrupt.ab'])
            self.assertNotEqual(new['changed.ab']['buildKey'], old['changed.ab']['buildKey'])
            self.assertNotEqual(new['original_changed.ab']['buildKey'], old['original_changed.ab']['buildKey'])
            for name, row in new.items():
                with self.subTest(name=name):
                    self.assertEqual((output / row['replacement']).read_bytes(), (mod / name).read_bytes())
            self.assertEqual((previous / old['corrupt.ab']['replacement']).read_bytes(), b'invalid cache')

    def test_loose_cache_hit_discovers_bindings_without_loading_an_editable_bundle(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('QAQR_TEST_TMP')) as directory:
            root = Path(directory)
            game = root / 'game' / 'Arknights.exe'
            logical = 'spritepack/ui_char_avatar_0.ab'
            original = game.parent / 'Arknights_Data/StreamingAssets/AB/Windows' / logical
            original.parent.mkdir(parents=True)
            original.write_bytes(b'game bundle')
            game.touch()
            source = root / 'Resources'
            mod = source / 'mod-id'
            mod.mkdir(parents=True)
            texture = mod / 'portrait.png'
            texture.write_bytes(b'image')
            (mod / '.qaqr-resources.json').write_text(json.dumps({
                'schemaVersion': 1, 'resources': [{'file': texture.name, 'target': texture.name, 'bundle': logical}],
            }))
            row = loose_bundle_plan(source, original.relative_to(game.parent).as_posix(), digest(original), logical,
                                    [(texture.name, texture)], {}, set(), digest)
            previous = root / 'PC-Bundles'
            previous_bundle = previous / row['replacement']
            previous_bundle.parent.mkdir(parents=True)
            previous_bundle.write_bytes(b'previously verified bundle')
            (previous / '.qaqr-generated').write_text('arknights-bundles-v1')
            row.update(resources=[texture.name], replacementSha256=digest(previous_bundle))

            output = root / 'bundle-build-stage'
            request = {'gamePath': str(game), 'source': str(source), 'output': str(output),
                       'reuse': {'root': str(previous), 'bundles': [row]}}
            with patch('bundle_builder.bundle_records', return_value=([{'target': texture.name}], [], [19])) as discover:
                result = build_bundles(request)
            discover.assert_called_once_with(original)
            self.assertEqual(result['reusedBundleCount'], 1)
            self.assertEqual(result['rebuiltBundleCount'], 0)
            self.assertEqual(result['bundles'], [row])
            self.assertEqual((output / row['replacement']).read_bytes(), previous_bundle.read_bytes())

    def test_loose_key_includes_all_ordered_shared_pack_contributors(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('QAQR_TEST_TMP')) as directory:
            source = Path(directory)
            first, second, alpha = [source / name for name in ('first.png', 'second.png', 'first[alpha].png')]
            for file in (first, second, alpha):
                file.write_bytes(file.name.encode())
            logical = 'spritepack/ui_char_avatar_0.ab'
            original = 'Arknights_Data/StreamingAssets/AB/Windows/' + logical
            targets = [('first.png', first), ('first.png', second)]
            alpha_by_key = {'first.png': alpha}
            relevant = tuple(sorted((file.name, digest(file)) for file in (first, second)))
            unused = ((first.name, digest(first)), ('unused.png', '00'))

            def plan(targets=targets, approvals=frozenset({relevant}), original_hash='original-sha'):
                return loose_bundle_plan(source, original, original_hash, logical, targets, alpha_by_key, approvals, digest)

            unchanged = plan()
            self.assertEqual(unchanged['inputs'], sorted([file.name for file in (first, second, alpha)]))
            self.assertEqual(unchanged, plan(approvals={relevant, unused}))
            for edited in (plan(targets=targets[::-1]), plan(targets=targets[:1]), plan(approvals=set()), plan(original_hash='updated-sha')):
                self.assertNotEqual(unchanged['buildKey'], edited['buildKey'])
            alpha.write_bytes(b'new alpha mapping')
            self.assertNotEqual(unchanged['buildKey'], plan()['buildKey'])


if __name__ == '__main__':
    unittest.main()
