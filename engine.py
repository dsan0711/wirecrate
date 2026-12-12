from __future__ import annotations

import fnmatch
import hashlib
import logging
import os
import shutil
import stat
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

IS_WIN = sys.platform == "win32"
CHUNK = 4 * 1024 * 1024
TMP_PREFIX = ".wirecrate-"
TRASH_DIR = ".wirecrate-trash"

CONFLICT_MODES = ("newer", "changed")

DEFAULT_EXCLUDES = [
    "Thumbs.db",
    "desktop.ini",
    ".DS_Store",
    "._*",
    "~$*",
    "*.tmp",
    "$RECYCLE.BIN",
    "System Volume Information",
]

EDITOR_CACHE_EXCLUDES = [
    "Media Cache",
    "Media Cache Files",
    "Peak Files",
    "Adobe Premiere Pro Audio Previews",
    "Adobe Premiere Pro Video Previews",
    "*.pek",
    "*.cfa",
    "CacheClip",
]

MODE_MAP = {"update", "archive"}
LEGACY_MODES = {"sync": "archive", "always": "update", "overwrite": "update", "keepboth": "update", "missing": "update"}

Emit = Callable[..., None]


class Cancelled(Exception):
    pass


@dataclass
class Options:
    mode: str = "update"
    conflict: str = "newer"
    mirror: bool = False
    mirror_permanent: bool = False
    verify: bool = True
    verify_mode: str = "size"
    filters_on: bool = True
    excludes: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDES))
    empty_dirs: bool = True
    open_when_done: bool = False
    tolerance_s: float = 2.0

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict | None) -> "Options":
        opts = cls()
        if not isinstance(data, dict):
            return opts
        for key, default in opts.__dict__.items():
            if key in data and isinstance(data[key], type(default)):
                setattr(opts, key, data[key])
            elif key == "tolerance_s" and isinstance(data.get(key), int):
                opts.tolerance_s = float(data[key])
        if opts.conflict not in CONFLICT_MODES:
            opts.conflict = "newer"
        opts.mode = LEGACY_MODES.get(opts.mode, opts.mode)
        if opts.mode not in MODE_MAP:
            opts.mode = "update"
        if opts.verify_mode not in ("size", "hash"):
            opts.verify_mode = "size"
        opts.excludes = [str(x) for x in opts.excludes if str(x).strip()]
        return opts

    def apply_mode(self) -> "Options":
        if self.mode == "archive":
            self.conflict, self.mirror = "changed", True
        else:
            self.conflict, self.mirror = "newer", False
        return self

    @property
    def mirror_active(self) -> bool:
        return self.mirror


def folder_name(path: str) -> str:
    p = os.path.normpath(path)
    name = os.path.basename(p.rstrip("\\/"))
    if name:
        return name
    drive = os.path.splitdrive(p)[0]
    return (drive.replace(":", "").strip("\\/").replace("\\", "_") or "root")


@dataclass
class Job:
    source: str
    target: str
    subfolder: bool = False

    @property
    def dest_root(self) -> str:
        if self.subfolder:
            return os.path.join(self.target, folder_name(self.source))
        return self.target


def xp(path: str) -> str:
    if not IS_WIN:
        return path
    p = os.path.abspath(path)
    if p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.normpath(path)))


