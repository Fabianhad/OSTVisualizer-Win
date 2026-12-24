import contextlib
import hmac
import json
import logging
import os
import secrets
import threading
import warnings
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict, Unpack

from PySide6 import QtCore
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from shiboken6 import isValid

from ...application.dtos.ai_takeoff_dtos import (
    AI_TAKEOFF_BRIDGE_SERVER_NAME,
    AI_TAKEOFF_COMMAND_ARGUMENTS,
    AI_TAKEOFF_COMMANDS,
    AI_TAKEOFF_DIR_NAME,
    AI_TAKEOFF_SESSION_CREDENTIAL_FILE_NAME,
    APP_DATA_DIR_NAME,
    COMMAND_GET_QUANTITIES,
    COMMAND_LIST_ASSUMPTIONS,
    COMMAND_LIST_LEVELS,
    COMMAND_LIST_SEGMENTS,
    COMMAND_LIST_SHEETS,
    COMMAND_LIST_TEXT,
    COMMAND_RENDER_SHEET,
    ERROR_BUSY,
    ERROR_FEATURE_DENIED,
    ERROR_INVALID_ARGUMENT,
    ERROR_UNAUTHORIZED,
    ERROR_UNEXPECTED,
    ERROR_UNKNOWN_COMMAND,
    SIDECAR_REBIND_REQUIRED,
    AiTakeoffRequestError,
    error_result,
    ok_result,
)
from ..texts import (
    AI_TAKEOFF_BRIDGE_MESSAGE_AI_TAKEOFF_IS_NOT_ENABLED_OR,
    AI_TAKEOFF_BRIDGE_MESSAGE_MALFORMED_REQUEST,
    AI_TAKEOFF_BRIDGE_MESSAGE_NO_COMPLETE_REQUEST_WAS_RECEIVED_IN,
    AI_TAKEOFF_BRIDGE_MESSAGE_OST_VISUALIZER_IS_BUSY_WITH_OTHER,
    AI_TAKEOFF_BRIDGE_MESSAGE_REQUEST_TOO_LARGE,
    AI_TAKEOFF_BRIDGE_MESSAGE_SESSION_CREDENTIAL_REJECTED,
    AI_TAKEOFF_BRIDGE_MESSAGE_THE_COMMAND_FAILED,
    AI_TAKEOFF_BRIDGE_MESSAGE_THIS_COMMAND_IS_NOT_AVAILABLE,
    AI_TAKEOFF_BRIDGE_MESSAGE_UNKNOWN_OR_MALFORMED_ARGUMENTS,
)
from ..utils.keyword_options import reject_unknown_options
from .ai_takeoff_crop_renderer import render_crop_png
from .ai_takeoff_write_commands import DeferredReply

logger = logging.getLogger(__name__)
MAX_REQUEST_BYTES = 64 * 1024
MAX_CONCURRENT_WORKERS = 2
MAX_OPEN_CONNECTIONS = 8
IDLE_REQUEST_TIMEOUT_MS = 10000
_BUSY_MESSAGE = AI_TAKEOFF_BRIDGE_MESSAGE_OST_VISUALIZER_IS_BUSY_WITH_OTHER


def ai_takeoff_session_token_path() -> Path:
    return (
        Path.home()
        / APP_DATA_DIR_NAME
        / AI_TAKEOFF_DIR_NAME
        / AI_TAKEOFF_SESSION_CREDENTIAL_FILE_NAME
    )


def _new_session_token() -> str:
    return secrets.token_urlsafe(32)


def _ignore_audit(_tool: str, _arguments: dict, _outcome: str) -> None:
    return None


class TakeoffCommandBridgeOptions(TypedDict, total=False):
    server_name: str
    token_factory: Callable[[], str]
    parent: QtCore.QObject | None
    max_workers: int
    max_connections: int
    idle_timeout_ms: int
    write_commands: object
    audit: Callable[[str, dict, str], None]


@dataclass(frozen=True)
class _ValidatedRequest:
    command: str
    handler: Callable[[dict], object]
    arguments: dict


