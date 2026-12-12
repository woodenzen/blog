#!/usr/bin/python3
"""Publish the reviewed Wooden Zen archive, then enable its scoped save-to-live service."""
import argparse
import concurrent.futures
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

sys.dont_write_bytecode = True
import wooden_zen_sync as sync

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / '.app/imports/wooden-zen/full-2026-12-11'
LOCAL = ROOT / '.app/imports/wooden-zen'
PLAN = LOCAL / 'publication-plan.json'
SITE = 'https://notes.willsimpson.org'
CODE = [
    '.app/.gitignore', '.app/.eleventyignore', 'feed.njk',
    '.app/lib/shared/post-order.js', '.app/lib/modules/sidebar/sidebar-sections.collection.js',
    '.app/lib/modules/rss/index.js', '.app/lib/modules/assets/parser.js',
    '.app/scripts/wooden_zen_sync.py', '.app/scripts/wooden_zen_publish.py',
    '.app/scripts/test_wooden_zen_sync.py', '.app/scripts/test_wooden_zen_order.mjs',
    '.app/scripts/test_wooden_zen_assets.mjs', '.app/scripts/WOODEN_ZEN_EDITING.md',
]


def run(args, cwd=ROOT, timeout=600):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                            env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'PYTHONDONTWRITEBYTECODE': '1'})
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or 'Command failed: ' + args[0])
    return result.stdout


def git(*args):
    return run(['git', *args]).strip()


def save_plan(plan):
    sync.atomic(PLAN, (json.dumps(plan, ensure_ascii=False, indent=2) + '\n').encode())


def source_public(raw):
    header, body = raw.decode('utf-8-sig').split('\n---\n', 1)
    lines = re.findall(r'^draft:[^\n]*', header, re.M)
    if len(lines) != 1 or not re.fullmatch(r'draft:[ \t]*(true|false)[ \t]*', lines[0]):
        raise RuntimeError('Keep one explicit source draft flag.')
    header = re.sub(r'^draft:[ \t]*true[ \t]*$', 'draft: false', header, flags=re.M)
    return (header + '\n---\n' + body).encode()


def owned_write(path, content, previous=None):
    if path.exists():
        current = path.read_bytes()
        if current == content:
            return
        if previous is None or sync.digest(current) != previous:
            raise RuntimeError('An independently edited file was preserved: ' + str(path))
        backup = LOCAL / 'publication-backups' / (sync.digest(current) + '-' + path.name)
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            with backup.open('xb') as handle:
                handle.write(current)
        if path.read_bytes() != current:
            raise RuntimeError('Concurrent save detected; retry publication.')
        sync.atomic(path, content)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as handle:
            handle.write(content)


def prepare():
    if git('branch', '--show-current') != 'main':
        raise RuntimeError('The blog must be on main; no branches were changed.')
    old = json.loads(PLAN.read_text()) if PLAN.exists() else {}
    manifest = json.loads((SOURCE / 'manifest.json').read_text())
    if len(manifest['posts']) != 564:
        raise RuntimeError('The reviewed collection must contain exactly 564 posts.')
    assets = sync.asset_catalog(manifest)
    plan = {'status': 'preparing', 'base_head': git('rev-parse', 'HEAD'), 'source_hashes': {},
            'outputs': {}, 'posts': [], 'revision': old.get('revision'), 'build_root': None}
    for post in manifest['posts']:
        path = SOURCE / post['markdown_file']
        raw = path.read_bytes()
        ready = source_public(raw)
        owned_write(path, ready, sync.digest(raw))
        public, marker = sync.public_copy(ready, post, assets)
        name = post['slug'] + '.md'
        owned_write(ROOT / name, public, old.get('outputs', {}).get(name))
        plan['source_hashes'][post['markdown_file']] = sync.digest(ready)
        plan['outputs'][name] = sync.digest(public)
        plan['posts'].append({'slug': post['slug'], 'url': SITE + '/n/' + post['publication_slug'] + '/', 'marker': marker})
    for relative, asset in assets.items():
        raw = (SOURCE / relative).read_bytes()
        if sync.digest(raw) != asset['sha256']:
            raise RuntimeError('A reviewed image changed: ' + relative)
        owned_write(ROOT / asset['public_path'], raw, old.get('outputs', {}).get(asset['public_path']))
        plan['outputs'][asset['public_path']] = asset['sha256']
    for name in CODE:
        plan['outputs'][name] = sync.digest((ROOT / name).read_bytes())
    plan['status'] = 'saved-locally'
    save_plan(plan)
    print('SAVED LOCALLY — 564 public copies and ' + str(len(assets)) + ' images prepared from the saved authoring files.', flush=True)
    return plan


def check_snapshots(plan):
    for name, expected in plan['source_hashes'].items():
        if sync.digest((SOURCE / name).read_bytes()) != expected:
            raise RuntimeError('An authoring post changed during validation; preserved: ' + name)
    for name, expected in plan['outputs'].items():
        if sync.digest((ROOT / name).read_bytes()) != expected:
            raise RuntimeError('A publication file changed during validation; preserved: ' + name)


