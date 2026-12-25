"""One store as one file of fixed form (N24): the same files always give the same bytes.

Plain ustar, so that it can be opened by hand in an emergency. First index.json, then every file under store/, in byte order, every other
header field fixed. Opening trusts nothing in it: headers, names, sizes and hashes are checked, and what was read must give the same bytes again.
"""
import hashlib
import json
import os
from pathlib import Path

from b2_adapter import ARCHIVE as NAME, Refused, files_shape
from capacity_policy import SOURCE_FILES, archive_bytes, member as limits

FORM = 'store-archive-v1'
BLOCK = 512
INDEX, PREFIX = 'index.json', 'store/'
END = bytes(2 * BLOCK)


def header(name, size):
    head = bytearray(BLOCK)
    for at, field in ((0, name.encode('ascii')), (100, b'0000600\0'), (108, b'0000000\0'), (116, b'0000000\0'), (124, b'%011o\0' % size), (136, b'%011o\0' % 0),
                      (148, b' ' * 8), (156, b'0'), (257, b'ustar\x0000')):
        head[at:at + len(field)] = field
    head[148:156] = b'%06o\0 ' % sum(head)
    return bytes(head)


def padding(size):
    return bytes(-size % BLOCK)


def index_of(member, files):
    files_shape(files, SOURCE_FILES, limits(member)['source'])
    names = set(files)
    if any(len(PREFIX + name) > 100 for name in names):
        raise Refused('ARCHIVE_NAME')
    if any(str(p) in names for name in names for p in Path(name).parents):
        raise Refused('FILE_DIRECTORY_ALIAS')
    return json.dumps({'schema': FORM, 'member': member, 'files': files}, sort_keys=True, separators=(',', ':')).encode()


def size_of(member, files):
    """The bytes of the archive, known before one of them is written."""
    index = index_of(member, files)
    return sum(BLOCK + n + len(padding(n)) for n in (len(index), *(f['bytes'] for f in files.values()))) + len(END)


def parts(member, files, read):
    """The archive in pieces. ``read(name)`` gives the bytes of one file, in pieces."""
    index = index_of(member, files)
    yield header(INDEX, len(index)) + index + padding(len(index))
    for name in sorted(files, key=str.encode):
        size, seen, digest = files[name]['bytes'], 0, hashlib.sha256()
        yield header(PREFIX + name, size)
        for piece in read(name):
            seen += len(piece)
            if seen > size:
                raise Refused('SOURCE_CHANGED')
            digest.update(piece)
            yield piece
        if seen != size or digest.hexdigest() != files[name]['sha256']:
            raise Refused('SOURCE_CHANGED')
        yield padding(size)
    yield END


def of_folder(source, files):
    def read(name):
        fd = os.open(Path(source) / name, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as f:
            left = files[name]['bytes'] + 1  # one more than there may be: a file that grew is noticed, never followed
            while left and (piece := f.read(min(65536, left))):
                left -= len(piece)
                yield piece
    return read


def entry(member, source, files):
    """What the manifest says of the archive of this folder, without writing it."""
    digest = hashlib.sha256()
    for piece in parts(member, files, of_folder(source, files)):
        digest.update(piece)
    return {NAME: {'bytes': size_of(member, files), 'sha256': digest.hexdigest()}}


def write(member, source, files, path):
    """Writes the archive to a new file, synced; returns its entry for the manifest."""
    digest, size = hashlib.sha256(), 0
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as out:
        for piece in parts(member, files, of_folder(source, files)):
            digest.update(piece)
            size += len(piece)
            out.write(piece)
        out.flush()
        os.fsync(out.fileno())
    if size != size_of(member, files) or size > archive_bytes(member):
        raise Refused('ARCHIVE_BYTES')
    return {NAME: {'bytes': size, 'sha256': digest.hexdigest()}}


def opened(member, raw):
    """(files, contents) of an archive, or Refused. ``contents``: name -> bytes. Writes nothing."""
    if type(raw) is not bytes or not len(END) + 2 * BLOCK <= len(raw) <= archive_bytes(member) or len(raw) % BLOCK:
        raise Refused('ARCHIVE_BYTES')
    at = 0

    def take(name, size):
        nonlocal at
        end = at + BLOCK + size
        if end > len(raw) or raw[at:at + BLOCK] != header(name, size):
            raise Refused('ARCHIVE_FORM')
        body = raw[at + BLOCK:end]
        at = end + len(padding(size))
        return body
    try:
        first = int(raw[124:135], 8)
    except ValueError:
        raise Refused('ARCHIVE_FORM') from None
    encoded = take(INDEX, first)
    try:
        index = json.loads(encoded)
    except (ValueError, RecursionError):
        raise Refused('ARCHIVE_INDEX') from None
    if type(index) is not dict or set(index) != {'schema', 'member', 'files'} or index_of(member, index['files']) != encoded:
        raise Refused('ARCHIVE_INDEX')
    files, contents = index['files'], {}
    for name in sorted(files, key=str.encode):
        contents[name] = take(PREFIX + name, files[name]['bytes'])
    if b''.join(parts(member, files, lambda name: [contents[name]])) != raw:
        raise Refused('ARCHIVE_FORM')
    return files, contents
