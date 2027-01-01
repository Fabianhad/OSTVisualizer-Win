import faulthandler
import json
import logging
import os
import platform
import sys
import threading
import traceback
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from PySide6 import QtWidgets
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .application.dtos.file_import_args import (
    ParsedProjectFileArg,
    ProjectFileArgs,
    RejectedProjectFileArg,
    parse_project_file_args,
)
from .application.services.update_check_service import UpdateCheckService
from .config.di_config import configure_application, read_startup_theme_choice
from .infrastructure.app_paths import get_app_data_dir
from .infrastructure.logging.logger_factory import LoggerFactory
from .presentation.components.splash_screen import SplashScreen
from .presentation.main_window import MainWindow
from .presentation.utils.qt_log_handler import install_qt_message_handler
from .presentation.utils.theme import apply_theme_choice, configure_application_style

APP_INSTANCE_NAME = "OSTVisualizer"
_CRASH_LOG_FILE = "crash.log"
_root_logger = logging.getLogger()
_SOCKET_PAYLOAD_TYPE = "open_project_files"


def _unsupported_single_instance_payload_type() -> ValueError:
    return ValueError("Unsupported single-instance payload type")


class _CrashReport:
    stream = None
    app_version = "unknown"


def _bootstrap_logging() -> logging.Logger:
    log_dir = get_app_data_dir()
    LoggerFactory.configure(log_dir)
    return LoggerFactory.get_logger("ost_visualizer.bootstrap")


def _open_crash_log(log_dir: Path):
    return open(
        log_dir / _CRASH_LOG_FILE,
        mode="a",
        encoding="utf-8",
        buffering=1,
    )


def _enable_faulthandler(log_dir: Path, logger: logging.Logger) -> None:
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        _CrashReport.stream = _open_crash_log(log_dir)
        faulthandler.enable(file=_CrashReport.stream, all_threads=True)
    except (OSError, RuntimeError):
        logger.exception("Failed to enable faulthandler")


def _resolve_app_version() -> str:
    return UpdateCheckService.CURRENT_VERSION


def _write_crash_report(kind: str, details: str) -> None:
    _crash_log_stream = _CrashReport.stream
    if _crash_log_stream is None:
        return
    _crash_log_stream.write("\n" + "=" * 80 + "\n")
    _crash_log_stream.write(f"Crash type: {kind}\n")
    _crash_log_stream.write(
        f"Timestamp: {datetime.now().isoformat(timespec='seconds')}\n"
    )
    _crash_log_stream.write(f"App version: {_CrashReport.app_version}\n")
    _crash_log_stream.write(f"Python: {sys.version.replace(os.linesep, ' ')}\n")
    _crash_log_stream.write(f"Platform: {platform.platform()}\n")
    _crash_log_stream.write(f"Executable: {sys.executable}\n")
    _crash_log_stream.write(f"Working directory: {Path.cwd()}\n\n")
    _crash_log_stream.write(details)
    if not details.endswith("\n"):
        _crash_log_stream.write("\n")
    _crash_log_stream.flush()


def _flush_logging() -> None:
    for handler in _root_logger.handlers:
        handler.flush()


def _install_exception_hooks(logger: logging.Logger) -> None:
    def _format_exception(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_traceback,
    ) -> str:
        return "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))

    def _sys_excepthook(exc_type, exc_value, exc_traceback) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        logger.critical(
            "Unhandled exception\n%s",
            _format_exception(exc_type, exc_value, exc_traceback),
        )
        _write_crash_report(
            "Unhandled Python exception",
            _format_exception(exc_type, exc_value, exc_traceback),
        )
        _flush_logging()
        sys.__excepthook__(exc_type, exc_value, exc_traceback)

    def _threading_excepthook(args: threading.ExceptHookArgs) -> None:
        if args.exc_type is KeyboardInterrupt:
            return
        thread_name = args.thread.name if args.thread else "<unknown>"
        formatted = _format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        logger.critical(
            "Unhandled thread exception in %s\n%s",
            thread_name,
            formatted,
        )
        _write_crash_report(
            f"Unhandled thread exception in {thread_name}",
            formatted,
        )
        _flush_logging()
        threading.__excepthook__(args)

    def _unraisablehook(unraisable) -> None:
        formatted = "".join(
            traceback.format_exception(
                unraisable.exc_type,
                unraisable.exc_value,
                unraisable.exc_traceback,
            )
        )
        logger.critical(
            "Unraisable exception in %r\n%s",
            unraisable.object,
            formatted,
        )
        _write_crash_report(
            f"Unraisable exception in {unraisable.object!r}",
            formatted,
        )
        _flush_logging()
        sys.__unraisablehook__(unraisable)

    sys.excepthook = _sys_excepthook
    threading.excepthook = _threading_excepthook
    sys.unraisablehook = _unraisablehook


