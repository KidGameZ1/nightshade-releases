"""Native Windows directory locks for packaged export QA; never shipped in the applications."""
import ctypes
import json
import os
from pathlib import Path
import threading
import time


def retry_windows_io(operation, timeout=2.0):
    """Retry brief Win32 sharing/deferred-delete failures; preserve permanent errors."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return operation()
        except OSError as error:
            if getattr(error, "winerror", None) not in {5, 32, 145} or time.monotonic() >= deadline:
                raise
            time.sleep(0.025)


class ExportLocks:
    def __init__(self, folder, owned_root):
        self.folder = Path(folder)
        self.owned_root = Path(owned_root).resolve()
        self.stop = threading.Event()
        self.thread = None
        self.failure = None

    def __enter__(self):
        if os.name == "nt":
            self.thread = threading.Thread(target=self.serve, name="nightshade-export-lock-qa", daemon=True)
            self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                raise RuntimeError("Windows export lock fixture did not stop")
        if self.failure:
            raise RuntimeError("Windows export lock fixture failed: " + str(self.failure))

    def reply(self, sequence, locked, error=""):
        temporary = self.folder / "response.tmp"
        content = json.dumps(dict(sequence=sequence, locked=locked, error=error))
        def commit():
            temporary.write_text(content, encoding="utf-8")
            os.replace(temporary, self.folder / "response.json")
        retry_windows_io(commit)

    def serve(self):
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        handle = None
        previous = None
        try:
            while not self.stop.wait(0.01):
                request_path = self.folder / "request.json"
                if not request_path.exists():
                    continue
                request = json.loads(request_path.read_text(encoding="utf-8"))
                marker = (request["sequence"], request["action"])
                if marker == previous:
                    continue
                if handle is not None:
                    if not close(handle):
                        raise ctypes.WinError(ctypes.get_last_error())
                    handle = None
                if request["action"] == "lock":
                    path = Path(request["path"])
                    resolved = path.resolve(strict=True)
                    if path.is_symlink() or not resolved.is_dir() or not resolved.is_relative_to(self.owned_root):
                        raise ValueError("Refused directory outside owned export QA workspace")
                    # FILE_SHARE_READ | FILE_SHARE_WRITE, deliberately excluding FILE_SHARE_DELETE.
                    # Rename requires delete sharing. Hold a real directory handle in this parent
                    # process while the separately running native Editor attempts its final move.
                    native = str(resolved)
                    if not native.startswith("\\\\?\\"):
                        native = "\\\\?\\" + native
                    handle = create(native, 0x80000000, 3, None, 3, 0x02000000, None)
                    if handle == ctypes.c_void_p(-1).value:
                        handle = None
                        raise ctypes.WinError(ctypes.get_last_error())
                elif request["action"] != "release":
                    raise ValueError("Unknown export lock action")
                previous = marker
                self.reply(request["sequence"], handle is not None)
        except Exception as error:
            self.failure = error
            try:
                self.reply(request.get("sequence", -1), False, str(error))
            except Exception:
                pass
        finally:
            if handle is not None:
                close(handle)
