"""The file a full backup is kept in: a compressed tar, encrypted with your backup password.

Layout: MAGIC, the header's length (4 bytes), the header (JSON), then blocks of up to 1 MB, each encrypted and signed with
AES-256-GCM. A block's nonce is its number and whether it is the last, so blocks can't be changed, reordered or cut off unnoticed.
"""
import fcntl
import gzip
import hashlib
import hmac
import io
import json
import os
import secrets
import tarfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"NOOKBACKUP1\n"
BLOCK = 1 << 20
COST = {"n": 1 << 17, "r": 8, "p": 1}


class ArchiveError(Exception):
    pass


class WrongPassword(ArchiveError):
    pass


def derive(password, salt, cost=COST):
    return hashlib.scrypt(password.encode(), salt=salt, dklen=32, maxmem=1 << 30, **cost)


def _sub(key, what):
    return hmac.new(key, what, hashlib.sha256).digest()


def _nonce(number, last):
    return number.to_bytes(11, "big") + bytes([last])


def header(path):
    """(what the header says, its bytes, where the blocks begin)."""
    with open(path, "rb") as f:
        start = f.read(len(MAGIC) + 4)
        size = int.from_bytes(start[len(MAGIC):], "big")
        if not start.startswith(MAGIC) or not 0 < size < 10_000:
            raise ArchiveError("This isn't a Nook backup file.")
        raw = f.read(size)
    try:
        h = json.loads(raw)
        cost = {k: int(h["cost"][k]) for k in ("n", "r", "p")}
        out = {"salt": bytes.fromhex(h["salt"]), "id": bytes.fromhex(h["id"]), "check": bytes.fromhex(h["check"]), "cost": cost}
    except (ValueError, KeyError, TypeError):
        raise ArchiveError("This backup file is damaged.")
    if cost["n"] > 1 << 20 or cost["r"] > 16 or cost["p"] > 4:   # a made-up file must not use up the memory
        raise ArchiveError("This backup file is damaged.")
    return out, start + raw, len(start) + size


def unlock(path, password):
    """The key of this file, from the password."""
    h, _, _ = header(path)
    key = derive(password, h["salt"], h["cost"])
    if not hmac.compare_digest(_sub(key, b"check"), h["check"]):
        raise WrongPassword("That password doesn't open this backup.")
    return key


class _Out(io.RawIOBase):
    def __init__(self, f, key, salt):
        id_ = secrets.token_bytes(32)
        raw = json.dumps({"salt": salt.hex(), "id": id_.hex(), "check": _sub(key, b"check").hex(), "cost": COST}).encode()
        self.head = MAGIC + len(raw).to_bytes(4, "big") + raw
        self.f, self.aes, self.number, self.buf = f, AESGCM(_sub(key, b"file" + id_)), 0, bytearray()
        f.write(self.head)

    def writable(self):
        return True

    def _put(self, block, last):
        self.f.write(self.aes.encrypt(_nonce(self.number, last), bytes(block), self.head))
        self.number += 1

    def write(self, data):
        self.buf += data
        while len(self.buf) > BLOCK:    # one block stays back, as the last one is marked
            self._put(self.buf[:BLOCK], 0)
            del self.buf[:BLOCK]
        return len(data)

    def finish(self):
        self._put(self.buf, 1)


class _In(io.RawIOBase):
    def __init__(self, path, key):
        h, self.head, start = header(path)
        self.f = open(path, "rb", buffering=0)
        try:
            fcntl.fcntl(self.f, fcntl.F_NOCACHE, 1)    # read what is on the disk, not what is still in memory
        except (OSError, AttributeError):
            pass
        self.f.seek(start)
        self.aes, self.number, self.buf, self.done = AESGCM(_sub(key, b"file" + h["id"])), 0, b"", False
        self.next = self._raw()

    def readable(self):
        return True

    def _raw(self):
        out = b""
        while len(out) < BLOCK + 16:
            got = self.f.read(BLOCK + 16 - len(out))
            if not got:
                break
            out += got
        return out

    def readinto(self, into):
        while not self.buf and not self.done:
            block, self.next = self.next, self._raw()
            self.done = not self.next
            try:
                self.buf = self.aes.decrypt(_nonce(self.number, self.done), block, self.head)
            except (InvalidTag, ValueError):
                raise ArchiveError("This backup file is damaged or incomplete.")
            self.number += 1
        n = min(len(into), len(self.buf))
        into[:n], self.buf = self.buf[:n], self.buf[n:]
        return n

    def close(self):
        if not self.closed:
            self.f.close()
        super().close()


