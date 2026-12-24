"""Minimal read-only git client over HTTPS (protocol v2).

The updater needs to know (a) which commit last changed the `version` file and
(b) the hash of every file in that commit. GitHub's REST API answers both, but
it only allows 60 unauthenticated requests per hour *per IP address*, so users
behind shared connections get HTTP 403 and updates silently stop working.

The git protocol itself is not subject to that quota. This module speaks just
enough of it to download the commit history and directory listings (trees) of a
branch - without any file contents (`filter blob:none`) - and parse the
returned pack. File contents are fetched separately, one verified file at a
time, from immutable raw URLs.
"""

import hashlib
import zlib

_TYPE_NAMES = {1: b'commit', 2: b'tree', 3: b'blob', 4: b'tag'}


class GitProtocolError(Exception):
    pass


# --------------------------------------------------------------- pkt-lines

def pkt(data):
    return b'%04x' % (len(data) + 4) + data


FLUSH = b'0000'
DELIM = b'0001'


def iter_pkts(buf):
    """Yield (kind, payload): kind is 'data', 'flush' or 'delim'."""
    pos = 0
    while pos < len(buf):
        if pos + 4 > len(buf):
            raise GitProtocolError('Truncated git response.')
        try:
            length = int(buf[pos:pos + 4], 16)
        except ValueError:
            raise GitProtocolError('Malformed git response.')
        if length == 0:
            yield 'flush', b''
            pos += 4
        elif length == 1:
            yield 'delim', b''
            pos += 4
        elif length < 4 or pos + length > len(buf):
            raise GitProtocolError('Malformed git response.')
        else:
            yield 'data', buf[pos + 4:pos + length]
            pos += length


# ------------------------------------------------------------ pack parsing

def _read_varint_header(data, pos):
    byte = data[pos]
    pos += 1
    obj_type = (byte >> 4) & 7
    size = byte & 15
    shift = 4
    while byte & 0x80:
        byte = data[pos]
        pos += 1
        size |= (byte & 0x7f) << shift
        shift += 7
    return obj_type, size, pos


def _inflate(data, pos):
    decompressor = zlib.decompressobj()
    out = decompressor.decompress(memoryview(data)[pos:])
    if not decompressor.eof:
        raise GitProtocolError('Truncated object in pack.')
    consumed = len(data) - pos - len(decompressor.unused_data)
    return out, pos + consumed


def _apply_delta(base, delta):
    pos = 0

    def varint():
        nonlocal pos
        value = shift = 0
        while True:
            byte = delta[pos]
            pos += 1
            value |= (byte & 0x7f) << shift
            shift += 7
            if not byte & 0x80:
                return value

    if varint() != len(base):
        raise GitProtocolError('Corrupt delta in pack.')
    result_size = varint()
    out = bytearray()
    while pos < len(delta):
        op = delta[pos]
        pos += 1
        if op & 0x80:
            offset = size = 0
            for bit in range(4):
                if op & (1 << bit):
                    offset |= delta[pos] << (8 * bit)
                    pos += 1
            for bit in range(3):
                if op & (0x10 << bit):
                    size |= delta[pos] << (8 * bit)
                    pos += 1
            out += base[offset:offset + (size or 0x10000)]
        elif op:
            out += delta[pos:pos + op]
            pos += op
        else:
            raise GitProtocolError('Corrupt delta in pack.')
    if len(out) != result_size:
        raise GitProtocolError('Corrupt delta in pack.')
    return bytes(out)


def parse_pack(data, bases=None, keep=None):
    """Return {sha_hex: (type_name, content)} for every object in a pack.

    `bases` is for thin packs: {blob sha: function returning its content} of
    files the caller already has. Deltas that need something else are left out.
    To save memory, `keep(sha, content)` can store each file elsewhere and
    return a function that reads it back; that function is then its content.
    """
    if data[:4] != b'PACK' or len(data) < 12:
        raise GitProtocolError('Not a git pack.')
    count = int.from_bytes(data[8:12], 'big')
    if hashlib.sha1(data[:-20]).digest() != data[-20:]:
        raise GitProtocolError('Pack checksum mismatch.')
    pos = 12
    by_offset = {}   # offset -> (type_no, content)
    by_sha = {}      # sha -> (type_name, content)
    pending = []     # deltas whose base has not been seen yet

    def register(offset, type_no, content):
        name = _TYPE_NAMES[type_no]
        sha = hashlib.sha1(b'%s %d\0' % (name, len(content)) + content).hexdigest()
        if keep is not None and name == b'blob':
            content = keep(sha, content)
        by_offset[offset] = (type_no, content)
        by_sha[sha] = (type_no, content)

    for _ in range(count):
        start = pos
        obj_type, _size, pos = _read_varint_header(data, pos)
        if obj_type in _TYPE_NAMES:
            content, pos = _inflate(data, pos)
            register(start, obj_type, content)
        elif obj_type == 6:      # OFS_DELTA
            byte = data[pos]
            pos += 1
            offset = byte & 0x7f
            while byte & 0x80:
                byte = data[pos]
                pos += 1
                offset = ((offset + 1) << 7) | (byte & 0x7f)
            delta, pos = _inflate(data, pos)
            pending.append((start, ('ofs', start - offset), delta))
        elif obj_type == 7:      # REF_DELTA
            base_sha = data[pos:pos + 20].hex()
            pos += 20
            delta, pos = _inflate(data, pos)
            pending.append((start, ('ref', base_sha), delta))
        else:
            raise GitProtocolError('Unsupported object type in pack.')

    progress = True
    while pending and progress:
        progress = False
        remaining = []
        for offset, base_ref, delta in pending:
            if base_ref[0] == 'ofs':
                base = by_offset.get(base_ref[1])
            else:
                base = by_sha.get(base_ref[1])
                if base is None and bases and base_ref[1] in bases:
                    base = (3, bases[base_ref[1]])
            if base is None:
                remaining.append((offset, base_ref, delta))
                continue
            content = base[1]() if callable(base[1]) else base[1]
            register(offset, base[0], _apply_delta(content, delta))
            progress = True
        pending = remaining
    if pending and bases is None:
        raise GitProtocolError('Pack has deltas with missing bases.')
    return {sha: (_TYPE_NAMES[t], c) for sha, (t, c) in by_sha.items()}


