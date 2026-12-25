"""Keep the CDTB hash tables in step with CommunityDragon's GitHub repository.

One small request tells whether anything changed. Files are compared by git
blob hash, and an update is fetched the way `git pull` would do it: as the
differences from the copies already on disk. Anything that cannot be rebuilt
that way is downloaded whole (GitHub sends it compressed).

The repository stores the largest table as numbered parts (name.0, name.1, ...)
which are joined in order to make the local file.
"""

import hashlib
import os
from types import SimpleNamespace

from . import gitfetch

REPOSITORY = 'https://github.com/CommunityDragon/Data'
RAW_FILES = 'https://raw.githubusercontent.com/CommunityDragon/Data'
BRANCH = 'refs/heads/master'
DIRECTORY = ('hashes', 'lol')
BLOCK = 1024 * 1024
# (connect, read): fail quickly if GitHub is blocked, so the fallback can start.
TIMEOUT = (5, 60)
# An update larger than this is not worth it. It also stops a server that no
# longer knows our old commit from sending the repository's whole history.
MAX_UPDATE_BYTES = 30 * BLOCK


def _copy(source_path, offset, size, *sinks):
    """Feed `size` bytes of a file, from `offset`, to each sink."""
    with open(source_path, 'rb') as source:
        source.seek(offset)
        while size > 0:
            block = source.read(min(size, BLOCK))
            if not block:
                raise RuntimeError(f'Hash table changed while reading: {source_path}')
            for sink in sinks:
                sink(block)
            size -= len(block)


def _blob_sha(path, offset, size):
    """The hash git would give these bytes if they were a file."""
    digest = hashlib.sha1(b'blob %d\0' % size)
    _copy(path, offset, size, digest.update)
    return digest.hexdigest()


def _read(path, offset, size):
    with open(path, 'rb') as source:
        source.seek(offset)
        return source.read(size)


def _wire_counter(response, log):
    """Report the bytes actually received (before decompression)."""
    received = 0

    def count():
        nonlocal received
        total = response.raw.tell()
        log.add(total - received)
        received = total

    return count


class _Session:
    """requests session for gitfetch: shorter connect timeout, and while
    `counting`, a progress count and a size limit on the response."""

    def __init__(self, session, log):
        self.session = session
        self.log = log
        self.counting = False

    def post(self, url, **kwargs):
        kwargs['timeout'] = TIMEOUT
        if not self.counting:
            return self.session.post(url, **kwargs)
        with self.session.post(url, stream=True, **kwargs) as response:
            response.raise_for_status()
            content = bytearray()
            for block in response.iter_content(64 * 1024):
                content += block
                self.log.add(len(block))    # a pack is already compressed
                if len(content) > MAX_UPDATE_BYTES:
                    raise RuntimeError('The update is larger than the files.')
        return SimpleNamespace(content=bytes(content), raise_for_status=lambda: None)