class Writer:
    """with Writer(...) as w: w.add(...). The last thing in the archive is a list of every file's checksum."""

    def __init__(self, path, key, salt):
        self.f = open(path, "xb")
        os.chmod(self.f.fileno(), 0o600)
        self.out = _Out(self.f, key, salt)
        self.gz = gzip.GzipFile(fileobj=self.out, mode="wb", compresslevel=5, mtime=0)
        self.tar = tarfile.open(fileobj=self.gz, mode="w|", format=tarfile.PAX_FORMAT)
        self.sums = {}

    def data(self, name, data):
        info = tarfile.TarInfo(name)
        info.size, info.mode = len(data), 0o600
        self.sums[name] = hashlib.sha256(data).hexdigest()
        self.tar.addfile(info, io.BytesIO(data))

    def add(self, path, name):
        """One file, folder (only itself) or link. Files that vanish meanwhile are left out."""
        try:
            info = self.tar.gettarinfo(path, name)
            if info is None:    # a socket
                return
            if info.islnk():    # tarfile's idea of a second name for the same file; keep both as files
                info.type, info.linkname = tarfile.REGTYPE, ""
            if not info.isreg():
                return self.tar.addfile(info)
            with open(path, "rb") as f:
                info.size = os.fstat(f.fileno()).st_size
                src = _Exact(f, info.size)
                self.tar.addfile(info, src)
                self.sums[name] = src.sum.hexdigest()
        except FileNotFoundError:
            pass

    def tree(self, folder, name):
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            at = name + root[len(str(folder)):]
            self.add(root, at)
            for n in sorted(files) + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
                self.add(os.path.join(root, n), f"{at}/{n}")

    def close(self):
        self.data("checksums.json", json.dumps(self.sums).encode())
        self.tar.close()
        self.gz.close()
        self.out.finish()
        self.f.flush()
        try:
            fcntl.fcntl(self.f, fcntl.F_FULLFSYNC)    # really on the drive, in case it is unplugged
        except (OSError, AttributeError):
            os.fsync(self.f.fileno())
        self.f.close()


class _Exact:
    """Exactly this many bytes of a file that may be growing or cut short."""

    def __init__(self, f, size):
        self.f, self.left, self.sum = f, size, hashlib.sha256()

    def read(self, n):
        n = min(n, self.left)
        data = self.f.read(n)
        data += bytes(n - len(data))
        self.left -= n
        self.sum.update(data)
        return data


def _members(path, key):
    source = _In(path, key)
    try:
        with gzip.GzipFile(fileobj=io.BufferedReader(source, BLOCK)) as gz, tarfile.open(fileobj=gz, mode="r|") as tar:
            for m in tar:
                yield tar, m
            while gz.read(BLOCK):    # to the very end, so a cut-off file is noticed
                pass
    except (EOFError, OSError, tarfile.TarError, gzip.BadGzipFile) as e:
        if isinstance(e, OSError) and not isinstance(e, gzip.BadGzipFile) and e.errno:
            raise
        raise ArchiveError("This backup file is damaged or incomplete.")
    finally:
        source.close()


def contents(path, key):
    """What is in it. It comes first, so this is quick for any size."""
    for tar, m in _members(path, key):
        if m.name != "contents.json":
            break
        return json.loads(tar.extractfile(m).read())
    raise ArchiveError("This backup file is damaged.")


def read(path, key, into=None, want=lambda name: True, tick=lambda done: None):
    """Read all of it and compare every checksum. With `into`, also write out the files `want` picks."""
    sums, said = {}, None
    for tar, m in _members(path, key):
        if m.name == "checksums.json":
            said = json.loads(tar.extractfile(m).read())
            continue
        keep = into and want(m.name)
        if keep and not m.isreg():
            tar.extract(m, into, filter="tar")
        if m.isreg():
            src, h, dest = tar.extractfile(m), hashlib.sha256(), None
            if keep:
                safe = tarfile.tar_filter(m, str(into))
                target = os.path.join(into, safe.name)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                dest = open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")
            try:
                while data := src.read(BLOCK):
                    h.update(data)
                    if dest:
                        dest.write(data)
            finally:
                if dest:
                    dest.close()
            if dest:
                os.chmod(target, safe.mode & 0o755 | 0o600)
            sums[m.name] = h.hexdigest()
            tick(m.size)
    if said is None or said != sums:
        raise ArchiveError("This backup file is damaged: some files in it aren't what was saved.")
    return len(sums)