def inside(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath((child, parent)) == parent
    except ValueError:
        return False


def key(rel: str) -> str:
    return os.path.normcase(rel)


class Excluder:

    def __init__(self, patterns: list[str]):
        self.names: list[str] = []
        self.paths: list[str] = []
        for raw in patterns:
            p = raw.strip().replace("\\", "/").strip("/")
            if not p or p.startswith("#"):
                continue
            (self.paths if "/" in p else self.names).append(p.lower())

    def __bool__(self) -> bool:
        return bool(self.names or self.paths)

    def match(self, name: str, rel: str) -> bool:
        n = name.lower()
        for pat in self.names:
            if fnmatch.fnmatchcase(n, pat):
                return True
        if self.paths:
            r = rel.replace("\\", "/").lower()
            for pat in self.paths:
                if fnmatch.fnmatchcase(r, pat):
                    return True
        return False


@dataclass(slots=True)
class Entry:
    rel: str
    size: int
    mtime: int


@dataclass
class Tree:
    files: dict[str, Entry] = field(default_factory=dict)
    dirs: dict[str, str] = field(default_factory=dict)
    links_skipped: int = 0
    errors: list[str] = field(default_factory=list)


_REPARSE_LINK_TAGS = (0xA0000003, 0xA000000C)


def _is_link_dir(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)
    if is_junction is not None and is_junction():
        return True
    if IS_WIN:
        try:
            tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
            return tag in _REPARSE_LINK_TAGS
        except OSError:
            return False
    return False


def scan_tree(root: str, excl: Excluder | None, cancel: threading.Event,
              progress: Callable[[int], None] | None = None, skip_internal: bool = False) -> Tree:
    tree = Tree()
    stack = [""]
    count = 0
    first = True
    while stack:
        if cancel.is_set():
            raise Cancelled
        rel_dir = stack.pop()
        full_dir = os.path.join(root, rel_dir) if rel_dir else root
        try:
            it = os.scandir(full_dir)
        except OSError as exc:
            if first:
                raise
            tree.errors.append(f"{full_dir}: {exc.strerror or exc}")
            continue
        first = False
        with it:
            for e in it:
                name = e.name
                rel = os.path.join(rel_dir, name) if rel_dir else name
                if skip_internal and (name.startswith(TMP_PREFIX) or (not rel_dir and name == TRASH_DIR)):
                    continue
                if excl and excl.match(name, rel):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False) or (e.is_symlink() and e.is_dir()):
                        if _is_link_dir(e):
                            tree.links_skipped += 1
                            continue
                        tree.dirs[key(rel)] = rel
                        stack.append(rel)
                    elif e.is_symlink():
                        tree.links_skipped += 1
                    elif e.is_file(follow_symlinks=False):
                        st = e.stat(follow_symlinks=False)
                        tree.files[key(rel)] = Entry(rel, st.st_size, st.st_mtime_ns)
                        count += 1
                        if progress and count % 400 == 0:
                            progress(count)
                except OSError as exc:
                    tree.errors.append(f"{os.path.join(full_dir, name)}: {exc.strerror or exc}")
    if progress:
        progress(count)
    return tree


@dataclass(slots=True)
class Action:
    kind: str
    rel: str
    size: int = 0


@dataclass
class Plan:
    job: Job
    actions: list[Action] = field(default_factory=list)
    unchanged: int = 0
    target_newer: int = 0
    newer: list[Action] = field(default_factory=list)
    copy_bytes: int = 0
    errors: list[str] = field(default_factory=list)
    links_skipped: int = 0
    free_bytes: int | None = None

    def count(self, kind: str) -> int:
        return sum(1 for a in self.actions if a.kind == kind)

    @property
    def work(self) -> int:
        return sum(1 for a in self.actions if a.kind != "rmdir")


def decide(src: Entry, dst: Entry | None, conflict: str, tol_ns: int) -> str | None:
    if dst is None:
        return "new"
    same = src.size == dst.size and abs(src.mtime - dst.mtime) <= tol_ns
    if same:
        return None
    if conflict == "newer" and dst.mtime > src.mtime + tol_ns:
        return "older"
    return "update"