# ------------------------------------------------------------ object parsing

def parse_commit(content):
    """Return (tree_sha, [parent_shas])."""
    tree = None
    parents = []
    for line in content.split(b'\n'):
        if not line:
            break
        if line.startswith(b'tree '):
            tree = line[5:].decode()
        elif line.startswith(b'parent '):
            parents.append(line[7:].decode())
    if tree is None:
        raise GitProtocolError('Commit without a tree.')
    return tree, parents


def parse_tree(content):
    """Return [(mode, name, sha_hex)]."""
    entries = []
    pos = 0
    while pos < len(content):
        space = content.index(b' ', pos)
        null = content.index(b'\0', space)
        entries.append((
            content[pos:space].decode(),
            content[space + 1:null].decode('utf-8', 'surrogateescape'),
            content[null + 1:null + 21].hex(),
        ))
        pos = null + 21
    return entries


# --------------------------------------------------------------- the client

class GitRemote:
    def __init__(self, session, url, user_agent='LtMAO-updater'):
        self.session = session
        self.url = url.rstrip('/')
        self.user_agent = user_agent

    def _post(self, body):
        response = self.session.post(
            f'{self.url}/git-upload-pack',
            data=body,
            headers={
                'Git-Protocol': 'version=2',
                'Content-Type': 'application/x-git-upload-pack-request',
                'Accept': 'application/x-git-upload-pack-result',
            },
            timeout=(10, 120),
        )
        response.raise_for_status()
        return response.content

    def _request(self, command, args):
        body = (
            pkt(f'command={command}\n'.encode())
            + pkt(f'agent={self.user_agent}\n'.encode())
            + pkt(b'object-format=sha1\n')
            + DELIM
            + b''.join(pkt(a.encode() + b'\n') for a in args)
            + FLUSH
        )
        return self._post(body)

    def ref_sha(self, ref):
        """Return the commit hash a ref (e.g. refs/heads/nxt) points to."""
        data = self._request('ls-refs', [f'ref-prefix {ref}'])
        for kind, payload in iter_pkts(data):
            if kind != 'data':
                continue
            fields = payload.decode().strip().split(' ')
            if len(fields) >= 2 and fields[1] == ref:
                return fields[0]
        raise GitProtocolError(f'Branch not found: {ref}')

    def fetch_history(self, sha, depth):
        """Fetch `depth` commits (and their directory trees, no file data)."""
        return parse_pack(self._fetch_pack([
            'no-progress', 'ofs-delta', 'filter blob:none',
            f'deepen {depth}', f'want {sha}', 'done',
        ]))

    def fetch_update(self, sha, old_shas, bases, keep=None):
        """Fetch what changed up to `sha` from the commits in `old_shas`, as
        differences against the files given in `bases` (see parse_pack)."""
        return parse_pack(self._fetch_pack(
            ['thin-pack', 'no-progress', 'ofs-delta']
            # Only those commits' own files are here, not their history.
            + [f'shallow {old}' for old in old_shas]
            + [f'want {sha}']
            + [f'have {old}' for old in old_shas]
            # The newest commit only, not every version in between.
            + ['deepen 1', 'done']
        ), bases, keep)

    def _fetch_pack(self, args):
        data = self._request('fetch', args)
        pack = bytearray()
        in_pack = False
        for kind, payload in iter_pkts(data):
            if kind != 'data':
                continue
            if not in_pack:
                in_pack = payload.strip() == b'packfile'
                continue
            band, chunk = payload[0], payload[1:]
            if band == 1:
                pack += chunk
            elif band == 3:
                raise GitProtocolError(chunk.decode(errors='replace').strip())
        if not pack:
            raise GitProtocolError('The git server sent no data.')
        return bytes(pack)
