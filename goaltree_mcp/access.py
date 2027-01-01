"""Operator-selected project roots and bounded, handle-checked file reads.

Logical artifact/role authorization remains the caller's responsibility.
This is a filesystem guardrail, not a process sandbox or a Git trust model.
"""
import os
import hashlib
import stat
from pathlib import Path


MAX_MANIFEST = 512 * 1024

# Operator-selected resource controls are not authorization boundaries.
# No aggregate scope ceiling unless the project explicitly configures one.
def source_limits(config=None):
    if config is None:
        config = {}
    defaults = dict(max_files=None, max_total_bytes=None, max_file_bytes=256 * 1024)
    if not isinstance(config, dict) or set(config) - defaults.keys():
        raise ValueError('Invalid source_limits configuration')
    for key, value in config.items():
        if type(value) is not int or value <= 0:
            raise ValueError('source_limits.' + key + ' must be a positive integer; omit to unset')
        defaults[key] = value
    return defaults



def checked_root(path, *, allow_filesystem_root=False):
    root = Path(path).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Expected a project directory')
    if root == Path(root.anchor) and allow_filesystem_root is not True:
        raise ValueError('Filesystem-wide project root requires explicit operator override')
    return root


def _identity(info):
    return info.st_dev, info.st_ino


def _has_posix_guards():
    return (os.name == 'posix' and os.open in os.supports_dir_fd
            and hasattr(os, 'O_NOFOLLOW') and hasattr(os, 'O_DIRECTORY'))


def _directory_flags():
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _open_directory(root):
    """Open every component of a canonical directory without following links."""
    fd = os.open(root.anchor, _directory_flags())
    try:
        for part in root.parts[1:]:
            child = os.open(part, _directory_flags(), dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _open_posix(root, identity, parts):
    fd = _open_directory(root)
    try:
        if _identity(os.fstat(fd)) != identity:
            raise ValueError('Project directory identity changed; reopen session')
        for part in parts[:-1]:
            child = os.open(part, _directory_flags(), dir_fd=fd)
            os.close(fd)
            fd = child
        # O_NONBLOCK makes a substituted FIFO refuse promptly after fstat.
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)


def _windows_handle_path(fd):
    """Ask Windows for the opened handle's final DOS path, not the input name."""
    import ctypes
    from ctypes import wintypes
    import msvcrt

    final_name = ctypes.WinDLL('kernel32', use_last_error=True).GetFinalPathNameByHandleW
    final_name.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    final_name.restype = wintypes.DWORD
    handle = msvcrt.get_osfhandle(fd)
    buf = ctypes.create_unicode_buffer(32768)
    size = final_name(handle, buf, len(buf), 0)
    if size == 0 or size >= len(buf):
        raise ValueError('Unable to verify opened Windows file path')
    name = buf.value
    if name.startswith('\\\\?\\UNC\\'):
        name = '\\\\' + name[8:]
    elif name.startswith('\\\\?\\'):
        name = name[4:]
    path = Path(name)
    if not path.is_absolute():
        raise ValueError('Unable to verify opened Windows file path')
    return path