def plan_job(job: Job, opts: Options, cancel: threading.Event, emit: Emit,
             cache: dict[str, Tree]) -> Plan:
    plan = Plan(job)
    excl = Excluder(opts.excludes) if opts.filters_on else None
    tol = int(max(0.0, opts.tolerance_s) * 1_000_000_000)

    ck = norm(job.source)
    src = cache.get(ck)
    if src is None:
        emit("phase", phase="scan_src", path=job.source, count=0)
        src = scan_tree(xp(job.source), excl, cancel,
                        lambda n: emit("phase", phase="scan_src", path=job.source, count=n))
        cache[ck] = src
    plan.errors.extend(src.errors)
    plan.links_skipped = src.links_skipped

    dest_root = job.dest_root
    if os.path.isdir(dest_root):
        emit("phase", phase="scan_dst", path=dest_root, count=0)
        dst = scan_tree(xp(dest_root), excl, cancel,
                        lambda n: emit("phase", phase="scan_dst", path=dest_root, count=n),
                        skip_internal=True)
        plan.errors.extend(dst.errors)
    else:
        dst = Tree()

    for k, e in src.files.items():
        if k in dst.dirs:
            plan.errors.append(f"{e.rel}: a folder with this name exists in the target")
            continue
        kind = decide(e, dst.files.get(k), opts.conflict, tol)
        if kind is None:
            plan.unchanged += 1
        elif kind == "older":
            plan.target_newer += 1
            plan.newer.append(Action("update", e.rel, e.size))
        else:
            plan.actions.append(Action(kind, e.rel, e.size))
            plan.copy_bytes += e.size

    if opts.empty_dirs:
        for k, rel in src.dirs.items():
            if k not in dst.dirs:
                if k in dst.files:
                    plan.errors.append(f"{rel}: a file with this name exists in the target")
                else:
                    plan.actions.append(Action("mkdir", rel))

    if opts.mirror_active:
        for k, d in dst.files.items():
            if k not in src.files and k not in src.dirs:
                plan.actions.append(Action("delete", d.rel, d.size))
        extra_dirs = [rel for k, rel in dst.dirs.items() if k not in src.dirs]
        extra_dirs.sort(key=lambda r: r.count(os.sep), reverse=True)
        plan.actions.extend(Action("rmdir", rel) for rel in extra_dirs)

    try:
        probe = dest_root if os.path.isdir(dest_root) else job.target
        plan.free_bytes = shutil.disk_usage(probe).free
    except OSError:
        plan.free_bytes = None
    return plan


def plan_all(jobs: list[Job], opts: Options, cancel: threading.Event, emit: Emit) -> list[Plan]:
    cache: dict[str, Tree] = {}
    plans = []
    for i, job in enumerate(jobs):
        emit("phase", phase="plan", index=i + 1, total=len(jobs))
        plans.append(plan_job(job, opts, cancel, emit, cache))
    return plans


Issue = tuple[str, dict]


def validate(jobs: list[Job], opts: Options) -> tuple[list[Issue], list[Issue]]:
    errors: list[Issue] = []
    warnings: list[Issue] = []
    if not jobs:
        return [("err_no_links", {})], []
    checked: dict[str, bool] = {}

    def isdir(p: str) -> bool:
        n = norm(p)
        if n not in checked:
            checked[n] = os.path.isdir(p)
        return checked[n]

    for job in jobs:
        if not isdir(job.source):
            errors.append(("err_src_missing", {"path": job.source}))
            continue
        if not isdir(job.target):
            errors.append(("err_dst_missing", {"path": job.target}))
            continue
        s, d = norm(job.source), norm(job.dest_root)
        if inside(d, s) or inside(s, d):
            errors.append(("err_nested", {"src": job.source, "dst": job.dest_root}))

    roots = [(norm(j.dest_root), j) for j in jobs]
    seen_pairs: set[tuple[str, str]] = set()
    for i, (a, ja) in enumerate(roots):
        for j, (b, jb) in enumerate(roots):
            if i >= j:
                continue
            pair = (a, b)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            if a == b:
                if norm(ja.source) == norm(jb.source):
                    continue
                if opts.mirror_active:
                    errors.append(("err_mirror_shared", {"path": ja.dest_root}))
                else:
                    warnings.append(("warn_shared", {"path": ja.dest_root}))
            elif opts.mirror_active and (inside(b, a) or inside(a, b)):
                outer = ja.dest_root if inside(b, a) else jb.dest_root
                errors.append(("err_mirror_shared", {"path": outer}))
    return errors, warnings


