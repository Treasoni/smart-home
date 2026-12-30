"""One signed SMB2/3 connection to a selected LAN share. No shared credentials or DFS."""
from contextlib import ExitStack, contextmanager, suppress
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from smbprotocol import MAX_PAYLOAD_SIZE, exceptions as smb
from smbprotocol.connection import Connection
from smbprotocol.file_info import (FileAttributes, FileDirectoryInformation, FileDispositionInformation,
                                   FileFsFullSizeInformation, FileRenameInformation)
from smbprotocol.open import (CreateDisposition, CreateOptions, FilePipePrinterAccessMask as Access,
                              ImpersonationLevel, Open, QueryDirectoryFlags, ShareAccess,
                              SMB2QueryInfoRequest, SMB2QueryInfoResponse, SMB2SetInfoRequest)
from smbprotocol.session import Session
from smbprotocol.tree import TreeConnect
from spnego.exceptions import SpnegoError

from .fnos_storage import Conflict, Entry, Missing, Reader, Storage, StorageError, _active, _temporary, parts, version

_DIRECTORY = FileAttributes.FILE_ATTRIBUTE_DIRECTORY
_REPARSE = FileAttributes.FILE_ATTRIBUTE_REPARSE_POINT
_SHARE = ShareAccess.FILE_SHARE_READ | ShareAccess.FILE_SHARE_WRITE | ShareAccess.FILE_SHARE_DELETE


class _Connection(Connection):
    def receive(self, request, wait=True, timeout=None, resolve_symlinks=False):
        # All opens, including those issued inside smbprotocol, stay on this share.
        return super().receive(request, wait=wait, timeout=timeout or 20, resolve_symlinks=False)


@contextmanager
def _errors():
    try:
        yield
    except StorageError:
        raise
    except (smb.ObjectNameNotFound, smb.ObjectPathNotFound, smb.NoSuchFile, smb.BadNetworkName):
        raise Missing("未找到 SMB 共享、目录或文件。") from None
    except smb.ObjectNameCollision:
        raise Conflict("目标已存在，未覆盖原文件。") from None
    except smb.DiskFull:
        raise StorageError("SMB 共享可用空间不足。") from None
    except (smb.AccessDenied, smb.LogonFailure, smb.SMBAuthenticationError, SpnegoError):
        raise StorageError("SMB 拒绝访问，请检查账号和共享目录权限。") from None
    except (smb.SMBException, OSError, ValueError, OverflowError):
        raise StorageError("SMB 连接失败，请检查 NAS 网络和 SMB2/3 共享设置。") from None


def _entry(name, attributes, size, modified):
    if attributes & _REPARSE:
        raise StorageError("不允许跟随 SMB 目录链接。")
    directory = bool(attributes & _DIRECTORY)
    timestamp = modified.timestamp()
    return Entry(name, directory, 0 if directory else size, timestamp, version(name, size, timestamp))


def _info(file, data, *, query=False):
    message = SMB2QueryInfoRequest() if query else SMB2SetInfoRequest()
    message["info_type"] = data.INFO_TYPE
    message["file_info_class"] = data.INFO_CLASS
    message["file_id"] = file.file_id
    if query:
        message["output_buffer_length"] = len(data)
    else:
        message["buffer"] = data
    tree = file.tree_connect
    response = file.connection.receive(file.connection.send(message, tree.session.session_id, tree.tree_connect_id))
    if query:
        reply = SMB2QueryInfoResponse()
        reply.unpack(response["data"].get_value())
        return reply.parse_buffer(type(data))


