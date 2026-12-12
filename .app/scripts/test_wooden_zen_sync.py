import copy
import datetime as dt
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

import yaml
import wooden_zen_sync as sync


def command(directory, *args):
    return subprocess.check_output(['git', *args], cwd=directory, stderr=subprocess.STDOUT).decode().strip()


def source_post(slug='alpha', body='An original thought.', draft=False):
    header = {'title': slug.title(), 'date': '2020-12-18', 'cdate': '2020-12-18', 'draft': draft,
              'original_published_at': '2020-12-18T16:17:45.986000Z', 'source_id': 'original-' + slug}
    return ('---\n' + yaml.safe_dump(header, sort_keys=False) + '---\n\n' + body + '\n').encode()


def manifest_post(slug):
    return {'slug': slug, 'publication_slug': slug, 'title': slug.title(), 'date': '2020-12-18',
            'original_published_at': '2020-12-18T16:17:45.986000Z', 'markdown_file': 'posts/' + slug + '.md',
            'images': []}


class PublicCopyTests(unittest.TestCase):
    def test_preserves_original_date_body_and_localizes_image(self):
        post = manifest_post('alpha')
        asset = {'media/alpha/photo.jpg': {'sha256': 'a' * 64, 'public_path': 'media/wooden-zen/alpha/photo.jpg'}}
        raw = source_post(body='Exact words. <img src="../media/alpha/photo.jpg" alt="Original caption">', draft=True)
        public, marker = sync.public_copy(raw, post, asset, force_publish=True)
        header, body = public.decode()[4:].split('\n---\n', 1)
        data = yaml.safe_load(header)
        self.assertEqual(str(data['date']), '2020-12-18')
        self.assertEqual(str(data['cdate']), '2020-12-18')
        self.assertTrue(data['wooden_zen_import'])
        self.assertFalse(data['draft'])
        self.assertIn('Exact words. <img src="media/wooden-zen/alpha/photo.jpg" alt="Original caption">', body)
        self.assertIn(marker, body)
        self.assertIn('draft: true', raw.decode())
        changed_assets = copy.deepcopy(asset)
        changed_assets['media/alpha/photo.jpg']['sha256'] = 'b' * 64
        self.assertNotEqual(marker, sync.public_copy(raw, post, changed_assets, True)[1])

    def test_draft_does_not_publish_private_body(self):
        public, marker = sync.public_copy(source_post(body='Private revision file:///Users/Will/private.jpg', draft=True), manifest_post('alpha'), {})
        self.assertIsNone(marker)
        self.assertNotIn(b'Private revision', public)
        self.assertIn(b'draft: true', public)

    def test_rejects_changed_dates_private_links_and_unknown_images(self):
        raw = source_post()
        with self.assertRaisesRegex(sync.SyncError, 'original date'):
            sync.public_copy(raw.replace(b'2020-12-18', b'2026-12-11', 1), manifest_post('alpha'), {})
        with self.assertRaisesRegex(sync.SyncError, 'private'):
            sync.public_copy(source_post(body='[private](file:///Users/Will/private.md)'), manifest_post('alpha'), {})
        with self.assertRaisesRegex(sync.SyncError, 'outside'):
            sync.public_copy(source_post(body='<img src="../media/new/photo.jpg">'), manifest_post('alpha'), {})
        with self.assertRaisesRegex(sync.SyncError, 'one explicit'):
            sync.public_copy(raw.replace(b'draft: false', b'draft: false\ndraft: false'), manifest_post('alpha'), {})

    def test_preserves_only_documented_original_empty_records(self):
        original = manifest_post('alpha')
        empty_title = source_post().replace(b'title: Alpha', b'title: ""')
        with self.assertRaisesRegex(sync.SyncError, 'post title'):
            sync.public_copy(empty_title, original, {})
        blank_original = {**original, 'title': ''}
        payload, marker = sync.public_copy(empty_title, blank_original, {})
        self.assertIn(b"title: ''", payload)
        self.assertIsNotNone(marker)
        empty_body = source_post(body='')
        with self.assertRaisesRegex(sync.SyncError, 'empty'):
            sync.public_copy(empty_body, original, {})
        blank_body_original = {**original, 'conversion': {'source_text_sha256': sync.digest(b'')}}
        payload, marker = sync.public_copy(empty_body, blank_body_original, {})
        self.assertIsNotNone(marker)
        self.assertIn(b'wooden_zen_import: true', payload)


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='wooden-zen-sync-test-')
        self.base = Path(self.temporary.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.remote = self.base / 'remote.git'
        command(self.base, 'init', '--bare', str(self.remote))
        command(self.repo, 'init', '-b', 'main')
        command(self.repo, 'config', 'user.name', 'Publication fixture')
        command(self.repo, 'config', 'user.email', 'publication@example.invalid')
        command(self.repo, 'remote', 'add', 'origin', str(self.remote))
        self.source = self.base / 'source'
        (self.source / 'posts').mkdir(parents=True)
        (self.source / 'media/alpha').mkdir(parents=True)
        self.image = b'\xff\xd8\xfforiginal-photo'
        (self.source / 'media/alpha/photo.jpg').write_bytes(self.image)
        self.posts = [manifest_post('alpha'), manifest_post('beta')]
        self.posts[0]['images'] = [{'local_path': 'media/alpha/photo.jpg', 'sha256': sync.digest(self.image)}]
        self.manifest = {'posts': self.posts}
        (self.source / 'manifest.json').write_text(json.dumps(self.manifest))
        self.assets = sync.asset_catalog(self.manifest)
        for post in self.posts:
            body = 'Original ' + post['slug'] + '.'
            if post['slug'] == 'alpha':
                body += '\n\n<img src="../media/alpha/photo.jpg" alt="Original photograph">'
            raw = source_post(post['slug'], body)
            (self.source / post['markdown_file']).write_bytes(raw)
            public, _ = sync.public_copy(raw, post, self.assets)
            (self.repo / (post['slug'] + '.md')).write_bytes(public)
        target = self.repo / 'media/wooden-zen/alpha/photo.jpg'
        target.parent.mkdir(parents=True)
        target.write_bytes(self.image)
        (self.repo / 'unrelated.md').write_text('Already published.\n')
        command(self.repo, 'add', '--', 'alpha.md', 'beta.md', 'media/wooden-zen/alpha/photo.jpg', 'unrelated.md')
        command(self.repo, 'commit', '-m', 'Initial fixture publication')
        command(self.repo, 'push', '-u', 'origin', 'main')
        self.revision = command(self.repo, 'rev-parse', 'HEAD')
        self.state = self.base / 'state/sync.json'
        self.shared_lock = self.base / 'state/shared.lock'
        sync.initialize_state(self.repo, self.source, self.state, self.manifest, self.revision,
                              origin=str(self.remote), site='https://fixture.invalid/n/')

    def tearDown(self):
        self.temporary.cleanup()

    def run_once(self, moment, verify=lambda _url, _marker: True):
        return sync.sync_once(self.repo, self.source, self.state, self.shared_lock,
                              clock=lambda: moment, verify=verify)

    def edit(self, slug, wording):
        path = self.source / 'posts' / (slug + '.md')
        path.write_bytes(path.read_bytes().replace(('Original ' + slug + '.').encode(), wording.encode()))

    def test_two_saved_posts_batch_without_touching_staged_work(self):
        (self.repo / 'unrelated.md').write_text('Unfinished personal edit.\n')
        command(self.repo, 'add', '--', 'unrelated.md')
        self.edit('alpha', 'Saved alpha edit.')
        self.edit('beta', 'Saved beta edit.')
        self.assertIn('save to finish', self.run_once(1000))
        self.assertEqual(command(self.repo, 'rev-parse', 'HEAD'), self.revision)
        urls = []
        self.assertIn('Confirmed live', self.run_once(1003, lambda url, marker: urls.append((url, marker)) or True))
        self.assertEqual(len(urls), 2)
        self.assertEqual(command(self.repo, 'diff', '--cached', '--name-only'), 'unrelated.md')
        self.assertEqual(command(self.remote, 'show', 'main:unrelated.md'), 'Already published.')
        self.assertIn('Saved alpha edit.', command(self.remote, 'show', 'main:alpha.md'))
        self.assertIn('2020-12-18', command(self.remote, 'show', 'main:alpha.md'))
        self.assertEqual(command(self.repo, 'rev-list', '--count', 'HEAD'), '2')
        with mock.patch.object(sync, 'git', side_effect=AssertionError('No Git or network work should occur without changes.')):
            self.assertEqual(self.run_once(1004), 'Up to date. Confirmed live.')

    def test_failed_push_retries_same_commit_and_latest_save_follows(self):
        self.edit('alpha', 'First saved edit.')
        self.run_once(1000)
        real_git = sync.git
        def interrupted(repo, *args):
            if args[0] == 'push':
                raise sync.SyncError('Fixture network unavailable')
            return real_git(repo, *args)
        with mock.patch.object(sync, 'git', side_effect=interrupted):
            with self.assertRaisesRegex(sync.SyncError, 'network unavailable'):
                self.run_once(1003)
        pending_revision = command(self.repo, 'rev-parse', 'HEAD')
        self.assertEqual(json.loads(self.state.read_text())['pending']['phase'], 'committed')
        source = self.source / 'posts/alpha.md'
        source.write_bytes(source.read_bytes().replace(b'First saved edit.', b'Newest saved edit.'))
        self.assertIn('Confirmed live', self.run_once(1004))
        self.assertEqual(command(self.repo, 'rev-parse', 'HEAD'), pending_revision)
        self.assertIn('First saved edit.', command(self.remote, 'show', 'main:alpha.md'))
        self.run_once(1005)
        self.assertIn('Confirmed live', self.run_once(1008))
        self.assertIn('Newest saved edit.', command(self.remote, 'show', 'main:alpha.md'))

    def test_live_confirmation_is_separate_from_push(self):
        self.edit('alpha', 'A saved edit awaiting deployment.')
        self.run_once(1000)
        self.assertIn('not yet confirmed', self.run_once(1003, lambda _url, _marker: False))
        self.assertEqual(json.loads(self.state.read_text())['pending']['phase'], 'pushed')
        with mock.patch.object(sync, 'git', side_effect=AssertionError('Pushed revisions should only need live verification.')):
            self.assertIn('Confirmed live', self.run_once(1004))

    def test_corrected_save_can_replace_an_unconfirmed_failed_deployment(self):
        self.edit('alpha', 'First saved edit.')
        self.run_once(1000)
        self.assertIn('not yet confirmed', self.run_once(1003, lambda _url, _marker: False))
        source = self.source / 'posts/alpha.md'
        source.write_bytes(source.read_bytes().replace(b'First saved edit.', b'Corrected saved edit.'))
        self.assertIn('not yet confirmed', self.run_once(1004, lambda _url, _marker: False))
        attempts = []
        def deployment(url, marker):
            attempts.append(marker)
            return b'Corrected saved edit.' in (self.repo / 'alpha.md').read_bytes()
        self.assertIn('Confirmed live', self.run_once(1007, deployment))
        self.assertIn('Corrected saved edit.', command(self.remote, 'show', 'main:alpha.md'))
        self.assertIsNone(json.loads(self.state.read_text())['pending'])

    def test_independently_edited_public_copy_is_preserved(self):
        (self.repo / 'alpha.md').write_text('An independent edit in the publication folder.\n')
        self.edit('alpha', 'An authoring-folder edit.')
        self.run_once(1000)
        with self.assertRaisesRegex(sync.SyncError, 'edited separately'):
            self.run_once(1003)
        self.assertEqual((self.repo / 'alpha.md').read_text(), 'An independent edit in the publication folder.\n')
        self.assertEqual(command(self.repo, 'rev-parse', 'HEAD'), self.revision)

    def test_remote_changes_stop_without_merge_or_overwrite(self):
        other = self.base / 'other'
        command(self.base, 'clone', '--branch', 'main', str(self.remote), str(other))
        command(other, 'config', 'user.name', 'Other editor')
        command(other, 'config', 'user.email', 'other@example.invalid')
        (other / 'remote-only.md').write_text('Another legitimate update.\n')
        command(other, 'add', '--', 'remote-only.md')
        command(other, 'commit', '-m', 'Other update')
        command(other, 'push', 'origin', 'main')
        before = (self.repo / 'alpha.md').read_bytes()
        self.edit('alpha', 'My saved edit.')
        self.run_once(1000)
        with self.assertRaisesRegex(sync.SyncError, 'reconciliation'):
            self.run_once(1003)
        self.assertEqual((self.repo / 'alpha.md').read_bytes(), before)
        self.assertEqual(command(self.repo, 'rev-parse', 'HEAD'), self.revision)

    def test_image_save_rebuilds_referencing_post_marker(self):
        original_marker = json.loads(self.state.read_text())['posts']['alpha']['marker']
        (self.source / 'media/alpha/photo.jpg').write_bytes(b'\xff\xd8\xffupdated-photo')
        self.run_once(1000)
        markers = []
        self.assertIn('Confirmed live', self.run_once(1003, lambda _url, marker: markers.append(marker) or True))
        self.assertEqual(len(markers), 1)
        self.assertNotEqual(markers[0], original_marker)
        self.assertEqual((self.repo / 'media/wooden-zen/alpha/photo.jpg').read_bytes(), b'\xff\xd8\xffupdated-photo')

    def test_draft_image_edit_stays_private_until_its_post_is_released(self):
        path = self.source / 'posts/alpha.md'
        path.write_bytes(path.read_bytes().replace(b'draft: false', b'draft: true'))
        (self.source / 'media/alpha/photo.jpg').write_bytes(b'\xff\xd8\xffprivate-new-photo')
        self.run_once(1000)
        self.assertIn('Confirmed live', self.run_once(1003))
        self.assertIn('draft: true', command(self.remote, 'show', 'main:alpha.md'))
        self.assertEqual((self.repo / 'media/wooden-zen/alpha/photo.jpg').read_bytes(), self.image)
        with mock.patch.object(sync, 'git', side_effect=AssertionError('Draft-only image edits must not push.')):
            self.assertIn('stay unpublished', self.run_once(1004))
        path.write_bytes(path.read_bytes().replace(b'draft: true', b'draft: false'))
        self.assertIn('stay unpublished', self.run_once(1005))
        self.assertIn('Confirmed live', self.run_once(1008))
        self.assertEqual((self.repo / 'media/wooden-zen/alpha/photo.jpg').read_bytes(), b'\xff\xd8\xffprivate-new-photo')

    def test_original_source_identity_is_immutable_after_initialization(self):
        state = json.loads(self.state.read_text())
        self.assertEqual(state['posts']['alpha']['source_id'], 'original-alpha')
        path = self.source / 'posts/alpha.md'
        path.write_bytes(path.read_bytes().replace(b'source_id: original-alpha', b'source_id: a-different-post'))
        self.run_once(1000)
        with self.assertRaisesRegex(sync.SyncError, 'post identity'):
            self.run_once(1003)

    def test_new_unmanaged_post_is_not_enrolled(self):
        (self.source / 'posts/unreviewed.md').write_bytes(source_post('unreviewed', 'Not enrolled.'))
        self.assertEqual(self.run_once(1000), 'Up to date. Confirmed live.')
        self.assertFalse((self.repo / 'unreviewed.md').exists())

    def test_initialization_requires_confirmed_pushed_revision(self):
        with self.assertRaisesRegex(sync.SyncError, 'confirmed live'):
            sync.initialize_state(self.repo, self.source, self.base / 'uninitialized.json', self.manifest, 'wrong', origin=str(self.remote))


if __name__ == '__main__':
    unittest.main()