class TakeoffCommandBridge(QtCore.QObject):
    _job_finished = QtCore.Signal(object, object)
    rebind_suggested = QtCore.Signal()

    def __init__(
        self,
        read_service,
        pdf_source,
        access_allowed: Callable[[], bool],
        token_path: Path,
        **options: Unpack[TakeoffCommandBridgeOptions],
    ):
        reject_unknown_options(
            "TakeoffCommandBridge.__init__", options, TakeoffCommandBridgeOptions
        )
        super().__init__(options.get("parent"))
        self._read_service = read_service
        self._pdf_source = pdf_source
        self._access_allowed = access_allowed
        self._token_path = Path(token_path)
        self._server_name = options.get("server_name", AI_TAKEOFF_BRIDGE_SERVER_NAME)
        self._token_factory = options.get("token_factory", _new_session_token)
        self._token: str | None = None
        self._buffers: dict = {}
        self._open_sockets: set = set()
        self._active_workers = 0
        self._max_workers = max(
            1, int(options.get("max_workers", MAX_CONCURRENT_WORKERS))
        )
        self._max_connections = max(
            1, int(options.get("max_connections", MAX_OPEN_CONNECTIONS))
        )
        self._idle_timeout_ms = max(
            1, int(options.get("idle_timeout_ms", IDLE_REQUEST_TIMEOUT_MS))
        )
        self._server: QLocalServer | None = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_new_connection)
        self._job_finished.connect(self._finish)
        self._commands = {
            COMMAND_LIST_SHEETS: self._list_sheets,
            COMMAND_RENDER_SHEET: self._render_sheet,
            COMMAND_LIST_TEXT: self._list_text,
            COMMAND_LIST_SEGMENTS: self._list_segments,
            COMMAND_GET_QUANTITIES: self._get_quantities,
            COMMAND_LIST_LEVELS: self._list_levels,
            COMMAND_LIST_ASSUMPTIONS: self._list_assumptions,
        }
        write_commands = options.get("write_commands")
        if write_commands is not None:
            self._commands.update(write_commands.handlers())
        self._audit = options.get("audit", _ignore_audit)

    @property
    def commands(self) -> tuple:
        return tuple(name for name in AI_TAKEOFF_COMMANDS if name in self._commands)

    def start(self) -> bool:
        if self._server is None:
            return False
        server = self._server
        listening = False
        failed_listen = False
        try:
            token = self._token_factory()
            _stage_token(self._token_path, token)
            server.removeServer(self._server_name)
            listening = True
            if server.listen(self._server_name):
                self._token = token
                _publish_token(self._token_path)
            else:
                failed_listen = True
        except OSError as exc:
            logger.warning(
                "Failed to write the AI takeoff session token: %s", type(exc).__name__
            )
            error = self._abandon_start(listening, after=type(exc).__name__)
            if error is not None:
                raise error from exc
            return False
        except BaseException as exc:
            error = self._abandon_start(listening, pending=exc)
            if error is exc:
                raise
            raise error from exc
        if failed_listen:
            logger.warning("Failed to start the AI takeoff bridge")
            error = self._abandon_start(False, after="a failed listen")
            if error is not None:
                raise error
            return False
        return True

    def _abandon_start(
        self,
        listening: bool,
        after: str | None = None,
        pending: BaseException | None = None,
    ) -> BaseException | None:
        steps = []
        if listening:
            steps.extend((self._server.close, self._remove_own_token))
        steps.append(
            lambda: _staged_token_path(self._token_path).unlink(missing_ok=True)
        )
        error = _run_steps(steps, after, pending)
        if listening:
            self._token = None
        return error

    def cleanup(self) -> None:
        if self._server is None and not self._commands:
            return
        steps = []
        server = self._server
        if server is not None:
            steps.extend(
                (
                    lambda: self._disconnect_new_connection(server),
                    server.close,
                    lambda: server.removeServer(self._server_name),
                )
            )
        steps.extend(
            (
                self._abort_connections,
                self._forget_requests,
                self._remove_own_token,
                self._release_state,
                self._disconnect_own_signals,
                self.deleteLater,
            )
        )
        error = _run_steps(steps)
        if error is not None:
            raise error

    def _disconnect_new_connection(self, server: QLocalServer) -> None:
        with contextlib.suppress(TypeError, RuntimeError):
            server.newConnection.disconnect(self._on_new_connection)

    def _abort_connections(self) -> None:
        steps = []
        for socket in self.findChildren(QLocalSocket):
            steps.extend((socket.abort, socket.deleteLater))
        error = _run_steps(steps)
        if error is not None:
            raise error

    def _forget_requests(self) -> None:
        self._buffers.clear()
        self._open_sockets.clear()

    def _release_state(self) -> None:
        self._token = None
        self._server = None
        self._read_service = None
        self._pdf_source = None
        self._commands = {}

    def _disconnect_own_signals(self) -> None:
        error = _run_steps(
            [
                lambda signal=signal: self._disconnect_signal(signal)
                for signal in (self._job_finished, self.rebind_suggested)
            ]
        )
        if error is not None:
            raise error

    @staticmethod
    def _disconnect_signal(signal) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            with contextlib.suppress(TypeError, RuntimeError):
                signal.disconnect()

    def _remove_own_token(self) -> None:
        if self._token is None:
            return
        try:
            if self._token_path.read_text(encoding="utf-8").strip() == self._token:
                self._token_path.unlink()
        except (OSError, ValueError):
            pass

    def _on_new_connection(self) -> None:
        while self._server is not None and self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            socket.setParent(self)
            if len(self._open_sockets) >= self._max_connections:
                socket.disconnected.connect(socket.deleteLater)
                self._respond(socket, error_result(ERROR_BUSY, _BUSY_MESSAGE))
                continue
            self._open_sockets.add(id(socket))
            self._buffers[id(socket)] = bytearray()
            socket.readyRead.connect(lambda socket=socket: self._on_ready_read(socket))
            socket.disconnected.connect(lambda socket=socket: self._forget(socket))
            QtCore.QTimer.singleShot(
                self._idle_timeout_ms,
                socket,
                lambda socket=socket: self._on_idle(socket),
            )

    def _forget(self, socket: QLocalSocket) -> None:
        self._buffers.pop(id(socket), None)
        self._open_sockets.discard(id(socket))
        socket.deleteLater()

    def _on_idle(self, socket: QLocalSocket) -> None:
        if self._buffers.pop(id(socket), None) is None or not isValid(socket):
            return
        self._respond(
            socket,
            error_result(
                ERROR_INVALID_ARGUMENT,
                AI_TAKEOFF_BRIDGE_MESSAGE_NO_COMPLETE_REQUEST_WAS_RECEIVED_IN,
            ),
        )

    def _on_ready_read(self, socket: QLocalSocket) -> None:
        buffer = self._buffers.get(id(socket))
        if buffer is None:
            return
        buffer.extend(bytes(socket.readAll()))
        if len(buffer) > MAX_REQUEST_BYTES:
            self._buffers.pop(id(socket), None)
            self._respond(
                socket,
                error_result(
                    ERROR_INVALID_ARGUMENT, AI_TAKEOFF_BRIDGE_MESSAGE_REQUEST_TOO_LARGE
                ),
            )
            return
        if b"\n" not in buffer:
            return
        self._buffers.pop(id(socket), None)
        line = bytes(buffer).split(b"\n", 1)[0]
        self._handle(socket, line)

    def _handle(self, socket: QLocalSocket, line: bytes) -> None:
        request = self._validate_request(line)
        if not isinstance(request, _ValidatedRequest):
            self._respond(socket, request)
            return
        self._dispatch(socket, request)

    def _validate_request(self, line: bytes) -> _ValidatedRequest | dict:
        try:
            request = json.loads(line.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            return error_result(
                ERROR_INVALID_ARGUMENT, AI_TAKEOFF_BRIDGE_MESSAGE_MALFORMED_REQUEST
            )
        if not isinstance(request, dict):
            return error_result(
                ERROR_INVALID_ARGUMENT, AI_TAKEOFF_BRIDGE_MESSAGE_MALFORMED_REQUEST
            )
        token = request.get("token")
        if (
            self._token is None
            or not isinstance(token, str)
            or not hmac.compare_digest(
                token.encode("utf-8", "surrogatepass"),
                self._token.encode("utf-8", "surrogatepass"),
            )
        ):
            return error_result(
                ERROR_UNAUTHORIZED,
                AI_TAKEOFF_BRIDGE_MESSAGE_SESSION_CREDENTIAL_REJECTED,
            )
        command = request.get("command")
        handler = self._commands.get(command) if isinstance(command, str) else None
        if handler is None:
            return error_result(
                ERROR_UNKNOWN_COMMAND,
                AI_TAKEOFF_BRIDGE_MESSAGE_THIS_COMMAND_IS_NOT_AVAILABLE,
            )
        arguments = request.get("arguments")
        if arguments is None:
            arguments = {}
        if (
            not isinstance(arguments, dict)
            or not set(arguments) <= AI_TAKEOFF_COMMAND_ARGUMENTS[command]
        ):
            return error_result(
                ERROR_INVALID_ARGUMENT,
                AI_TAKEOFF_BRIDGE_MESSAGE_UNKNOWN_OR_MALFORMED_ARGUMENTS,
            )
        if not self._access_allowed():
            return error_result(
                ERROR_FEATURE_DENIED,
                AI_TAKEOFF_BRIDGE_MESSAGE_AI_TAKEOFF_IS_NOT_ENABLED_OR,
            )
        return _ValidatedRequest(command, handler, arguments)

    def _dispatch(self, socket: QLocalSocket, request: _ValidatedRequest) -> None:
        command = request.command
        arguments = request.arguments
        try:
            worker_job = request.handler(arguments)
        except AiTakeoffRequestError as exc:
            self._reply(socket, command, arguments, error_result(exc.code, exc.message))
            return
        except Exception as exc:
            logger.exception("AI takeoff command failed: %s", type(exc).__name__)
            self._reply(
                socket,
                command,
                arguments,
                error_result(
                    ERROR_UNEXPECTED, AI_TAKEOFF_BRIDGE_MESSAGE_THE_COMMAND_FAILED
                ),
            )
            return
        if isinstance(worker_job, dict):
            self._reply(socket, command, arguments, worker_job)
            return
        if isinstance(worker_job, DeferredReply):
            worker_job.attach(
                lambda result, socket=socket: self._finish_deferred(
                    socket, command, arguments, result
                )
            )
            return
        if self._active_workers >= self._max_workers:
            self._reply(
                socket, command, arguments, error_result(ERROR_BUSY, _BUSY_MESSAGE)
            )
            return
        self._active_workers += 1
        threading.Thread(
            target=self._run_worker_job,
            args=(socket, (command, arguments), worker_job),
            name="AiTakeoffBridgeWorker",
            daemon=True,
        ).start()

    def _reply(
        self, socket: QLocalSocket, command: str, arguments: dict, result: dict
    ) -> None:
        self._respond(socket, result)
        try:
            self._audit(command, arguments, str(result.get("status", "")))
        except Exception as exc:
            logger.warning("AI takeoff audit failed: %s", type(exc).__name__)
        data = result.get("data")
        if (
            isinstance(data, dict)
            and data.get("sidecar_status") == SIDECAR_REBIND_REQUIRED
        ):
            self.rebind_suggested.emit()

    def _finish_deferred(
        self, socket, command: str, arguments: dict, result: dict
    ) -> None:
        if self._server is None or not isValid(socket):
            return
        self._reply(socket, command, arguments, result)

    def _run_worker_job(
        self, socket: QLocalSocket, request: tuple, job: Callable[[], dict]
    ) -> None:
        try:
            result = job()
        except AiTakeoffRequestError as exc:
            result = error_result(exc.code, exc.message)
        except BaseException as exc:
            logger.exception("AI takeoff worker job failed: %s", type(exc).__name__)
            result = error_result(
                ERROR_UNEXPECTED, AI_TAKEOFF_BRIDGE_MESSAGE_THE_COMMAND_FAILED
            )
        try:
            self._job_finished.emit(socket, (request, result))
        except RuntimeError:
            logger.info("AI takeoff bridge closed before a command finished")

    def _finish(self, socket, outcome: tuple) -> None:
        self._active_workers = max(0, self._active_workers - 1)
        if self._server is None or not isValid(socket):
            return
        (command, arguments), result = outcome
        self._reply(socket, command, arguments, result)

    @staticmethod
    def _respond(socket: QLocalSocket, result: dict) -> None:
        payload = json.dumps(result).encode("ascii") + b"\n"
        socket.write(payload)
        socket.flush()
        socket.disconnectFromServer()

    def _list_sheets(self, arguments: dict):
        text_hints = arguments.get("text_hints")
        result = self._read_service.list_sheets(
            bid_uid=arguments.get("bid_uid"),
            cursor=arguments.get("cursor"),
            limit=arguments.get("limit"),
            text_hints=text_hints,
        )
        if text_hints is not True:
            return result
        snapshots = self._read_service.sheet_hint_snapshots(result)
        service = self._read_service
        return lambda: service.sheet_text_hints(result, snapshots)

    def _get_quantities(self, arguments: dict) -> dict:
        return self._read_service.get_quantities(
            bid_uid=arguments.get("bid_uid"),
            group_by=arguments.get("group_by", "condition"),
        )

    def _list_levels(self, arguments: dict) -> dict:
        return self._read_service.list_levels(bid_uid=arguments.get("bid_uid"))

    def _list_assumptions(self, arguments: dict) -> dict:
        return self._read_service.list_assumptions(
            bid_uid=arguments.get("bid_uid"), status=arguments.get("status")
        )

    def _list_text(self, arguments: dict) -> Callable[[], dict]:
        snapshot = self._read_service.page_snapshot(arguments.get("page_uid"))
        service = self._read_service
        return lambda: service.list_text(
            snapshot,
            bbox_pts=arguments.get("bbox_pts"),
            query=arguments.get("query"),
            cursor=arguments.get("cursor"),
            limit=arguments.get("limit"),
        )

    def _list_segments(self, arguments: dict) -> Callable[[], dict]:
        snapshot = self._read_service.page_snapshot(arguments.get("page_uid"))
        service = self._read_service
        return lambda: service.list_segments(
            snapshot,
            bbox_pts=arguments.get("bbox_pts"),
            cursor=arguments.get("cursor"),
            limit=arguments.get("limit"),
            kinds=arguments.get("kinds"),
        )

    def _render_sheet(self, arguments: dict) -> dict | Callable[[], dict]:
        snapshot = self._read_service.page_snapshot(arguments.get("page_uid"))
        overlay_status = self._read_service.overlay_status(arguments.get("overlay_ids"))
        if not snapshot.is_pdf:
            return ok_result(
                {
                    "page_uid": snapshot.uid,
                    "image": None,
                    "overlay_status": overlay_status,
                },
                "not_pdf",
            )
        plan = self._read_service.plan_crop(
            snapshot, crop_pts=arguments.get("crop_pts"), dpi=arguments.get("dpi")
        )
        pdf_source = self._pdf_source

        def render() -> dict:
            data = render_crop_png(pdf_source, plan)
            data["overlay_status"] = overlay_status
            status = "ok" if data["image"] is not None else data["render_status"]
            return ok_result(data, status)

        return render


def _staged_token_path(path: Path) -> Path:
    return path.with_name(path.name + ".tmp")


def _stage_token(path: Path, token: str) -> None:
    data = token.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    _staged_token_path(path).write_bytes(data)


def _publish_token(path: Path) -> None:
    os.replace(_staged_token_path(path), path)


def _is_interrupt(error: BaseException | None) -> bool:
    return error is not None and not isinstance(error, Exception)


def _run_steps(
    steps: Iterable[Callable[[], object]],
    after: str | None = None,
    pending: BaseException | None = None,
) -> BaseException | None:
    leading = pending
    label = after if pending is None else type(pending).__name__
    for step in steps:
        try:
            step()
        except BaseException as exc:
            name = type(exc).__name__
            if label is None:
                leading, label = exc, name
            elif _is_interrupt(exc) and not _is_interrupt(leading):
                if leading is not None:
                    _log_secondary(name, type(leading).__name__)
                leading, label = exc, name
            else:
                _log_secondary(label, name)
    return leading


def _log_secondary(after: str, failed: str) -> None:
    logger.warning(
        "An AI takeoff bridge cleanup step failed after %s: %s", after, failed
    )