def build(plan):
    check_snapshots(plan)
    directory = Path(tempfile.mkdtemp(prefix='wooden-zen-publication-'))
    archive = directory / 'head.tar'
    run(['git', 'archive', '--format=tar', '--output=' + str(archive), plan['base_head']])
    with tarfile.open(archive) as handle:
        handle.extractall(directory)
    archive.unlink()
    for name in plan['outputs']:
        destination = directory / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, destination)
    (directory / '.app/node_modules').symlink_to(ROOT / '.app/node_modules', target_is_directory=True)
    print('Building the exact publication snapshot; unrelated local edits stay out.', flush=True)
    output = run(['npm', '--prefix', '.app', 'run', 'build'], cwd=directory)
    (LOCAL / 'publication-build.log').write_text(output)
    for post in plan['posts']:
        slug = post['url'].split('/n/', 1)[1].strip('/')
        rendered = directory / '.app/dist/n' / slug / 'index.html'
        if not rendered.exists() or post['marker'] not in rendered.read_text():
            raise RuntimeError('The build did not preserve an imported revision: ' + slug)
    plan['build_root'] = str(directory)
    plan['status'] = 'validated-locally'
    check_snapshots(plan)
    save_plan(plan)
    print('VALIDATED LOCALLY — all 564 publication markers rendered. Build: ' + str(directory), flush=True)


def remote_ready(plan):
    if sync.normalize_origin(git('remote', 'get-url', 'origin')) != sync.ORIGIN:
        raise RuntimeError('Unexpected Git origin; nothing was pushed.')
    if sync.normalize_origin(git('remote', 'get-url', '--push', 'origin')) != sync.ORIGIN:
        raise RuntimeError('Unexpected Git push origin; nothing was pushed.')
    if git('branch', '--show-current') != 'main':
        raise RuntimeError('The publication branch changed; preserved.')
    for marker in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply'):
        path = Path(git('rev-parse', '--git-path', marker))
        if (path if path.is_absolute() else ROOT / path).exists():
            raise RuntimeError('An unfinished Git operation was preserved: ' + marker)
    run(['git', 'fetch', '--quiet', 'origin', 'main:refs/remotes/origin/main'])
    head, remote = git('rev-parse', 'HEAD'), git('rev-parse', 'origin/main')
    if head != remote and head != plan.get('revision'):
        raise RuntimeError('Local and GitHub history need reconciliation; no merge or overwrite was performed.')
    if head != plan['base_head'] and head != plan.get('revision'):
        raise RuntimeError('The branch changed after validation; prepare and validate the current saved version again.')


def publish(plan):
    if plan.get('status') not in {'validated-locally', 'pushed-live-unconfirmed', 'confirmed-live'}:
        raise RuntimeError('Validate the exact saved publication snapshot before pushing.')
    check_snapshots(plan)
    remote_ready(plan)
    if not plan.get('revision'):
        pathspec = LOCAL / 'publication-paths.bin'
        pathspec.write_bytes(b''.join(name.encode() + b'\0' for name in sorted(plan['outputs'])))
        run(['git', 'add', '--pathspec-from-file=' + str(pathspec), '--pathspec-file-nul'])
        check_snapshots(plan)
        run(['git', 'commit', '--only', '--pathspec-from-file=' + str(pathspec), '--pathspec-file-nul',
             '-m', 'Publish Wooden Zen archive and enable save-to-live syncing'], timeout=1200)
        plan['revision'] = git('rev-parse', 'HEAD')
        save_plan(plan)
    # Verify the complete commit content by a batch cat-file request rather than hundreds of Git subprocesses.
    requests = ''.join(plan['revision'] + ':' + name + '\n' for name in sorted(plan['outputs']))
    request_file = LOCAL / 'committed-object-requests.txt'
    request_file.write_text(requests)
    with request_file.open('rb') as incoming:
        process = subprocess.Popen(['git', 'cat-file', '--batch'], cwd=ROOT, stdin=incoming, stdout=subprocess.PIPE)
        for name in sorted(plan['outputs']):
            header = process.stdout.readline().split()
            if len(header) != 3 or header[1] != b'blob':
                raise RuntimeError('A committed publication file is missing: ' + name)
            remaining = int(header[2])
            digest = hashlib.sha256()
            while remaining:
                chunk = process.stdout.read(min(remaining, 1_048_576))
                if not chunk:
                    raise RuntimeError('A committed file was truncated: ' + name)
                digest.update(chunk)
                remaining -= len(chunk)
            if process.stdout.read(1) != b'\n' or digest.hexdigest() != plan['outputs'][name]:
                raise RuntimeError('The committed content differs from the validated snapshot: ' + name)
        if process.wait(timeout=120):
            raise RuntimeError('Git could not verify the complete publication commit.')
    changed = set(git('diff-tree', '--no-commit-id', '--name-only', '-r', plan['revision']).splitlines())
    if changed - set(plan['outputs']):
        raise RuntimeError('Unrelated changes entered the publication commit; nothing was pushed.')
    print('Pushing the single reviewed archive commit to GitHub…', flush=True)
    run(['git', 'push', 'origin', plan['revision'] + ':refs/heads/main'], timeout=1800)
    plan['status'] = 'pushed-live-unconfirmed'
    save_plan(plan)
    print('PUSHED / LIVE UNCONFIRMED — waiting for Netlify.', flush=True)


