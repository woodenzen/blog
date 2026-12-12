#!/usr/bin/python3
"""Publish saved edits to the reviewed Wooden Zen files; never enroll other notes."""
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / '.app/imports/wooden-zen/full-2026-12-11'
STATE = ROOT / '.app/imports/wooden-zen/sync-state.json'
SHARED_LOCK = Path.home() / 'Library/Application Support/Bear Archive Blog/sync.lock'
ORIGIN = 'https://github.com/woodenzen/blog'
SITE = 'https://notes.willsimpson.org/n/'
MARKER = re.compile(r'\n?<!-- wooden-zen-revision: [0-9a-f]{64} -->\n?')
SLUG = re.compile(r'[a-z0-9][a-z0-9-]*\Z')
MEDIA_REFERENCE = re.compile(r'''(?:(?:src|href)\s*=\s*["']|\]\(<?)(\.\./media/[^\s"'<>\)]+)''', re.I)


class SyncError(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.sync-', delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_state(path, state):
    atomic(path, (json.dumps(state, ensure_ascii=False, indent=2) + '\n').encode())


def safe_path(root, relative):
    if not isinstance(relative, str) or Path(relative).is_absolute():
        raise SyncError('Expected a relative managed path.')
    path = root / relative
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise SyncError('A managed path leaves its configured folder: ' + relative)
    return path


def asset_catalog(manifest):
    assets = {}
    for post in manifest['posts']:
        for image in post.get('images', []):
            relative = image['local_path']
            if not relative.startswith('media/') or '..' in Path(relative).parts:
                raise SyncError('Invalid imported image identity.')
            old = assets.get(relative)
            if old and old['sha256'] != image['sha256']:
                raise SyncError('Conflicting imported image identity.')
            assets[relative] = {'sha256': image['sha256'], 'public_path': 'media/wooden-zen/' + relative[6:]}
    return assets


def timestamp(value):
    if isinstance(value, dt.datetime):
        parsed = value
    else:
        parsed = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise SyncError('Keep the original publication timestamp and timezone.')
    return parsed.astimezone(dt.timezone.utc)


def original_empty_flags(post):
    """Retain genuinely empty original records without permitting accidental erasure."""
    empty_title = post.get('allow_empty_title')
    if empty_title is None:
        empty_title = isinstance(post.get('title'), str) and not post['title'].strip()
    empty_body = post.get('allow_empty_body')
    if empty_body is None:
        empty_body = (post.get('conversion', {}).get('source_text_sha256') == digest(b'')
                      and not post.get('images') and not post.get('unavailable_images'))
    return bool(empty_title), bool(empty_body)


def public_copy(raw, post, assets, force_publish=False):
    """Return (public bytes, revision marker); source text is never rewritten."""
    text = raw.decode('utf-8-sig').replace('\r\n', '\n')
    if not text.startswith('---\n') or '\n---\n' not in text[4:]:
        raise SyncError('Restore the post’s YAML header.')
    header, body = text[4:].split('\n---\n', 1)
    data = yaml.safe_load(header)
    switches = re.findall(r'^draft:[^\n]*', header, re.M)
    if (not isinstance(data, dict) or len(switches) != 1 or type(data.get('draft')) is not bool
            or not re.fullmatch(r'draft:[ \t]*(?:true|false)[ \t]*(?:#.*)?', switches[0])):
        raise SyncError('Keep one explicit draft: true or draft: false line.')
    if str(data.get('date'))[:10] != post['date'] or str(data.get('cdate'))[:10] != post['date']:
        raise SyncError('Keep the original date and cdate for ' + post['slug'])
    if timestamp(data.get('original_published_at')) != timestamp(post['original_published_at']):
        raise SyncError('Keep the original publication timestamp for ' + post['slug'])
    if data.get('source_id') != post.get('source_id', data.get('source_id')):
        raise SyncError('Keep the original post identity.')
    allow_empty_title, allow_empty_body = original_empty_flags(post)
    if not isinstance(data.get('title'), str) or (not data['title'].strip() and not allow_empty_title):
        raise SyncError('Keep a nonempty post title.')
    data['wooden_zen_import'] = True
    data['draft'] = False if force_publish else data['draft']
    if data['draft']:
        hidden = {key: data[key] for key in ('title', 'date', 'cdate', 'draft', 'wooden_zen_import')}
        return ('---\n' + yaml.safe_dump(hidden, allow_unicode=True, sort_keys=False) + '---\n').encode(), None
    if not body.strip() and not allow_empty_body:
        raise SyncError('The public post is empty.')
    if re.search(r'(?:file|thearchive|bear2?|evernote)://|/Users/|!\[\[', body, re.I):
        raise SyncError('Replace private attachment/note links before saving a public post.')
    body = MARKER.sub('\n', body)
    references = []
    for match in MEDIA_REFERENCE.finditer(body):
        reference = html.unescape(match.group(1))
        parsed = urllib.parse.urlsplit(reference)
        source_path = urllib.parse.unquote(parsed.path[3:])
        if source_path not in assets:
            raise SyncError('Image is outside the imported image catalog: ' + source_path)
        references.append(source_path)
    body = MEDIA_REFERENCE.sub(lambda match: match.group(0).replace('../media/', 'media/wooden-zen/', 1), body)
    # Catch unsupported local image paths rather than silently publishing missing/private files.
    for reference in re.findall(r'''<img\b[^>]*\bsrc=["']([^"']+)["']''', body, re.I):
        if not reference.startswith(('media/wooden-zen/', 'https://', 'http://', 'data:image/')):
            raise SyncError('Use an imported image or a public image URL: ' + reference)
    payload = ('---\n' + yaml.safe_dump(data, allow_unicode=True, sort_keys=False) + '---\n' + body.rstrip() + '\n').encode()
    media_versions = '\n'.join(path + ':' + assets[path]['sha256'] for path in sorted(set(references))).encode()
    marker = '<!-- wooden-zen-revision: ' + digest(payload + b'\0' + media_versions) + ' -->'
    return payload + b'\n' + marker.encode() + b'\n', marker


def git(repo, *args):
    result = subprocess.run(['git', *args], cwd=repo, capture_output=True, timeout=120,
                            env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    if result.returncode:
        raise SyncError(result.stderr.decode(errors='replace').strip() or 'Git could not complete ' + args[0])
    return result.stdout


def normalize_origin(value):
    return value.rstrip('/').removesuffix('.git')


def repository_ready(repo, state, fetch=True):
    if git(repo, 'branch', '--show-current').strip() != b'main':
        raise SyncError('The blog must remain on main for automatic syncing.')
    for flags in ([], ['--push']):
        urls = git(repo, 'remote', 'get-url', *flags, '--all', 'origin').decode().splitlines()
        if [normalize_origin(value) for value in urls] != [normalize_origin(state['origin'])]:
            raise SyncError('The Git origin differs from the configured blog repository.')
    for marker in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-apply', 'rebase-merge'):
        location = Path(git(repo, 'rev-parse', '--git-path', marker).decode().strip())
        if (location if location.is_absolute() else repo / location).exists():
            raise SyncError('Finish the existing Git operation before automatic syncing resumes.')
    if git(repo, 'diff', '--name-only', '--diff-filter=U').strip():
        raise SyncError('Resolve existing Git conflicts before automatic syncing resumes.')
    if fetch:
        git(repo, 'fetch', '--quiet', 'origin', 'main:refs/remotes/origin/main')
    head = git(repo, 'rev-parse', 'HEAD').decode().strip()
    remote = git(repo, 'rev-parse', 'origin/main').decode().strip()
    pending = state.get('pending') or {}
    if head != remote:
        if pending.get('revision') != head:
            raise SyncError('Other local commits or remote changes need reconciliation; nothing was merged or pushed.')
        git(repo, 'merge-base', '--is-ancestor', remote, head)
        paths = set(git(repo, 'diff', '--name-only', remote, head).decode().splitlines())
        if paths - set(pending['outputs']):
            raise SyncError('Unrelated outgoing changes were preserved without pushing.')
    return head, remote


def tracked_hash(repo, revision, name):
    if not git(repo, 'ls-tree', revision, '--', name):
        return None
    return digest(git(repo, 'show', revision + ':' + name))


def source_stat(path):
    stat = path.stat()
    return [stat.st_mtime_ns, stat.st_size]


def initialize_state(repo=ROOT, source_dir=SOURCE, state_file=STATE, manifest=None,
                     confirmed_revision=None, origin=ORIGIN, site=SITE):
    if state_file.exists():
        raise SyncError('Automatic-sync state already exists; it was preserved.')
    manifest = manifest or json.loads((source_dir / 'manifest.json').read_text())
    state = {'version': 1, 'enabled': True, 'repo': str(repo.resolve()), 'source_dir': str(source_dir.resolve()),
             'origin': origin, 'site': site, 'confirmed_revision': confirmed_revision,
             'posts': {}, 'assets': asset_catalog(manifest), 'observations': {}, 'pending': None}
    head, remote = repository_ready(repo, state, fetch=False)
    if not confirmed_revision or head != confirmed_revision or remote != head:
        raise SyncError('Initialize only after the exact initial revision is pushed and confirmed live.')
    for path, asset in state['assets'].items():
        source_path = safe_path(source_dir, path)
        if digest(source_path.read_bytes()) != asset['sha256']:
            raise SyncError('A source image changed before initialization: ' + path)
        public_path = safe_path(repo, asset['public_path'])
        if digest(public_path.read_bytes()) != asset['sha256']:
            raise SyncError('A published image differs from its source: ' + path)
        asset['stat'] = source_stat(source_path)
    for post in manifest['posts']:
        slug = post['slug']
        if not SLUG.fullmatch(slug) or slug in state['posts']:
            raise SyncError('Invalid or duplicate imported post identity.')
        source_path = safe_path(source_dir, post['markdown_file'])
        raw = source_path.read_bytes()
        public, marker = public_copy(raw, post, state['assets'])
        if marker is None:
            raise SyncError('Set the approved source draft flag to false before initializing automatic syncing.')
        name = slug + '.md'
        if safe_path(repo, name).read_bytes() != public:
            raise SyncError('The published file differs from the approved source: ' + name)
        state['posts'][slug] = {key: post[key] for key in ('slug', 'date', 'original_published_at', 'publication_slug')}
        source_header = yaml.safe_load(raw.decode('utf-8-sig')[4:].split('\n---\n', 1)[0])
        empty_title, empty_body = original_empty_flags(post)
        state['posts'][slug].update({'source_file': post['markdown_file'], 'public_path': name,
                                   'source_hash': digest(raw), 'public_hash': digest(public), 'marker': marker,
                                   'source_id': source_header.get('source_id'),
                                   'allow_empty_title': empty_title, 'allow_empty_body': empty_body})
    paths = [post['public_path'] for post in state['posts'].values()] + [asset['public_path'] for asset in state['assets'].values()]
    if git(repo, 'diff', 'HEAD', '--name-only', '--', *paths).strip():
        raise SyncError('Managed files have uncommitted changes; initial state was not created.')
    for name in paths:
        if not git(repo, 'ls-files', '--error-unmatch', '--', name).strip():
            raise SyncError('A managed file is not tracked: ' + name)
    write_state(state_file, state)
    return state


def stable_changes(state, source_dir, now):
    ready_posts, ready_assets = {}, {}
    readings = {}
    state['deferred_assets'] = []
    observations = state.setdefault('observations', {})
    for slug, post in state['posts'].items():
        path = safe_path(source_dir, post['source_file'])
        raw = path.read_bytes()
        current = digest(raw)
        readings[slug] = (raw, current)
        key = 'post:' + slug
        if current == post['source_hash']:
            observations.pop(key, None)
            continue
        previous = observations.get(key)
        if previous and previous['hash'] == current and now - previous['since'] >= 2:
            ready_posts[slug] = current
        else:
            observations[key] = {'hash': current, 'since': now}
    for relative, asset in state['assets'].items():
        path = safe_path(source_dir, relative)
        current_stat = source_stat(path)
        if current_stat == asset.get('stat'):
            continue
        current = digest(path.read_bytes())
        key = 'asset:' + relative
        if current == asset['sha256']:
            asset['stat'] = current_stat
            observations.pop(key, None)
            continue
        previous = observations.get(key)
        if previous and previous['hash'] == current and now - previous['since'] >= 2:
            ready_assets[relative] = {'sha256': current, 'stat': current_stat}
        else:
            observations[key] = {'hash': current, 'since': now}
    for relative in list(ready_assets):
        owners = []
        for slug, (raw, current) in readings.items():
            text = raw.decode('utf-8-sig')
            if '../' + relative not in text:
                continue
            header = text[4:].split('\n---\n', 1)[0] if text.startswith('---\n') else ''
            data = yaml.safe_load(header) or {}
            public = isinstance(data, dict) and data.get('draft') is False
            stable = current == state['posts'][slug]['source_hash'] or slug in ready_posts
            owners.append((public, stable))
        if not any(public for public, _stable in owners) or not all(stable for _public, stable in owners):
            ready_assets.pop(relative)
            state['deferred_assets'].append(relative)
    return ready_posts, ready_assets


def prepare_pending(repo, source_dir, state_file, state, posts, assets):
    updated_assets = {path: dict(asset) for path, asset in state['assets'].items()}
    for path, change in assets.items():
        updated_assets[path].update(change)
    # Image saves also change their posts' revision markers, so live verification covers the new image bytes.
    if assets:
        for slug, post in state['posts'].items():
            raw = safe_path(source_dir, post['source_file']).read_bytes()
            if any('../' + path in raw.decode('utf-8-sig') for path in assets):
                posts[slug] = digest(raw)
    outputs, public_posts = {}, {}
    stage = state_file.parent / '.sync-pending' / uuid.uuid4().hex
    for slug, source_hash in posts.items():
        post = state['posts'][slug]
        raw = safe_path(source_dir, post['source_file']).read_bytes()
        if digest(raw) != source_hash:
            raise SyncError('A post changed during its save; the next check will retry.')
        payload, marker = public_copy(raw, post, updated_assets)
        outputs[post['public_path']] = payload
        public_posts[slug] = {'source_hash': source_hash, 'public_hash': digest(payload), 'marker': marker}
    for relative, change in assets.items():
        payload = safe_path(source_dir, relative).read_bytes()
        if digest(payload) != change['sha256']:
            raise SyncError('An image changed during its save; the next check will retry.')
        outputs[state['assets'][relative]['public_path']] = payload
    for name, payload in outputs.items():
        atomic(safe_path(stage, name), payload)
    state['pending'] = {'phase': 'prepared', 'stage': str(stage), 'outputs': {name: digest(data) for name, data in outputs.items()},
                        'posts': public_posts, 'assets': assets, 'revision': None}
    write_state(state_file, state)


def current_index_hash(repo, name):
    result = git(repo, 'ls-files', '--stage', '--', name)
    return digest(git(repo, 'show', ':' + name)) if result else None


def publish_pending(repo, state_file, state):
    pending = state['pending']
    head, remote = repository_ready(repo, state)
    if pending['phase'] == 'prepared':
        baselines = {post['public_path']: post['public_hash'] for post in state['posts'].values()}
        baselines.update({asset['public_path']: asset['sha256'] for asset in state['assets'].values()})
        for name, expected in pending['outputs'].items():
            allowed = {baselines[name], expected}
            target = safe_path(repo, name)
            hashes = (digest(target.read_bytes()) if target.exists() else None,
                      current_index_hash(repo, name), tracked_hash(repo, 'HEAD', name), tracked_hash(repo, 'origin/main', name))
            if any(value not in allowed for value in hashes):
                raise SyncError('The publication copy was edited separately; preserved: ' + name)
            payload = safe_path(Path(pending['stage']), name).read_bytes()
            if digest(payload) != expected:
                raise SyncError('A pending publication snapshot changed; no files were published.')
        for name, expected in pending['outputs'].items():
            target = safe_path(repo, name)
            if not target.exists() or digest(target.read_bytes()) != expected:
                atomic(target, safe_path(Path(pending['stage']), name).read_bytes())
        paths = sorted(pending['outputs'])
        if git(repo, 'diff', 'HEAD', '--name-only', '--', *paths).strip():
            git(repo, 'add', '--', *paths)
            git(repo, 'commit', '--only', '-m', 'Update saved Wooden Zen posts', '--', *paths)
        pending['revision'] = git(repo, 'rev-parse', 'HEAD').decode().strip()
        pending['phase'] = 'committed'
        write_state(state_file, state)
    revision = pending['revision']
    if git(repo, 'rev-parse', 'HEAD').decode().strip() != revision:
        raise SyncError('The local branch changed during publishing; pending files were preserved.')
    for name, expected in pending['outputs'].items():
        if tracked_hash(repo, revision, name) != expected:
            raise SyncError('A committed publication differs from its saved snapshot: ' + name)
    git(repo, 'push', 'origin', revision + ':refs/heads/main')
    pending['phase'] = 'pushed'
    write_state(state_file, state)


def live_revision(url, marker):
    request = urllib.request.Request(url + '?wooden-zen-check=' + str(time.time_ns()),
                                     headers={'Cache-Control': 'no-cache', 'User-Agent': 'WoodenZenSync/1.0'})
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            return marker is not None and marker.encode() in response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return marker is None
        raise


def check_pending_live(state_file, state, verify=live_revision):
    pending = state['pending']
    for slug, update in pending['posts'].items():
        url = state['site'].rstrip('/') + '/' + urllib.parse.quote(state['posts'][slug]['publication_slug']) + '/'
        if not verify(url, update['marker']):
            return False
    accept_pushed_baseline(state, pending)
    for slug in pending['posts']:
        state['observations'].pop('post:' + slug, None)
    for path in pending['assets']:
        state['observations'].pop('asset:' + path, None)
    state['confirmed_revision'] = pending['revision']
    state['pending'] = None
    write_state(state_file, state)
    discard_snapshot(state_file, pending)
    return True


def accept_pushed_baseline(state, pending):
    """Track what GitHub has accepted separately from confirmed live deployment."""
    for slug, update in pending['posts'].items():
        state['posts'][slug].update(update)
    for path, update in pending['assets'].items():
        state['assets'][path].update(update)


def discard_snapshot(state_file, pending):
    stage = Path(pending['stage'])
    if stage.parent == state_file.parent / '.sync-pending' and re.fullmatch(r'[0-9a-f]{32}', stage.name):
        shutil.rmtree(stage)


def sync_once(repo=ROOT, source_dir=SOURCE, state_file=STATE, shared_lock=SHARED_LOCK,
              clock=time.time, verify=live_revision):
    state_file.parent.mkdir(parents=True, exist_ok=True)
    shared_lock.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        for location in (state_file.with_suffix('.lock'), shared_lock):
            handle = stack.enter_context(location.open('a'))
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 'Waiting for another blog publisher to finish.'
        if not state_file.exists():
            raise SyncError('Automatic syncing is not initialized; the initial publication must be confirmed first.')
        state = json.loads(state_file.read_text())
        if not state.get('enabled') or state.get('repo') != str(repo.resolve()) or state.get('source_dir') != str(source_dir.resolve()):
            raise SyncError('Automatic-sync configuration is disabled or differs from these folders.')
        if state.get('pending') and state['pending']['phase'] == 'pushed':
            if check_pending_live(state_file, state, verify):
                return 'Confirmed live. Saved edits are published.'
            previous = state['pending']
            accept_pushed_baseline(state, previous)
            posts, assets = stable_changes(state, source_dir, clock())
            write_state(state_file, state)
            if not posts and not assets:
                return 'Pushed; live update not yet confirmed. Waiting for Netlify.'
            prepare_pending(repo, source_dir, state_file, state, posts, assets)
            # A corrected save may supersede a failed deployment. Verify all unconfirmed pages in the new build.
            state['pending']['posts'] = {**previous['posts'], **state['pending']['posts']}
            state['pending']['assets'] = {**previous['assets'], **state['pending']['assets']}
            write_state(state_file, state)
            discard_snapshot(state_file, previous)
        if not state.get('pending'):
            posts, assets = stable_changes(state, source_dir, clock())
            write_state(state_file, state)
            if not posts and not assets:
                if state.get('deferred_assets'):
                    return 'Saved locally. Images in drafts or unfinished saves stay unpublished.'
                return 'Waiting for a save to finish.' if state['observations'] else 'Up to date. Confirmed live.'
            prepare_pending(repo, source_dir, state_file, state, posts, assets)
        if state['pending']['phase'] != 'pushed':
            publish_pending(repo, state_file, state)
        if check_pending_live(state_file, state, verify):
            return 'Confirmed live. Saved edits are published.'
        return 'Pushed; live update not yet confirmed. Waiting for Netlify.'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true')
    parser.add_argument('--initialize', action='store_true')
    parser.add_argument('--confirmed-revision')
    parser.add_argument('--repo', type=Path, default=ROOT)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--state', type=Path, default=STATE)
    parser.add_argument('--lock', type=Path, default=SHARED_LOCK)
    args = parser.parse_args()
    if args.once == args.initialize:
        parser.error('Choose --once or --initialize.')
    status_file = args.state.with_name('sync-status.txt')
    try:
        if args.initialize:
            initialize_state(args.repo, args.source, args.state, confirmed_revision=args.confirmed_revision)
            message = 'Automatic syncing initialized after confirmed initial publication.'
        else:
            message = sync_once(args.repo, args.source, args.state, args.lock)
        atomic(status_file, (message + '\n').encode())
        print(message)
    except (OSError, ValueError, subprocess.SubprocessError, yaml.YAMLError) as error:
        message = 'Saved locally; automatic publication is waiting: ' + str(error)
        atomic(status_file, (message + '\n').encode())
        print(message, file=__import__('sys').stderr)
        raise SystemExit(1)


if __name__ == '__main__':
    main()