def _open_windows(root, identity, parts):
    target = root.joinpath(*parts)
    if _identity(root.stat()) != identity:
        raise ValueError('Project directory identity changed; reopen session')
    # Reject known symlinks/reparse points before opening. A subsequent
    # concurrent replacement is checked against the opened handle itself.
    for index in range(1, len(parts) + 1):
        path = root.joinpath(*parts[:index])
        info = path.lstat()
        if path.is_symlink() or (getattr(info, 'st_file_attributes', 0)
                                  & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('Unsafe project path')
    fd = os.open(target, os.O_RDONLY | os.O_BINARY)
    try:
        if (_identity(root.stat()) != identity
                or os.path.normcase(str(_windows_handle_path(fd))) != os.path.normcase(str(target))):
            raise ValueError('Opened Windows file is outside the exact project path')
        return fd
    except BaseException:
        os.close(fd)
        raise


def _parts(relative):
    path = Path(relative)
    if (path.anchor or not path.parts or '..' in path.parts
            or any(part.casefold() in ('.git', '.env') for part in path.parts)):
        raise ValueError('File outside project allowlist')
    if os.name == 'nt':
        # Deny Windows alternate streams, device names and name-normalization
        # aliases rather than passing them to the file API.
        if any(Path(part).is_reserved() or ':' in part or part.endswith((' ', '.')) for part in path.parts):
            raise ValueError('Unsafe project path')
    return path.parts


class ProjectFiles:
    """A canonical, identity-bound project directory selected at startup."""

    def __init__(self, root, *, allow_filesystem_root=False):
        self.root = checked_root(root, allow_filesystem_root=allow_filesystem_root)
        self.root_override = allow_filesystem_root is True
        if _has_posix_guards():
            self.backend = 'posix-no-follow'
            fd = _open_directory(self.root)
            try:
                self.identity = _identity(os.fstat(fd))
            finally:
                os.close(fd)
        elif os.name == 'nt':
            self.backend = 'windows-final-handle'
            self.identity = _identity(self.root.stat())
        else:
            raise ValueError('Secure project file access is unavailable on this platform')

    def read(self, relative, max_size=512 * 1024):
        parts = _parts(relative)
        if type(max_size) is not int or max_size < 0:
            raise ValueError('Invalid file read budget')
        try:
            if self.backend == 'posix-no-follow':
                fd = _open_posix(self.root, self.identity, parts)
            elif self.backend == 'windows-final-handle':
                fd = _open_windows(self.root, self.identity, parts)
            else:
                raise ValueError('Secure project file access unavailable')
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError('Expected a regular project file')
                if info.st_size > max_size:
                    raise ValueError('File exceeds read budget')
                data = bytearray()
                while len(data) <= max_size:
                    block = os.read(fd, min(65536, max_size + 1 - len(data)))
                    if not block:
                        break
                    data.extend(block)
                raw = bytes(data)
            finally:
                os.close(fd)
        except OSError:
            raise ValueError('Unsafe or missing project file') from None
        if len(raw) > max_size:
            raise ValueError('File exceeds read budget')
        return raw


    def hash_file(self, relative, expected_size):
        """Stream one operator-selected artifact through the same verified handle."""
        parts = _parts(relative)
        if type(expected_size) is not int or expected_size < 0:
            raise ValueError('Invalid expected artifact size')
        try:
            if self.backend == 'posix-no-follow':
                fd = _open_posix(self.root, self.identity, parts)
            elif self.backend == 'windows-final-handle':
                fd = _open_windows(self.root, self.identity, parts)
            else:
                raise ValueError('Secure project file access unavailable')
            try:
                before = os.fstat(fd)
                if not stat.S_ISREG(before.st_mode) or before.st_size != expected_size:
                    raise ValueError('Artifact is not a regular file of the expected size')
                checksum = hashlib.sha256()
                remaining = expected_size
                while remaining:
                    block = os.read(fd, min(1024 * 1024, remaining))
                    if not block:
                        raise ValueError('Artifact truncated during hashing')
                    checksum.update(block)
                    remaining -= len(block)
                after = os.fstat(fd)
                if (os.read(fd, 1) or _identity(before) != _identity(after)
                        or before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns):
                    raise ValueError('Artifact changed during hashing')
                return checksum.hexdigest()
            finally:
                os.close(fd)
        except OSError:
            raise ValueError('Unsafe or missing project artifact') from None

def read_operator_file(path, max_size):
    """Read one explicitly supplied startup file, not a new project scope."""
    target = Path(path).resolve(strict=True)
    # This exact file is chosen by the operator, even if outside the project.
    # This override is local to the single read, never surfaced in MCP.
    return ProjectFiles(target.parent, allow_filesystem_root=True).read(target.name, max_size)
