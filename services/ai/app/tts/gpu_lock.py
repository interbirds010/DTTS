from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from types import TracebackType

_PROCESS_LOCK = threading.Lock()


class GpuInferenceLockError(RuntimeError):
    pass


class GpuInferenceFileLock:
    """GPT-SoVITS와 Chatterbox가 한 GPU에 함께 올라가지 않도록 직렬화합니다."""

    def __init__(self, path: Path, timeout_seconds: float = 600.0) -> None:
        self.path = path.resolve()
        self.timeout_seconds = timeout_seconds
        self._file_descriptor: int | None = None

    def acquire(self) -> None:
        if not _PROCESS_LOCK.acquire(timeout=self.timeout_seconds):
            raise GpuInferenceLockError(
                "다른 음성 생성 작업이 끝나기를 기다리는 시간이 초과되었습니다."
            )
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            deadline = time.monotonic() + self.timeout_seconds
            while True:
                try:
                    self._lock_descriptor(descriptor)
                    self._file_descriptor = descriptor
                    return
                except OSError:
                    if time.monotonic() >= deadline:
                        os.close(descriptor)
                        raise GpuInferenceLockError(
                            "다른 음성 엔진 작업이 끝나기를 기다리는 시간이 초과되었습니다."
                        ) from None
                    time.sleep(0.1)
        except Exception:
            _PROCESS_LOCK.release()
            raise

    def release(self) -> None:
        descriptor = self._file_descriptor
        if descriptor is None:
            return
        try:
            self._unlock_descriptor(descriptor)
        finally:
            os.close(descriptor)
            self._file_descriptor = None
            _PROCESS_LOCK.release()

    @staticmethod
    def _lock_descriptor(descriptor: int) -> None:
        if os.name == "nt":
            import msvcrt

            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            return
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _unlock_descriptor(descriptor: int) -> None:
        if os.name == "nt":
            import msvcrt

            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            return
        import fcntl

        fcntl.flock(descriptor, fcntl.LOCK_UN)

    def __enter__(self) -> GpuInferenceFileLock:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc_value, traceback
        self.release()