class Snapshot:
    """The newest state of the tables on GitHub, compared with the local ones."""

    def __init__(self, session, tables, log):
        """`tables` maps a filename to (local path, stored record or None).

        A record is what update() returned last time:
        "git:<commit>:<size of part 0>,<size of part 1>,..."
        """
        self.log = log
        # Temp files left behind if LtMAO was closed during an earlier download.
        for directory in {os.path.dirname(path) for path, _ in tables.values()}:
            if os.path.isdir(directory):
                for leftover in os.listdir(directory):
                    if leftover.endswith('.download.tmp'):
                        try:
                            os.remove(os.path.join(directory, leftover))
                        except OSError:
                            pass
        session = _Session(session, log)
        remote = gitfetch.GitRemote(session, REPOSITORY + '.git', 'LtMAO-hashes')
        self.commit = remote.ref_sha(BRANCH)

        self.local = {}      # filename -> [(offset, size)] of the parts on disk
        self.commits = {}    # filename -> commit those parts came from
        self.paths = {}
        for name, (path, record) in tables.items():
            self.paths[name] = path
            sizes = []
            if record and record.startswith('git:'):
                try:
                    _, commit, sizes_text = record.split(':')
                    sizes = [int(size) for size in sizes_text.split(',')]
                    self.commits[name] = commit
                except ValueError:
                    sizes = []
            if not os.path.isfile(path):
                continue
            length = os.path.getsize(path)
            if sum(sizes) != length:
                self.commits.pop(name, None)
                sizes = [length]    # still recognised if it is a whole file
            self.local[name] = [(sum(sizes[:i]), size) for i, size in enumerate(sizes)]

        # Same commit as last time and the files are the expected size: done.
        self.current = {
            name for name in tables
            if self.commits.get(name) == self.commit
        }
        self.parts = {}      # filename -> [(remote filename, blob sha)]
        self.have = {}       # blob sha -> (path, offset, size) on disk
        self.objects = {}    # blob sha -> temp file rebuilt from differences
        self.spilled = []    # those temp files, for close()
        if len(self.current) == len(tables):
            return

        listing = self._listing(remote)
        for name in tables:
            if name in listing:
                self.parts[name] = [(name, listing[name])]
                continue
            parts = []
            while f'{name}.{len(parts)}' in listing:
                part = f'{name}.{len(parts)}'
                parts.append((part, listing[part]))
            self.parts[name] = parts
            if len(parts) > 1 and name not in self.commits and name in self.local:
                self._split_like_remote(session.session, name)

        for name, pieces in self.local.items():
            if name in self.current:
                continue
            for offset, size in pieces:
                sha = _blob_sha(self.paths[name], offset, size)
                self.have[sha] = (self.paths[name], offset, size)

        self._fetch_differences(remote, session)

    def _listing(self, remote):
        """{filename: blob sha} of DIRECTORY at the newest commit."""
        objects = remote.fetch_history(self.commit, 1)
        tree, _ = gitfetch.parse_commit(objects[self.commit][1])
        for wanted in DIRECTORY:
            tree = next(
                sha for _, name, sha in gitfetch.parse_tree(objects[tree][1])
                if name == wanted
            )
        return {name: sha for _, name, sha in gitfetch.parse_tree(objects[tree][1])}

    def _url(self, part):
        return f'{RAW_FILES}/{self.commit}/{"/".join(DIRECTORY)}/{part}'

    def _split_like_remote(self, session, name):
        """There is no record of where the parts of this local file begin (it
        was downloaded by older code, or from the backup server). Ask GitHub
        how long each part is, so that unchanged ones are not fetched again."""
        sizes = []
        try:
            for part, _ in self.parts[name]:
                response = session.head(
                    self._url(part), headers={'Accept-Encoding': 'identity'}, timeout=TIMEOUT
                )
                response.raise_for_status()
                sizes.append(int(response.headers['Content-Length']))
        except Exception:
            return    # the parts are downloaded instead
        if sum(sizes) == os.path.getsize(self.paths[name]):
            self.local[name] = [(sum(sizes[:i]), size) for i, size in enumerate(sizes)]

    def _fetch_differences(self, remote, session):
        old_commits = set()
        for name, parts in self.parts.items():
            if name in self.commits and any(sha not in self.have for _, sha in parts):
                old_commits.add(self.commits[name])
        old_commits.discard(self.commit)
        if not old_commits:
            return
        bases = {
            sha: (lambda where=where: _read(*where))
            for sha, where in self.have.items()
        }
        directory = os.path.dirname(next(iter(self.paths.values())))
        rebuilt = {}

        def keep(sha, content):
            # Rebuilt files go to disk: together they are hundreds of MB.
            temp_file = os.path.join(directory, f'{sha}.download.tmp')
            self.spilled.append(temp_file)
            with open(temp_file, 'wb') as output:
                output.write(content)
            rebuilt[sha] = temp_file
            return lambda: _read(temp_file, 0, os.path.getsize(temp_file))

        self.log.add(0)
        session.counting = True
        try:
            remote.fetch_update(self.commit, sorted(old_commits), bases, keep)
            self.objects = rebuilt
        except Exception:
            pass    # the files are downloaded whole instead
        finally:
            session.counting = False

    def close(self):
        for temp_file in self.spilled:
            try:
                os.remove(temp_file)
            except OSError:
                pass

    def _download(self, session, part, sha, temp_file):
        with session.get(self._url(part), stream=True, timeout=TIMEOUT) as response:
            if response.status_code != 200:
                raise RuntimeError(f'HTTP {response.status_code} for {part}')
            count = _wire_counter(response, self.log)
            self.log.add(0)
            with open(temp_file, 'wb') as output:
                for block in response.iter_content(256 * 1024):
                    output.write(block)
                    count()
        if _blob_sha(temp_file, 0, os.path.getsize(temp_file)) != sha:
            raise RuntimeError(f'Download did not match the repository: {part}')

    def update(self, name, submit, get_session):
        """Bring one table up to date. Returns (changed, record).

        Raises on any problem, leaving the local table as it was.
        """
        path = self.paths[name]
        if name in self.current:
            sizes = ','.join(str(size) for _, size in self.local[name])
            return False, f'git:{self.commit}:{sizes}'
        parts = self.parts[name]
        if not parts:
            raise RuntimeError(f'Not found on GitHub: {name}')

        os.makedirs(os.path.dirname(path), exist_ok=True)
        temp_files = []
        downloads = {}    # blob sha -> (future, temp file)
        try:
            for part, sha in parts:
                if sha in self.have or sha in self.objects or sha in downloads:
                    continue
                temp_file = f'{path}.{len(downloads)}.download.tmp'
                temp_files.append(temp_file)
                downloads[sha] = (submit(
                    lambda part=part, sha=sha, temp_file=temp_file:
                        self._download(get_session(), part, sha, temp_file)
                ), temp_file)
            for future, _ in downloads.values():
                future.result()

            # Unchanged if every part is already on disk, in this order.
            on_disk = self.local.get(name, [])
            unchanged = len(on_disk) == len(parts) and all(
                self.have.get(sha) == (path, offset, size)
                for (_, sha), (offset, size) in zip(parts, on_disk)
            )
            if unchanged:
                sizes = [size for _, size in on_disk]
                changed = False
            else:
                temp_file = path + '.download.tmp'
                temp_files.append(temp_file)
                sizes = []
                with open(temp_file, 'wb') as output:
                    for _, sha in parts:
                        start = output.tell()
                        if sha in self.have:
                            _copy(*self.have[sha], output.write)
                        else:
                            whole = self.objects[sha] if sha in self.objects else downloads[sha][1]
                            _copy(whole, 0, os.path.getsize(whole), output.write)
                        sizes.append(output.tell() - start)
                changed = True
                os.replace(temp_file, path)
            return changed, f'git:{self.commit}:{",".join(str(size) for size in sizes)}'
        finally:
            # Let running downloads finish before deleting what they write.
            for future, _ in downloads.values():
                future.exception()
            for temp_file in temp_files:
                try:
                    os.remove(temp_file)
                except OSError:
                    pass
