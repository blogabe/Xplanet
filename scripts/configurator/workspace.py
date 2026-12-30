"""Private scratch directory and one bounded renderer process at a time."""

import asyncio
from .owned_io import OwnedIO, checkpoint as io_checkpoint
import os
from pathlib import Path
import signal
import tempfile


class _OutputProtocol(asyncio.SubprocessProtocol):
    """Separate leader exit from inherited pipe EOF using public asyncio APIs."""

    def __init__(self, log, source=None, stdout=None):
        self.log = log
        self.source = source
        self.stdout = stdout
        self.exited = asyncio.Event()
        self.closed = asyncio.Event()

    def connection_made(self, transport):
        if self.source is not None:
            pipe = transport.get_pipe_transport(0)
            if pipe is not None:
                pipe.write(self.source)
                pipe.close()

    def pipe_data_received(self, fd, data):
        if fd == 1 and self.stdout is not None:
            self.stdout.feed(data)
        else:
            self.log.feed(data)

    def process_exited(self):
        self.exited.set()

    def connection_lost(self, exc):
        self.closed.set()


class _CapturedProcess:
    def __init__(self, transport, protocol):
        self.transport, self.protocol = transport, protocol

    @property
    def pid(self):
        return self.transport.get_pid()

    @property
    def returncode(self):
        return self.transport.get_returncode()

    async def wait(self):
        await self.protocol.exited.wait()
        return self.returncode

    async def close_output(self):
        try:
            await asyncio.wait_for(self.protocol.closed.wait(), 2)
        except asyncio.TimeoutError:
            self.protocol.log.feed(
                b"\n[... inherited output pipe remained open; bounded capture stopped ...]\n"
            )
        finally:
            self.transport.close()
            # Close owned pipe transports even when a detached descendant keeps
            # its write end. Never signal a different/escaped process group.
            await asyncio.sleep(0)


def renderer_path(value):
    path = Path(value).expanduser()
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError("Choose an absolute path to an installed Xplanet executable.")
    path = path.resolve()
    if any(c in str(path) for c in "\r\n\0"):
        raise ValueError("The renderer path must not contain control characters.")
    return path


class Workspace:
    def __init__(self):
        self.owned_io = OwnedIO()
        self.temporary = tempfile.TemporaryDirectory(prefix="xplanet-configurator-")
        self.root = Path(self.temporary.name).resolve()
        self.process = None
        self.busy = False
        self.operation = None
        self.stopping = None
        self.hard_killed = None

    async def _run_child(self, args, work, env, log, timeout, *, source=None, stdout=None):
        async def start():
            protocol = _OutputProtocol(log, source, stdout)
            transport, _ = await asyncio.get_running_loop().subprocess_exec(
                lambda: protocol,
                *args,
                cwd=work,
                env=env,
                stdin=asyncio.subprocess.DEVNULL if source is None else asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT if stdout is None else asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            return _CapturedProcess(transport, protocol)

        spawn = asyncio.create_task(start())
        child = None
        try:
            child = self.process = await asyncio.shield(spawn)
            return await asyncio.wait_for(child.wait(), timeout)
        finally:
            if child is None:
                try:
                    child = self.process = await spawn
                except OSError:
                    pass
            try:
                await self.stop()
            finally:
                if child is not None:
                    await child.close_output()

    async def file_operation(self, function, *args, **kwargs):
        if self.busy:
            raise ValueError("Wait for the current operation or cancel it first.")
        self.busy = True
        self.operation = "files"
        try:
            return await self.owned_io.run(function, *args, **kwargs)
        finally:
            self.busy = False
            self.operation = None

    async def stop(self):
        await self.owned_io.stop()
        while self.stopping is not None:
            task = self.stopping
            try:
                await asyncio.shield(task)
            finally:
                if task.done() and self.stopping is task:
                    self.stopping = None
        process = self.process
        if process is None:
            return
        task = asyncio.create_task(self._stop_owned(process))
        self.stopping = task
        try:
            await asyncio.shield(task)
        finally:
            if task.done() and self.stopping is task:
                self.stopping = None

    def _kill_process(self, process):
        if self.hard_killed is process:
            return
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.hard_killed = process

    def kill_owned(self):
        if self.process is not None:
            self._kill_process(self.process)

    async def _stop_owned(self, process):
        if self.hard_killed is not process:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                self.hard_killed = process
        try:
            await asyncio.wait_for(process.wait(), 2)
        except asyncio.TimeoutError:
            pass
        finally:
            self._kill_process(process)
            await process.wait()
            if self.process is process:
                self.process = None

    async def aclose(self):
        await self.stop()
        self.close()

    def close(self):
        self.owned_io.close()
        self.kill_owned()
        self.temporary.cleanup()


def read_bounded(fd, bound):
    chunks = []
    remaining = bound + 1
    while remaining:
        io_checkpoint()
        chunk = os.read(fd, min(65536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)