def verify(plan):
    if not plan.get('revision'):
        raise RuntimeError('The archive has not been pushed.')
    first = plan['posts'][0]
    deadline = time.monotonic() + 900
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        try:
            if sync.live_revision(first['url'], first['marker']):
                break
        except (OSError, TimeoutError):
            pass
        if attempt == 1 or attempt % 5 == 0:
            print('Waiting for Netlify to serve the exact imported revision…', flush=True)
        time.sleep(6)
    else:
        raise RuntimeError('Pushed, but Netlify has not yet served the expected archive revision.')
    def check(post):
        for attempt in range(3):
            try:
                if sync.live_revision(post['url'], post['marker']):
                    return None
            except (OSError, TimeoutError):
                pass
            time.sleep(1)
        return post['url']
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(check, post) for post in plan['posts']]
        for count, future in enumerate(concurrent.futures.as_completed(futures), 1):
            failure = future.result()
            if failure: failures.append(failure)
            if count % 100 == 0 or count == len(plan['posts']):
                print('Verified live pages: ' + str(count) + '/' + str(len(plan['posts'])), flush=True)
    if failures:
        plan['unconfirmed_urls'] = failures
        save_plan(plan)
        raise RuntimeError('Some live pages are still unconfirmed; saved details remain in publication-plan.json.')
    plan.pop('unconfirmed_urls', None)
    plan['status'] = 'confirmed-live'
    save_plan(plan)
    print('CONFIRMED LIVE — all 564 post revisions verified on ' + SITE, flush=True)


def install_sync(plan):
    if plan.get('status') != 'confirmed-live':
        raise RuntimeError('Enable automatic syncing only after the initial archive is confirmed live.')
    if not sync.STATE.exists():
        sync.initialize_state(repo=ROOT, source_dir=SOURCE, state_file=sync.STATE,
                              confirmed_revision=plan['revision'])
    label = 'org.willsimpson.wooden-zen-sync'
    path = Path.home() / 'Library/LaunchAgents' / (label + '.plist')
    arguments = ['/usr/bin/python3', str(ROOT / '.app/scripts/wooden_zen_sync.py'), '--once']
    data = {'Label': label, 'ProgramArguments': arguments, 'WorkingDirectory': str(ROOT),
            'StartInterval': 10, 'RunAtLoad': True, 'ProcessType': 'Background', 'Nice': 10,
            'LowPriorityIO': True, 'StandardOutPath': str(LOCAL / 'sync-service.log'),
            'StandardErrorPath': str(LOCAL / 'sync-service.log'),
            'EnvironmentVariables': {'PATH': '/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin',
                                     'PYTHONDONTWRITEBYTECODE': '1'}}
    if path.exists() and plistlib.loads(path.read_bytes()).get('ProgramArguments') != arguments:
        raise RuntimeError('An independently configured sync service was preserved: ' + str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    sync.atomic(path, plistlib.dumps(data))
    target = 'gui/' + str(os.getuid())
    loaded = subprocess.run(['launchctl', 'print', target + '/' + label], capture_output=True)
    if loaded.returncode:
        run(['launchctl', 'bootstrap', target, str(path)])
    run(['launchctl', 'print', target + '/' + label])
    plan['automatic_sync'] = {'installed': True, 'label': label, 'interval_seconds': 10,
                              'source': str(SOURCE / 'posts'), 'status': str(LOCAL / 'sync-status.txt')}
    save_plan(plan)
    print('AUTOMATIC SYNC ENABLED — save an authoring post; background checks run every 10 seconds.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--build', action='store_true')
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--install-sync', action='store_true')
    args = parser.parse_args()
    LOCAL.mkdir(parents=True, exist_ok=True)
    if args.prepare:
        plan = prepare()
    else:
        plan = json.loads(PLAN.read_text())
    if args.build: build(plan)
    if args.publish or args.verify or args.install_sync:
        sync.SHARED_LOCK.parent.mkdir(parents=True, exist_ok=True)
        with sync.SHARED_LOCK.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.publish: publish(plan)
            if args.verify: verify(plan)
            if args.install_sync: install_sync(plan)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('STOPPED SAFELY — ' + str(error), file=sys.stderr, flush=True)
        sys.exit(1)
