"""Authenticate one kiosk tab over Chromium's anonymous DevTools pipe."""

from contextlib import suppress
import fcntl
import json
import os
from pathlib import Path
import select
import signal
import stat
import time

from shutdown_credential import HEADER, load_credential


ORIGIN = "http://127.0.0.1:8080"
PAGE = "/touchscreen/"
PROFILE = Path("/run/smart-wash-kiosk-control")
CHROMIUM = "/usr/bin/chromium"


def chromium_arguments(profile, origin, extra=()):
    return [CHROMIUM, "--ozone-platform=wayland", "--kiosk", "--no-first-run",
            "--no-default-browser-check", "--disable-logging", "--disable-breakpad",
            "--disable-crash-reporter", "--disable-extensions", "--no-proxy-server", "--remote-debugging-pipe",
            f"--user-data-dir={profile}", *extra, origin + PAGE]


def start_chromium(arguments):
    # Keep the source descriptors away from Chromium's fixed input/output FDs.
    command_in, command_out = os.pipe()
    result_in, result_out = os.pipe()
    try:
        with os.fdopen(fcntl.fcntl(command_in, fcntl.F_DUPFD_CLOEXEC, 5), "rb") as source, \
             os.fdopen(fcntl.fcntl(result_out, fcntl.F_DUPFD_CLOEXEC, 5), "wb") as sink:
            environment = {key: value for key, value in os.environ.items() if key != "CREDENTIALS_DIRECTORY"}
            pid = os.posix_spawn(CHROMIUM, arguments, environment, file_actions=[
                (os.POSIX_SPAWN_DUP2, source.fileno(), 3),
                (os.POSIX_SPAWN_DUP2, sink.fileno(), 4),
            ])
    except BaseException:
        os.close(command_out)
        os.close(result_in)
        raise
    finally:
        os.close(command_in)
        os.close(result_out)
    return pid, command_out, result_in


class ChromiumPipe:
    def __init__(self, command, result):
        self.command = command
        self.result = result
        self.sequence = 0
        self.buffer = b""

    def send(self, method, params=None, session=None):
        self.sequence += 1
        command = {"id": self.sequence, "method": method, "params": params or {}}
        if session:
            command["sessionId"] = session
        data = json.dumps(command, separators=(",", ":")).encode() + b"\0"
        if os.write(self.command, data) != len(data):
            raise OSError("Incomplete Chromium command")
        return self.sequence

    def receive(self, deadline=None):
        while True:
            if b"\0" in self.buffer:
                message, self.buffer = self.buffer.split(b"\0", 1)
                return json.loads(message)
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([self.result], [], [], remaining)[0]:
                    raise TimeoutError("Chromium enrollment timed out")
            chunk = os.read(self.result, 4096)
            if not chunk or len(self.buffer) > 65536:
                raise OSError("Chromium enrollment pipe closed or exceeded its size limit")
            self.buffer += chunk

    def request(self, method, params=None, session=None):
        sequence = self.send(method, params, session)
        deadline = time.monotonic() + 10
        while True:
            response = self.receive(deadline)
            if response.get("id") == sequence:
                if "error" in response:
                    raise OSError("Chromium rejected kiosk enrollment")
                return response["result"]

    def enroll(self, origin):
        for _ in range(40):
            pages = self.request("Target.getTargets")["targetInfos"]
            targets = [item for item in pages if item["type"] == "page" and item["url"] == origin + PAGE]
            if len(targets) == 1:
                break
            time.sleep(0.25)
        else:
            raise OSError("Expected exactly one kiosk tab")
        session = self.request("Target.attachToTarget", {"targetId": targets[0]["targetId"], "flatten": True})["sessionId"]
        frame = self.request("Page.getFrameTree", session=session)["frameTree"]["frame"]["id"]
        urls = tuple(origin + "/api/v1/system/shutdown" + suffix for suffix in ("", "/access"))
        self.request("Fetch.enable", {"patterns": [{"urlPattern": url} for url in urls]}, session)
        return session, frame, urls

    def serve(self, origin, credential):
        session, frame, urls = self.enroll(origin)
        while True:
            event = self.receive()
            if event.get("method") == "Inspector.detached":
                raise OSError("Kiosk tab disconnected")
            if event.get("method") != "Fetch.requestPaused" or event.get("sessionId") != session:
                continue
            paused = event["params"]
            request = paused["request"]
            headers = {name.lower(): value for name, value in request["headers"].items()}
            headers.pop(HEADER, None)
            if (paused.get("frameId") == frame and paused.get("resourceType") in ("Fetch", "XHR")
                and not paused.get("redirectedRequestId") and request["url"] in urls
                and request["method"] == "POST" and headers.get("origin") == origin
                and headers.get("x-bravion-shutdown-intent") == "kiosk"):
                headers[HEADER] = credential.issue(request["url"])
            # CDP header overrides apply only to this request, not a redirect.
            self.send("Fetch.continueRequest", {"requestId": paused["requestId"], "headers": [
                {"name": name, "value": value} for name, value in headers.items()
            ]}, session)


def main():
    os.umask(0o077)
    arguments = chromium_arguments(PROFILE, ORIGIN)
    try:
        credential = load_credential()
        info = PROFILE.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
            credential = None
    except OSError:
        credential = None
    if credential is None:
        arguments.remove("--remote-debugging-pipe")
        os.execv(CHROMIUM, arguments)

    pid, command, result = start_chromium(arguments)

    def terminate(_signal, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    try:
        ChromiumPipe(command, result).serve(ORIGIN, credential)
    except (OSError, ValueError, KeyError):
        print("Kiosk enrollment unavailable", flush=True)
        raise SystemExit(1) from None
    finally:
        os.close(command)
        os.close(result)
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGTERM)
        os.waitpid(pid, 0)


if __name__ == "__main__":
    main()
