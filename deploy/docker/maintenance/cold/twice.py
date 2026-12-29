"""One record, kept twice in one folder: written one after the other, each whole and synced, never both at once. For the few files whose loss would be taken for a good answer: that nobody was ever seen, that there was no recovery.
A copy that is there and cannot be read is never the same as one that is not there."""
from pathlib import Path
import time

from leftover import aside, there
from metadata_retirement import read, save
from owner_wire import Refused, decode


def copies(root, names, fits, read=lambda path: decode(read(path))):
    """-> {name: what it says, None if it is not there, False if it is there and says nothing that fits}."""
    out = {}
    for name in names:
        for left in (2, 1, 0):  # one read that failed says nothing about the copy: it is read again for a moment
            try:
                v = read(Path(root) / name) if there(Path(root) / name) else None
                out[name] = v if v is None or fits(v) else False
            except (Refused, ValueError):
                out[name] = False
            except OSError:
                out[name] = False
                if left:
                    time.sleep(.2)
                    continue
            break
    return out


def good(have):
    return [v for v in have.values() if v is not None and v is not False]


def unknown(have):
    """Something was written here, and none of it can be read."""
    return not good(have) and False in have.values()


def write(root, have, new, bad_too=True):
    """A good copy first; a bad one is put aside and written anew only if the caller says that it may be. Cut off anywhere, the other copy says what it said."""
    for name in sorted(have, key=lambda n: have[n] is False):
        if have[name] == new or have[name] is False and not bad_too:
            continue
        if have[name] is False:
            aside(Path(root) / name, Path(root))
        save(Path(root) / name, new)
