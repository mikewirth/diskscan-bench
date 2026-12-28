"""One untimed, isolated resource observation. Never mix with hyperfine scores."""
import os
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

try:
    import psutil
except ImportError:
    psutil = None

INTERVAL_MS = 2


def decode_stdout(data):
    """Sysinternals DU redirects CSV as UTF-16LE, sometimes without a BOM."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if data.startswith("Path,".encode("utf-16-le")):
        return data.decode("utf-16-le", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


windows_allocation = None
if os.name == "nt":
    try:
        from windows_allocation import allocation as windows_allocation
    except (AttributeError, OSError):
        pass  # The OS may not expose the requested file information class.


if sys.platform == "darwin":
    import ctypes

    # psutil.children() builds a parent map by querying *every* PID on
    # macOS. Even a single sweep can outlast an entire scan.
    _listpids = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_listpids
    _listpids.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
    _listpids.restype = ctypes.c_int


def descendants(root):
    if sys.platform != "darwin":
        return root.children(recursive=True)
    pending = [root.pid]
    found = []
    seen = {root.pid}
    while pending:
        parent = pending.pop()
        capacity = 32
        while True:
            pids = (ctypes.c_int * capacity)()
            ctypes.set_errno(0)
            size = _listpids(6, parent, pids, ctypes.sizeof(pids))  # PROC_PPID_ONLY
            if size <= 0 and ctypes.get_errno():
                raise OSError(ctypes.get_errno(), "proc_listpids")
            if size < ctypes.sizeof(pids):
                break
            capacity *= 2
        for pid in pids[:size // ctypes.sizeof(ctypes.c_int)]:
            if pid in seen or pid <= 0:
                continue
            seen.add(pid)
            try:
                child = psutil.Process(pid)
                if child.ppid() == parent:
                    found.append(child)
                    pending.append(pid)
            except psutil.NoSuchProcess:
                continue
    return found


def allocated(root):
    """Allocated bytes of reachable regular files, once per inode."""
    total = 0
    seen = set()
    stack = [root]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    try:
                        # Windows DirEntry.stat() lacks the device and inode.
                        st = os.lstat(entry.path) if windows_allocation else entry.stat(follow_symlinks=False)
                        if windows_allocation and st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                            continue  # never traverse junctions
                        if stat.S_ISDIR(st.st_mode):
                            stack.append(entry.path)
                        elif stat.S_ISREG(st.st_mode):
                            if windows_allocation and not st.st_ino:
                                raise OSError("file identity unavailable")
                            key = (st.st_dev, st.st_ino)
                            if key not in seen:
                                total += windows_allocation(entry.path) if windows_allocation else st.st_blocks * 512
                                seen.add(key)
                    except FileNotFoundError:  # SQLite checkpoint or rename
                        continue
        except FileNotFoundError:
            continue
    return total


def tree_rss(root, app=None):
    """Sum current resident sets in one sweep. Exclude GUI automation."""
    if app is not None:
        # Automation may start unrelated helpers. Never substitute those or
        # the Python launcher for an app that did not start or already exited.
        children = descendants(root) if sys.platform == "darwin" else root.children()
        root = next((p for p in children if p.ppid() == root.pid and p.name().casefold() == app.casefold()), None)
        if root is None:
            return None
    processes = [root, *descendants(root)]
    rss = 0
    for process in processes:
        try:
            rss += process.memory_info().rss
        except psutil.NoSuchProcess:
            continue
    return rss or None


def observe(argv, cwd, env, app=None, timeout=900):
    stats = dict(interval_ms=INTERVAL_MS, rss_samples=0, disk_samples=0,
                 peak_tree_rss_bytes=None, peak_disk_bytes=None, retained_disk_bytes=None)
    if not psutil:
        stats["rss_unavailable"] = "psutil not installed"
    disk_supported = windows_allocation is not None or hasattr(os.stat_result, "st_blocks")
    if not disk_supported:
        stats["disk_unavailable"] = "allocated blocks unavailable"

    def disk(final=False):
        # Retry after process exit even if an open file denied a live query.
        if not disk_supported or (not final and "disk_unavailable" in stats):
            return
        try:
            size = allocated(cwd)
        except OSError:
            stats.update(disk_unavailable="cannot read workspace", peak_disk_bytes=None)
            return
        if final:
            stats["retained_disk_bytes"] = size
        else:
            stats["disk_samples"] += 1
        if stats["disk_samples"] and "disk_unavailable" not in stats:
            stats["peak_disk_bytes"] = max(size, stats["peak_disk_bytes"] or 0)

    stop = threading.Event()

    def sample():
        root = None
        while not stop.is_set() and proc.poll() is None:
            disk()
            if "rss_unavailable" not in stats:
                try:
                    root = root or psutil.Process(proc.pid)
                    rss = tree_rss(root, app)
                    if rss:
                        stats["rss_samples"] += 1
                        stats["peak_tree_rss_bytes"] = max(rss, stats["peak_tree_rss_bytes"] or 0)
                except psutil.NoSuchProcess:
                    break
                except (psutil.Error, OSError):
                    stats.update(rss_unavailable="cannot inspect process tree", peak_tree_rss_bytes=None)
            stop.wait(INTERVAL_MS / 1000)

    # Drain stdout while sampling. The reader and its buffers are outside
    # the process tree and nothing redirects scanner stdout into the workspace.
    with subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL) as proc:
        monitor = threading.Thread(target=sample)
        monitor.start()
        try:
            stdout, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            if psutil:
                try:
                    for child in descendants(psutil.Process(proc.pid)):
                        try:
                            child.kill()
                        except psutil.Error:
                            pass
                except (psutil.Error, OSError):
                    pass
            proc.kill()
            raise
        finally:
            stop.set()
            monitor.join()
    disk(final=True)
    if not stats["rss_samples"]:
        stats.setdefault("rss_unavailable", "no live RSS sample")
    if not stats["disk_samples"]:
        stats.setdefault("disk_unavailable", "no live disk sample")
    return decode_stdout(stdout), proc.returncode, stats


def measure(tool, command, parse):
    """Build argv and parse any exports before discarding the private workspace."""
    try:
        with tempfile.TemporaryDirectory(prefix="dsb-resource-") as work:
            env = os.environ.copy()
            env.pop("DSB_GUI_TIMES", None)
            for name, keys in (("home", ("HOME", "USERPROFILE")), ("tmp", ("TMPDIR", "TMP", "TEMP")),
                               ("cache", ("XDG_CACHE_HOME", "LOCALAPPDATA")),
                               ("config", ("XDG_CONFIG_HOME", "APPDATA")), ("data", ("XDG_DATA_HOME",)),
                               ("state", ("XDG_STATE_HOME",))):
                directory = os.path.join(work, name)
                os.mkdir(directory, 0o700)
                env.update(dict.fromkeys(keys, directory))
            scratch = os.path.join(work, "export")
            indexed = tool["id"] == "nulldisk-indexed"
            if indexed:
                os.mkdir(scratch, 0o700)
            stdout, code, stats = observe(command(scratch), work, env,
                                          app=tool.get("requires", "") if tool.get("timing") == "harness" else None,
                                          timeout=300 if tool["track"] == "gui" else 900)
            if code not in tool.get("ok_exit", [0]):
                return dict(error=f"resource run exited {code}")
            if indexed and not (Path(scratch) / "browse.sqlite").is_file():
                return dict(error="indexed helper produced no catalog")
            total = parse(stdout, scratch)
            if not isinstance(total, int):
                return dict(error="no valid scan total")
            return dict(stats, reported_bytes=total, exit_code=code)
    except subprocess.TimeoutExpired:
        return dict(error="resource run timed out")
    except OSError as exc:
        return dict(error=f"resource run failed ({type(exc).__name__})")