class SMB(Storage):
    def __init__(self, config, address):
        super().__init__(config)
        ref = urlsplit(config["url"])
        path = parts(unquote(ref.path[1:]))
        self.base = path[1:] + self.base
        self.share = f"\\\\{address}\\{path[0]}"
        self.connection = _Connection(uuid4(), address, port=ref.port or 445, require_signing=True)
        self.login = config["user"], config["password"]

    def __enter__(self):
        try:
            with _errors():
                self.connection.connect(timeout=6)
                session = Session(self.connection, *self.login, auth_protocol="ntlm",
                                  require_encryption=bool(self.connection.supports_encryption))
                session.connect()
                self.tree = TreeConnect(session, self.share)
                self.tree.connect(use_dfs=False)
                return self
        except BaseException:
            self.__exit__()
            raise
        finally:
            self.login = None

    def __exit__(self, *_):
        if self.connection.transport:
            with suppress(smb.SMBException, OSError):
                self.connection.disconnect(close=False, timeout=3)

    @contextmanager
    def _handle(self, path, access=0, *, directory=None, disposition=CreateDisposition.FILE_OPEN):
        flags = CreateOptions.FILE_OPEN_REPARSE_POINT
        if directory is not None:
            flags |= CreateOptions.FILE_DIRECTORY_FILE if directory else CreateOptions.FILE_NON_DIRECTORY_FILE
        with _errors(), ExitStack() as handles:
            # FILE_OPEN_REPARSE_POINT applies to the final path component only.
            # Pin each ancestor without delete sharing until the leaf is closed.
            for end in range(1, len(path)):
                parent = Open(self.tree, "\\".join(path[:end]))
                parent.create(ImpersonationLevel.Impersonation, Access.FILE_READ_ATTRIBUTES, _DIRECTORY,
                              _SHARE & ~ShareAccess.FILE_SHARE_DELETE, CreateDisposition.FILE_OPEN,
                              CreateOptions.FILE_DIRECTORY_FILE | CreateOptions.FILE_OPEN_REPARSE_POINT)
                handles.callback(parent.close)
                if parent.file_attributes & _REPARSE:
                    raise StorageError("不允许访问 SMB 链接。")
            handle = Open(self.tree, "\\".join(path))
            sharing = ShareAccess.FILE_SHARE_READ if disposition == CreateDisposition.FILE_CREATE else _SHARE
            handle.create(ImpersonationLevel.Impersonation, access | Access.FILE_READ_ATTRIBUTES,
                          _DIRECTORY if directory else FileAttributes.FILE_ATTRIBUTE_NORMAL, sharing,
                          disposition, flags)
            handles.callback(handle.close)
            if handle.file_attributes & _REPARSE:
                raise StorageError("不允许访问 SMB 链接。")
            yield handle

    def _stat(self, path):
        with self._handle(path) as handle:
            return _entry(path[-1] if path else "", handle.file_attributes, handle.end_of_file,
                          handle.last_write_time)

    def _list(self, path):
        with self._handle(path, Access.FILE_READ_DATA, directory=True) as handle:
            flags = QueryDirectoryFlags.SMB2_RESTART_SCANS
            while True:
                try:
                    rows = handle.query_directory("*", FileDirectoryInformation.INFO_CLASS, flags=flags)
                except (smb.NoMoreFiles, smb.NoSuchFile):
                    break
                if not rows:
                    break
                flags = 0
                for row in rows:
                    name = row["file_name"].get_value().decode("utf-16-le")
                    attrs = row["file_attributes"].get_value()
                    if name not in (".", "..") and not attrs & _REPARSE:
                        yield _entry(name, attrs, row["end_of_file"].get_value(), row["last_write_time"].get_value())

    def _mkdir(self, path):
        with self._handle(path, directory=True, disposition=CreateDisposition.FILE_OPEN_IF):
            pass

    def _free(self, path):
        with self._handle(path, directory=True) as handle:
            try:
                info = _info(handle, FileFsFullSizeInformation(), query=True)
            except (smb.InvalidInfoClass, smb.InvalidParameter, smb.NotSupported, smb.AccessDenied):
                return None
            units = info["caller_available_units"].get_value()
            if units >= 0:
                return units * info["sectors_per_unit"].get_value() * info["bytes_per_sector"].get_value()
            return None

    def _reader(self, path):
        manager = self._handle(path, Access.FILE_READ_DATA, directory=False)
        handle = manager.__enter__()

        def read_at(offset, count):
            with _errors():
                return handle.read(offset, min(count, self.connection.max_read_size, MAX_PAYLOAD_SIZE))

        entry = _entry(path[-1], handle.file_attributes, handle.end_of_file, handle.last_write_time)
        return Reader(entry, read_at, lambda: manager.__exit__(None, None, None))

    def _put(self, path, chunks, size, *, probe, cancelled=None):
        stage = path[:-1] + (_temporary(),)
        with self._handle(stage, Access.FILE_WRITE_DATA | Access.DELETE, directory=False,
                          disposition=CreateDisposition.FILE_CREATE) as handle:
            published = False
            try:
                limit = min(self.connection.max_write_size, MAX_PAYLOAD_SIZE)
                offset = 0
                for chunk in chunks:
                    for start in range(0, len(chunk), limit):
                        _active(cancelled)
                        block = chunk[start:start + limit]
                        if handle.write(block, offset=offset) != len(block):
                            raise StorageError("SMB 写入中断，已停止整理。")
                        offset += len(block)
                if offset != size:
                    raise StorageError("SMB 复制未完成。")
                handle.flush()
                rename = FileRenameInformation()
                rename["replace_if_exists"] = False
                rename["file_name"] = "\\".join(path)
                _active(cancelled)
                _info(handle, rename)
                published = True
            finally:
                # Delete only through this operation's exclusive new-file handle.
                if not published or probe:
                    delete = FileDispositionInformation()
                    delete["delete_pending"] = True
                    _info(handle, delete)