def space_warnings(plans: list[Plan]) -> list[Issue]:
    need: dict[str, int] = {}
    free: dict[str, int] = {}
    label: dict[str, str] = {}
    for p in plans:
        if p.free_bytes is None:
            continue
        k = norm(p.job.target)
        need[k] = need.get(k, 0) + p.copy_bytes
        free[k] = p.free_bytes
        label[k] = p.job.target
    return [("warn_space", {"path": label[k], "need": need[k], "free": free[k]})
            for k in need if need[k] > free[k]]


@dataclass
class Report:
    new: int = 0
    updated: int = 0
    deleted: int = 0
    mkdirs: int = 0
    unchanged: int = 0
    target_newer: int = 0
    failed: int = 0
    bytes: int = 0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)
    dest_roots: list[str] = field(default_factory=list)

    @property
    def copied(self) -> int:
        return self.new + self.updated


def _make_writable(path: str) -> None:
    try:
        st = os.stat(path, follow_symlinks=False)
        if IS_WIN and not st.st_mode & stat.S_IWRITE:
            os.chmod(path, st.st_mode | stat.S_IWRITE)
    except OSError:
        pass


def _hash_file(path: str, cancel: threading.Event) -> bytes:
    h = hashlib.blake2b(digest_size=32)
    buf = bytearray(CHUNK)
    view = memoryview(buf)
    with open(path, "rb", buffering=0) as f:
        while True:
            if cancel.is_set():
                raise Cancelled
            n = f.readinto(buf)
            if not n:
                break
            h.update(view[:n])
    return h.digest()


def copy_file(src: str, dst: str, opts: Options, cancel: threading.Event,
              pause: threading.Event, on_bytes: Callable[[int], None]) -> int:
    parent = os.path.dirname(dst)
    os.makedirs(parent, exist_ok=True)
    tmp = os.path.join(parent, f"{TMP_PREFIX}{uuid.uuid4().hex[:12]}.part")
    hasher = hashlib.blake2b(digest_size=32) if opts.verify and opts.verify_mode == "hash" else None
    written = 0
    try:
        before = os.stat(src)
        buf = bytearray(CHUNK)
        view = memoryview(buf)
        with open(src, "rb", buffering=0) as reader, open(tmp, "xb") as writer:
            while True:
                if cancel.is_set():
                    raise Cancelled
                while pause.is_set():
                    if cancel.is_set():
                        raise Cancelled
                    time.sleep(0.1)
                n = reader.readinto(buf)
                if not n:
                    break
                chunk = view[:n]
                writer.write(chunk)
                if hasher is not None:
                    hasher.update(chunk)
                written += n
                on_bytes(n)
        after = os.stat(src)
        if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
            raise OSError("source file changed while copying")
        if opts.verify:
            if os.stat(tmp).st_size != written or written != after.st_size:
                raise OSError("verification failed (size mismatch)")
            if hasher is not None and _hash_file(tmp, cancel) != hasher.digest():
                raise OSError("verification failed (checksum mismatch)")
        os.utime(tmp, ns=(before.st_atime_ns, before.st_mtime_ns))
        if os.path.lexists(dst):
            _make_writable(dst)
        os.replace(tmp, dst)
        return written
    finally:
        if os.path.lexists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                logging.exception("Could not remove temp file %s", tmp)