def _install_runtime_logging() -> logging.Logger:
    logger = _bootstrap_logging()
    _enable_faulthandler(get_app_data_dir(), logger)
    _install_exception_hooks(logger)
    _CrashReport.app_version = _resolve_app_version()
    install_qt_message_handler()
    return logger


def _project_file_args_to_payload(args: ProjectFileArgs) -> bytes:
    payload = {
        "type": _SOCKET_PAYLOAD_TYPE,
        "files": [asdict(item) for item in args.files],
        "rejected": [asdict(item) for item in args.rejected],
    }
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _project_file_args_from_payload(data: bytes) -> ProjectFileArgs:
    payload = json.loads(bytes(data).decode("utf-8"))
    if payload.get("type") != _SOCKET_PAYLOAD_TYPE:
        raise _unsupported_single_instance_payload_type()
    files = [
        ParsedProjectFileArg(
            path=str(item["path"]),
            extension=str(item["extension"]).lower(),
        )
        for item in payload.get("files", [])
    ]
    rejected = [
        RejectedProjectFileArg(
            value=str(item["value"]),
            reason=str(item["reason"]),
        )
        for item in payload.get("rejected", [])
    ]
    return ProjectFileArgs(files=files, rejected=rejected)


def _send_project_file_args(socket: QLocalSocket, args: ProjectFileArgs) -> None:
    socket.write(_project_file_args_to_payload(args))
    socket.flush()
    socket.waitForBytesWritten(1000)


def _install_single_instance_handler(
    server: QLocalServer, window: MainWindow, logger: logging.Logger
) -> None:
    def _on_new_connection() -> None:
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            payload = bytearray()

            def _drain_socket(sock=socket, buffer=payload) -> None:
                if sock.bytesAvailable():
                    buffer.extend(sock.readAll().data())

            def _process_socket(sock=socket, buffer=payload) -> None:
                _drain_socket(sock, buffer)
                if not buffer:
                    return
                try:
                    args = _project_file_args_from_payload(bytes(buffer))
                except Exception as error:
                    logger.warning(
                        "Ignoring malformed single-instance payload: %s",
                        type(error).__name__,
                    )
                    return
                if args.has_file_args:
                    window.enqueue_project_file_args(args)

            socket.readyRead.connect(_drain_socket)
            socket.disconnected.connect(_process_socket)
            socket.disconnected.connect(socket.deleteLater)
            if socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
                _process_socket()

    server.newConnection.connect(_on_new_connection)
    if server.hasPendingConnections():
        _on_new_connection()


def main():
    logger = _install_runtime_logging()
    project_file_args = parse_project_file_args(sys.argv[1:])
    logger.info("Application startup")
    app = QtWidgets.QApplication(sys.argv)
    configure_application_style(app)
    apply_theme_choice(read_startup_theme_choice())
    socket = QLocalSocket()
    socket.connectToServer(APP_INSTANCE_NAME)
    if socket.waitForConnected(200):
        if project_file_args.has_file_args:
            _send_project_file_args(socket, project_file_args)
        socket.close()
        sys.exit(0)
    server = QLocalServer()
    server.removeServer(APP_INSTANCE_NAME)
    server.listen(APP_INSTANCE_NAME)
    app._single_instance_server = server
    splash = SplashScreen()
    splash.show()
    app.processEvents()
    app_controller = None
    lifecycle_orchestrator = None
    try:
        container = configure_application()
        app_controller = container.get("app_controller")
        lifecycle_orchestrator = app_controller.get_service("lifecycle_orchestrator")
        window = MainWindow(
            app_controller,
            splash_screen=splash,
            startup_project_file_args=project_file_args,
        )
        app.main_window = window
        _install_single_instance_handler(server, window, logger)
    except Exception:
        if lifecycle_orchestrator is not None:
            try:
                lifecycle_orchestrator.shutdown()
            except Exception:
                logger.exception("Application startup cleanup failed")
        raise
    try:
        exit_code = app.exec()
    finally:
        try:
            lifecycle_orchestrator.shutdown()
        except Exception:
            logger.exception("Application exit cleanup failed")
    logger.info("Application exiting with code %s", exit_code)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
