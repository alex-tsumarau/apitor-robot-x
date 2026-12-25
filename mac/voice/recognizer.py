"""Offline streaming speech recognition using Vosk + sounddevice.

Runs a :class:`sounddevice.RawInputStream`, whose audio callback fires on a
PortAudio-owned OS thread (not the Qt main thread and not an asyncio task).
Audio bytes are handed off through a thread-safe ``queue.Queue`` and only
decoded by Vosk when :meth:`VoiceRecognizer.poll` is called -- callers should
drive that from a ``QTimer`` on the Qt/asyncio main thread, which keeps all
Qt signal emission on the thread that owns this ``QObject`` and avoids
relying on cross-thread queued-connection delivery.

Loading a Vosk model is slow (disk I/O + graph construction), so it's split
out as the module-level :func:`load_model` function. Call that with
``asyncio.to_thread`` *before* constructing :class:`VoiceRecognizer`, so the
construction of the ``QObject`` itself -- which must happen on the main
thread for Qt's thread affinity rules to hold -- stays fast.
"""
from __future__ import annotations

import json
import logging
import queue

import sounddevice as sd
import vosk
from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)

vosk.SetLogLevel(-1)  # silence Kaldi's own very chatty stderr logging


def load_model(model_path: str) -> vosk.Model:
    """Blocking model load. Run via ``asyncio.to_thread`` off the Qt main thread."""
    return vosk.Model(model_path)


class VoiceRecognizer(QObject):
    """Streams microphone audio through Vosk and emits recognized text.

    ``model`` must already be loaded (see :func:`load_model`) -- construct
    this object on the Qt main thread so its signals deliver correctly.
    """

    partial_result = Signal(str)
    final_result = Signal(str)
    error = Signal(str)
    listening_changed = Signal(bool)

    def __init__(
        self,
        model: vosk.Model,
        sample_rate: int = 16000,
        device: int | str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.sample_rate = sample_rate
        self.device = device
        self._audio_queue: queue.Queue[bytes] = queue.Queue()
        self._stream: sd.RawInputStream | None = None
        self._model = model
        self._recognizer = vosk.KaldiRecognizer(self._model, sample_rate)

    @property
    def is_listening(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        if self._stream is not None:
            return
        try:
            self._stream = sd.RawInputStream(
                samplerate=self.sample_rate,
                blocksize=8000,
                dtype="int16",
                channels=1,
                device=self.device,
                callback=self._audio_callback,
            )
            self._stream.start()
        except Exception as exc:  # noqa: BLE001 - surface any PortAudio error to the UI
            log.exception("Failed to start audio stream")
            self._stream = None
            self.error.emit(str(exc))
            return
        self.listening_changed.emit(True)
        self._drain_queue_into_recognizer()

    def stop(self) -> None:
        if self._stream is None:
            return
        try:
            self._stream.stop()
            self._stream.close()
        finally:
            self._stream = None
        self.listening_changed.emit(False)

    def poll(self) -> None:
        """Pump any audio chunks collected since the last call. Call from a QTimer."""
        if self._stream is not None:
            self._drain_queue_into_recognizer()

    def _audio_callback(self, indata: bytes, frames: int, time_info: object, status: object) -> None:
        if status:
            log.debug("sounddevice status: %s", status)
        # `indata` is a cffi buffer owned by PortAudio; copy it before queueing.
        self._audio_queue.put(bytes(indata))

    def _drain_queue_into_recognizer(self) -> None:
        while True:
            try:
                chunk = self._audio_queue.get_nowait()
            except queue.Empty:
                return
            if self._recognizer.AcceptWaveform(chunk):
                result = json.loads(self._recognizer.Result())
                text = result.get("text", "")
                if text:
                    self.final_result.emit(text)
            else:
                partial = json.loads(self._recognizer.PartialResult())
                text = partial.get("partial", "")
                if text:
                    self.partial_result.emit(text)