class Runner:
    def __init__(self, plans: list[Plan], opts: Options, cancel: threading.Event,
                 pause: threading.Event, emit: Emit):
        self.plans = plans
        self.opts = opts
        self.cancel = cancel
        self.pause = pause
        self.emit = emit
        self.report = Report()
        self.total_bytes = sum(p.copy_bytes for p in plans)
        self.total_items = sum(p.work for p in plans)
        self.done_bytes = 0
        self.done_items = 0
        self._t0 = time.monotonic()
        self._last_emit = 0.0
        self._sample_t = self._t0
        self._sample_b = 0
        self._speed: float | None = None
        self._paused_at: float | None = None
        self._paused_total = 0.0

    def _tick(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_emit < 0.15:
            return
        span = now - self._sample_t
        if span > 0.4:
            inst = (self.done_bytes - self._sample_b) / span
            self._speed = inst if self._speed is None else 0.3 * inst + 0.7 * self._speed
            self._sample_t, self._sample_b = now, self.done_bytes
        remaining = max(0, self.total_bytes - self.done_bytes)
        eta = remaining / self._speed if self._speed and self._speed > 1 else None
        self._last_emit = now
        self.emit("progress", done_bytes=self.done_bytes, total_bytes=self.total_bytes,
                  done_items=self.done_items, total_items=self.total_items,
                  speed=self._speed or 0.0, eta=eta, report=self.report)

    def _on_bytes(self, n: int) -> None:
        self.done_bytes += n
        self._tick()

    def run(self) -> Report:
        r = self.report
        stamp = time.strftime("%Y-%m-%d_%H%M%S")
        try:
            for plan in self.plans:
                root = plan.job.dest_root
                r.unchanged += plan.unchanged
                r.target_newer += plan.target_newer
                r.errors.extend(plan.errors)
                r.failed += len(plan.errors)
                if norm(root) not in (norm(x) for x in r.dest_roots):
                    r.dest_roots.append(root)
                if plan.actions:
                    os.makedirs(xp(root), exist_ok=True)
                for act in plan.actions:
                    if self.cancel.is_set():
                        raise Cancelled
                    self._do(plan, act, stamp)
            return r
        finally:
            r.seconds = time.monotonic() - self._t0
            self._tick(force=True)

    def _do(self, plan: Plan, act: Action, stamp: str) -> None:
        r = self.report
        job = plan.job
        root = job.dest_root
        dst = xp(os.path.join(root, act.rel))
        if act.kind in ("new", "update"):
            self.emit("file", rel=act.rel, target=root, size=act.size)
        start_bytes = self.done_bytes
        try:
            if act.kind in ("new", "update"):
                src = xp(os.path.join(job.source, act.rel))
                copy_file(src, dst, self.opts, self.cancel, self.pause, self._on_bytes)
                r.bytes += act.size
                if act.kind == "new":
                    r.new += 1
                else:
                    r.updated += 1
            elif act.kind == "mkdir":
                os.makedirs(dst, exist_ok=True)
                r.mkdirs += 1
            elif act.kind == "delete":
                if self.opts.mirror_permanent:
                    _make_writable(dst)
                    os.remove(dst)
                else:
                    trash = xp(os.path.join(root, TRASH_DIR, stamp, act.rel))
                    os.makedirs(os.path.dirname(trash), exist_ok=True)
                    os.replace(dst, trash)
                r.deleted += 1
            elif act.kind == "rmdir":
                try:
                    os.rmdir(dst)
                except OSError:
                    pass
                return
        except Cancelled:
            raise
        except OSError as exc:
            r.failed += 1
            msg = f"{act.rel} → {root}: {exc.strerror or exc}" if isinstance(exc, OSError) else str(exc)
            r.errors.append(msg)
            logging.error("Failed: %s", msg)
            if act.kind in ("new", "update"):
                self.done_bytes = start_bytes + act.size
        self.done_items += 1
        self._tick()


def include_newer(plans: list[Plan]) -> None:
    for p in plans:
        p.actions.extend(p.newer)
        p.copy_bytes += sum(a.size for a in p.newer)
        p.target_newer = 0
        p.newer = []


def total_summary(plans: list[Plan]) -> dict:
    s = dict(new=0, update=0, delete=0, mkdir=0, unchanged=0,
             target_newer=0, bytes=0, errors=0, work=0)
    for p in plans:
        for a in p.actions:
            if a.kind in s:
                s[a.kind] += 1
        s["unchanged"] += p.unchanged
        s["target_newer"] += p.target_newer
        s["bytes"] += p.copy_bytes
        s["errors"] += len(p.errors)
        s["work"] += sum(1 for a in p.actions if a.kind not in ("rmdir",))
    return s
