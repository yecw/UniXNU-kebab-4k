#!/usr/bin/env python3
"""自检 XNU 补丁系列：文件完整性、hunk 计数、按 series 顺序 git apply。

这个工具只读：临时克隆 tree/.cache/xnu-work 的 HEAD（即未打补丁的源码基线），
在临时目录里按顺序应用补丁，不会改动 xnu-work 或任何源码树。

检查内容：
  1. series 每一行指向的补丁存在、非空、首行是 `diff --git` 或 `---`；
  2. 每个 hunk 头 `@@ -a,b +c,d @@` 的 b/d 与 hunk 体行数一致；
  3. 在临时树里先重放构建记录中的前置补丁（通常是 arch series），
     再按 series 顺序应用本系列的每个补丁，报告第一个失败的补丁；
  4. 每个补丁输出一行 OK/FAIL，最后一行是汇总结论。

退出码：
  0  所有补丁通过
  1  有补丁失败或无法验证
  2  缺少构建树 / git 等前提（没有构建过内核时就是 2）

用法：
  python3 scripts/check-patch-series.py             # 检查本仓库 patches/xnu/series
  python3 scripts/check-patch-series.py --static-only
  python3 scripts/check-patch-series.py --work-tree /path/to/tree/.cache/xnu-work
  python3 scripts/check-patch-series.py --series /path/to/series --no-prelude
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
PROFILE_PREFIXES = ("arch", "soc", "os", "device")


# --------------------------------------------------------------------------
# 数据结构
# --------------------------------------------------------------------------

@dataclass
class Patch:
    index: int
    series_line: int
    label: str
    path: Optional[Path] = None
    resolve_error: str = ""
    static_error: str = ""
    static_note: str = ""
    seq: str = "not-run"          # not-run | ok | fail | skipped
    seq_error: str = ""


@dataclass
class SequenceResult:
    status: str = "not-run"       # not-run | done | prelude-failed | environment
    source: str = ""
    prelude_count: int = 0
    stale: bool = False
    head: str = ""
    error: str = ""
    note: str = ""


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------

def shorten(text: str, limit: int = 320) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def unique_paths(paths: Sequence[Optional[Path]]) -> List[Path]:
    seen = set()
    result = []
    for path in paths:
        if path is None:
            continue
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        result.append(resolved)
    return result


def read_series(series: Path) -> List[Tuple[int, str]]:
    """按构建脚本的规则读取 series：跳过空行和整行注释，保留其余原样。"""
    text = series.read_text(encoding="utf-8", errors="replace")
    entries = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        entry = raw.strip()
        if not entry or entry.startswith("#"):
            continue
        entries.append((lineno, entry))
    return entries


def clean_git_error(stderr: str, returncode: int = 1) -> str:
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    useful = [line for line in lines if line.startswith(("error:", "fatal:", "warning:"))]
    if not useful:
        useful = lines
    if not useful:
        return f"git apply 退出码 {returncode}"
    return shorten("；".join(useful[:4]))


def git_apply(tree: Path, patch: Path) -> Tuple[bool, str]:
    proc = subprocess.run(
        ["git", "-C", str(tree), "apply", str(patch)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode == 0, clean_git_error(proc.stderr, proc.returncode)


def git_text(tree: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(tree), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


# --------------------------------------------------------------------------
# 路径布局与 series 解析
# --------------------------------------------------------------------------

class Layout:
    """series 里 component:/arch: 等前缀的解析规则。"""

    def __init__(self, series: Path, unixnu_root: Optional[Path]):
        self.series = series
        self.series_dir = series.parent
        self.device_root = series.parents[2] if len(series.parents) > 2 else series.parent
        self.workspace = self.device_root.parent
        self.unixnu = unixnu_root

    # -- component: --------------------------------------------------------
    def find_component(self, ident: str) -> Optional[Path]:
        candidates: List[Path] = []
        if self.unixnu:
            candidates += [
                self.unixnu / "kits" / ident,
                self.unixnu / "components" / ident,
                self.unixnu / ident,
            ]
        candidates += [
            self.workspace / ident,
            self.workspace / "kits" / ident,
            self.workspace / "refs" / ident,
        ]
        try:
            for sibling in sorted(self.workspace.iterdir()):
                if sibling.is_dir():
                    candidates.append(sibling / "kits" / ident)
                    candidates.append(sibling / ident)
        except OSError:
            pass
        for candidate in candidates:
            if candidate.is_dir():
                return candidate.resolve()
        return None

    # -- profile 前缀 ------------------------------------------------------
    def profile_roots(self, prefix: str) -> List[Path]:
        if prefix == "device":
            return [self.device_root]
        if self.unixnu is None:
            return []
        if prefix == "arch":
            arch_dir = self.unixnu / "profiles" / "arch"
            if not arch_dir.is_dir():
                return []
            dirs = sorted(
                (p for p in arch_dir.iterdir() if p.is_dir()),
                key=lambda p: (p.name != "arm64", p.name),
            )
            return dirs
        if prefix == "os":
            os_dir = self.unixnu / "profiles" / "os"
            return sorted(p for p in os_dir.iterdir() if p.is_dir()) if os_dir.is_dir() else []
        if prefix == "soc":
            roots: List[Path] = []
            try:
                for sibling in sorted(self.workspace.iterdir()):
                    if sibling.is_dir() and (sibling / "patches" / "xnu" / "series").is_file():
                        roots.append(sibling)
            except OSError:
                pass
            return roots
        return []

    def resolve_entry(self, entry: str, base_dir: Optional[Path] = None) -> Tuple[Optional[Path], str]:
        if entry.startswith("component:"):
            spec = entry[len("component:"):]
            ident, separator, relative = spec.partition("/")
            if not separator:
                return None, f"component: 缺少 ID/path：{entry}"
            component = self.find_component(ident)
            if component is None:
                return None, (
                    f"无法定位组件 {ident}（需要 UniXNU 检出；查找过 kits/{ident}）；"
                    "需人工确认"
                )
            return (component / relative).resolve(), ""

        prefix, separator, relative = entry.partition(":")
        if separator and prefix in PROFILE_PREFIXES:
            roots = self.profile_roots(prefix)
            if not roots:
                return None, f"无法定位 {prefix}: 路径（缺少对应的 profile 目录）；需人工确认"
            tried = []
            for root in roots:
                candidate = (root / relative).resolve()
                tried.append(str(candidate))
                if candidate.is_file():
                    return candidate, ""
            return None, (
                f"无法定位 {prefix}:{relative}（已尝试 {len(tried)} 个 profile 根）；需人工确认"
            )

        target = (Path(base_dir) if base_dir else self.series_dir) / entry
        return target.resolve(), ""


# --------------------------------------------------------------------------
# 静态检查：文件存在性 / 首行 / hunk 计数
# --------------------------------------------------------------------------

def looks_like_file_header(lines: Sequence[str], index: int) -> bool:
    return (
        lines[index].startswith("--- ")
        and index + 1 < len(lines)
        and lines[index + 1].startswith("+++ ")
    )


def is_hunk_boundary(lines: Sequence[str], index: int) -> bool:
    line = lines[index]
    return (
        line.startswith("@@")
        or line.startswith("diff --git ")
        or line.startswith("Index: ")
        or looks_like_file_header(lines, index)
    )


def check_patch_format(path: Path) -> Tuple[str, str]:
    """返回 (static_error, static_note)。static_error 非空表示 FAIL。"""
    errors: List[str] = []
    notes: List[str] = []

    if not path.exists():
        return f"补丁文件不存在：{path}", ""
    if not path.is_file():
        return f"补丁不是普通文件：{path}", ""

    try:
        data = path.read_bytes()
    except OSError as error:
        return f"无法读取补丁：{error}", ""

    if not data.strip():
        return "补丁文件为空", ""

    text = data.decode("utf-8", "replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]

    first = lines[0] if lines else ""
    if not (first.startswith("diff --git ") or first.startswith("--- ")):
        errors.append(f"首行不是 `diff --git` 或 `---`：{shorten(first, 80)!r}")

    hunk_count = 0
    binary = False
    index = 0
    while index < len(lines):
        line = lines[index]

        if line.startswith("GIT binary patch") or line.startswith("Binary files "):
            binary = True
            index += 1
            continue

        if not line.startswith("@@"):
            index += 1
            continue

        match = HUNK_RE.match(line)
        if match is None:
            errors.append(f"第 {index + 1} 行 hunk 头格式错误：{shorten(line, 80)}")
            index += 1
            continue

        hunk_count += 1
        old_start = int(match.group(1))
        new_start = int(match.group(3))
        old_expected = int(match.group(2)) if match.group(2) is not None else 1
        new_expected = int(match.group(4)) if match.group(4) is not None else 1
        header = f"@@ -{old_start},{old_expected} +{new_start},{new_expected} @@"

        old_seen = 0
        new_seen = 0
        cursor = index + 1
        malformed = False
        premature = False

        while old_seen < old_expected or new_seen < new_expected:
            if cursor >= len(lines):
                premature = True
                break

            body = lines[cursor]

            # `\ No newline at end of file` 不计入行数。
            if body.startswith("\\"):
                cursor += 1
                continue

            # 还没数够就遇到下一条 hunk/文件头，说明头部计数偏大。
            if body.startswith("@@") or body.startswith("diff --git ") or body.startswith("Index: ") \
                    or looks_like_file_header(lines, cursor):
                premature = True
                break

            if body.startswith("+"):
                new_seen += 1
            elif body.startswith("-"):
                old_seen += 1
            elif body.startswith(" "):
                old_seen += 1
                new_seen += 1
            elif body == "":
                # git 生成的上下文行一定带空格；空行在这里按上下文计数，
                # 同时明确报出，免得把“丢掉一个空格”的坏补丁当成正常。
                old_seen += 1
                new_seen += 1
                errors.append(f"第 {cursor + 1} 行 hunk 体内出现空行（上下文行应以空格开头）")
            else:
                errors.append(
                    f"第 {cursor + 1} 行 hunk 体不以 `+`、`-`、空格开头：{shorten(body, 60)!r}"
                )
                malformed = True
                break

            cursor += 1

        if premature:
            errors.append(
                f"hunk 计数错误：第 {index + 1} 行 {header}，"
                f"hunk 体提前结束（已计旧 {old_seen}/{old_expected}、新 {new_seen}/{new_expected}）"
            )
        elif not malformed:
            # 头部计数已经数满；多出来的内容行说明头部计数偏小。
            while cursor < len(lines) and lines[cursor].startswith("\\"):
                cursor += 1
            if cursor < len(lines) and not is_hunk_boundary(lines, cursor):
                errors.append(
                    f"hunk 计数错误：第 {index + 1} 行 {header}，"
                    f"按头部计数后第 {cursor + 1} 行仍是内容行（头部计数偏小）"
                )

        index = cursor if cursor > index else index + 1

    if binary:
        notes.append("二进制补丁：hunk 计数不适用，仅由 git apply 验证")
    elif hunk_count == 0:
        errors.append("补丁中没有 hunk（不是可应用的文本补丁）")

    return "；".join(errors), "；".join(notes)


# --------------------------------------------------------------------------
# 构建树 / 构建记录
# --------------------------------------------------------------------------

def detect_unixnu_root(device_root: Path) -> Optional[Path]:
    env = os.environ.get("UNIXNU_ROOT")
    candidates: List[Path] = []
    if env:
        candidates.append(Path(env).expanduser())
    for base in [device_root, *device_root.parents]:
        candidates.append(base / "UniXNU")
        candidates.append(base)
    for candidate in unique_paths(candidates):
        if (candidate / "profiles" / "arch").is_dir():
            return candidate
    return None


def nearby_patch_list(work: Path) -> Optional[Path]:
    # 当前布局：.../kebab/tree/.cache/xnu-work，记录在 .../kebab/xnu-patches.list。
    parents = list(work.parents)
    for index in (2, 1, 0, 3):
        if index < len(parents):
            candidate = parents[index] / "xnu-patches.list"
            if candidate.is_file():
                return candidate
    return None


def detect_work_tree(
    unixnu_root: Optional[Path],
    workspace: Path,
    target_paths: Sequence[Path],
) -> Optional[Path]:
    candidates: List[Path] = []
    roots = [root for root in (unixnu_root, workspace) if root is not None]
    for root in roots:
        if not (root / "out").is_dir():
            continue
        for depth in range(1, 5):
            pattern = "out/" + "/".join(["*"] * depth) + "/tree/.cache/xnu-work"
            try:
                candidates.extend(root.glob(pattern))
            except OSError:
                pass

    def score(path: Path) -> Tuple[int, float]:
        points = 0
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        record = nearby_patch_list(path)
        if record is not None:
            points += 50
            try:
                text = record.read_text(encoding="utf-8", errors="replace")
                points += sum(1 for target in target_paths if str(target) in text)
            except OSError:
                pass
        return points, mtime

    usable = []
    for candidate in candidates:
        try:
            if candidate.is_dir() and (candidate / ".git").exists():
                usable.append((score(candidate), candidate))
        except OSError:
            continue
    if not usable:
        return None
    usable.sort(key=lambda item: (item[0][0], item[0][1]), reverse=True)
    return usable[0][1].resolve()


def normalize_work_tree(value: str) -> Path:
    path = Path(value).expanduser()
    if (path / ".cache" / "xnu-work").is_dir():
        return (path / ".cache" / "xnu-work").resolve()
    return path.resolve()


def read_patch_list(record: Path) -> List[Path]:
    paths = []
    for raw in record.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        path = Path(line)
        if not path.is_absolute():
            path = record.parent / path
        paths.append(path.resolve())
    return paths


def fallback_prelude(layout: Layout) -> Tuple[List[Path], List[str], str]:
    """没有 xnu-patches.list 时，按构建顺序重放 arch/soc series。"""
    paths: List[Path] = []
    warnings: List[str] = []
    sources: List[str] = []

    if layout.unixnu is None:
        return [], ["没有找到 UniXNU 检出，无法定位前置 arch series"], ""

    series_files: List[Path] = []
    arch_series = layout.unixnu / "profiles" / "arch" / "arm64" / "patches" / "xnu" / "series"
    if arch_series.is_file():
        series_files.append(arch_series)
    soc_series = layout.workspace / "UniXNU-sm8250-common" / "patches" / "xnu" / "series"
    if soc_series.is_file():
        series_files.append(soc_series)

    for series_file in series_files:
        sources.append(str(series_file))
        for _, entry in read_series(series_file):
            path, error = layout.resolve_entry(entry, base_dir=series_file.parent)
            if path is None:
                warnings.append(f"{series_file}: {error}")
                continue
            if not path.is_file():
                warnings.append(f"{series_file}: 前置补丁不存在：{path}")
                continue
            paths.append(path)

    return paths, warnings, "，".join(sources)


def build_sequence_plan(
    layout: Layout,
    work: Path,
    target_paths: Sequence[Path],
) -> Tuple[List[Path], str, bool, str]:
    """返回 (前置补丁, 来源说明, 是否与构建记录不一致, 警告)。"""
    record = nearby_patch_list(work)
    if record is not None:
        recorded = read_patch_list(record)
        if target_paths and len(recorded) >= len(target_paths) \
                and list(recorded[-len(target_paths):]) == list(target_paths):
            return recorded[:-len(target_paths)], f"构建记录 {record}", False, ""

        if target_paths:
            wanted = set(target_paths)
            first = next((i for i, path in enumerate(recorded) if path in wanted), None)
            if first is not None:
                warning = (
                    f"{record} 与当前 series 不一致（series 可能在构建后改过）；"
                    f"顺序检查仍取构建记录的前 {first} 个补丁作基线"
                )
                return recorded[:first], f"构建记录 {record}（非精确匹配）", True, warning

    prelude, warnings, sources = fallback_prelude(layout)
    source = sources or "arch/soc series"
    warning = "；".join(warnings)
    return prelude, source, False, warning


def replay(
    work: Path,
    prelude: Sequence[Path],
    patches: Sequence[Patch],
    keep: bool,
) -> SequenceResult:
    result = SequenceResult(source="", prelude_count=len(prelude))
    temp_root = Path(tempfile.mkdtemp(prefix="xnu-patch-check-"))
    tree = temp_root / "tree"
    try:
        proc = subprocess.run(
            ["git", "clone", "--quiet", "--shared", str(work), str(tree)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            result.status = "environment"
            result.error = f"无法从构建树克隆基线：{clean_git_error(proc.stderr, proc.returncode)}"
            return result

        head = git_text(tree, "rev-parse", "--short=12", "HEAD")
        subject = git_text(tree, "log", "-1", "--format=%s")
        result.head = f"{head} {subject}".strip()

        for position, patch in enumerate(prelude, 1):
            if not patch.is_file():
                result.status = "prelude-failed"
                result.error = f"前置补丁 #{position} 不存在：{patch}"
                return result
            ok, error = git_apply(tree, patch)
            if not ok:
                result.status = "prelude-failed"
                result.error = f"前置补丁 #{position} {patch.name} 应用失败：{error}"
                return result

        previous = ""
        broken = False
        for patch in patches:
            if broken:
                patch.seq = "skipped"
                patch.seq_error = f"前一个补丁 {previous} 失败，后续状态不可信"
                continue
            if patch.path is None:
                patch.seq = "skipped"
                patch.seq_error = patch.resolve_error or "补丁路径无法解析"
                broken = True
                previous = patch.label
                continue
            if not patch.path.is_file():
                patch.seq = "fail"
                patch.seq_error = f"文件不存在：{patch.path}"
                broken = True
                previous = patch.label
                continue
            ok, error = git_apply(tree, patch.path)
            if ok:
                patch.seq = "ok"
            else:
                patch.seq = "fail"
                patch.seq_error = error
                broken = True
                previous = patch.label

        result.status = "done"
        return result
    finally:
        if keep:
            print(f"保留临时树：{tree}", file=sys.stderr)
        else:
            shutil.rmtree(temp_root, ignore_errors=True)


# --------------------------------------------------------------------------
# 输出
# --------------------------------------------------------------------------

def entry_result(patch: Patch, sequence_attempted: bool) -> Tuple[str, str]:
    if patch.resolve_error:
        return "FAIL", patch.resolve_error
    if patch.static_error:
        if sequence_attempted and patch.seq == "fail":
            return "FAIL", f"{patch.static_error}；顺序应用失败：{patch.seq_error}"
        return "FAIL", patch.static_error
    if sequence_attempted:
        if patch.seq == "ok":
            return "OK", patch.static_note
        if patch.seq == "fail":
            return "FAIL", f"顺序应用失败：{patch.seq_error}"
        if patch.seq == "skipped":
            return "FAIL", f"顺序应用未验证（{patch.seq_error}）；需人工确认"
    return "OK", patch.static_note


def unreferenced_patches(layout: Layout, patches: Sequence[Patch]) -> List[Path]:
    referenced = {patch.path.resolve() for patch in patches if patch.path is not None}
    result = []
    try:
        for candidate in sorted(layout.series_dir.glob("*.patch")):
            if candidate.resolve() not in referenced:
                result.append(candidate)
    except OSError:
        pass
    return result


def print_report(
    series: Path,
    layout: Layout,
    patches: Sequence[Patch],
    sequence: SequenceResult,
    sequence_attempted: bool,
    static_only: bool,
) -> Tuple[int, int, int]:
    ok = fail = unverified = 0
    for patch in patches:
        status, reason = entry_result(patch, sequence_attempted)
        if status == "OK":
            ok += 1
        else:
            fail += 1
            if patch.seq == "skipped":
                unverified += 1
        line = f"{status:<4} {patch.label}"
        if reason:
            line += "  " + reason
        print(line)

    total = len(patches)
    if sequence_attempted:
        print(f"总计: {total} 个补丁 — 通过 {ok}, 失败 {fail}, 未验证 {unverified}")
    else:
        print(f"静态检查: {total} 个补丁 — 通过 {ok}, 失败 {fail}")

    extra = unreferenced_patches(layout, patches)
    if extra:
        print(
            f"注: {layout.series_dir} 下另有 {len(extra)} 个 .patch 未被 series 引用，"
            "不参与构建和本次检查"
        )

    if static_only:
        if fail:
            names = ", ".join(p.label for p in patches if entry_result(p, False)[0] == "FAIL")
            print(
                f"结论: FAIL（仅静态） — {ok}/{total} 通过，{fail} 个失败；"
                f"需人工确认: {shorten(names, 200)}。退出码 1。"
            )
        else:
            print(
                f"结论: OK（仅静态） — {total}/{total} 个补丁通过文件/首行/hunk 计数检查；"
                "未做顺序应用。退出码 0。"
            )
    elif sequence.status == "no-tree":
        # 调用方会在本函数返回后打印“需要先构建一次内核”，那里才是最后一行。
        return ok, fail, unverified
    elif sequence.status == "unresolved":
        missing_labels = [p.label for p in patches if p.resolve_error]
        print(
            f"结论: INCOMPLETE — 静态检查 {ok}/{total} 通过，"
            f"{len(missing_labels)} 个补丁无法定位，顺序应用未执行；"
            f"需人工确认: {shorten(', '.join(missing_labels), 240)}。退出码 1。"
        )
    elif sequence.status == "done":
        if fail == 0:
            baseline = (
                f"基线={sequence.source}，前置 {sequence.prelude_count} 个补丁"
                if sequence.prelude_count else "基线=源码 HEAD"
            )
            print(
                f"结论: OK — {total}/{total} 个补丁通过静态检查，"
                f"并在临时树按 series 顺序应用成功（{baseline}）。退出码 0。"
            )
        else:
            names = ", ".join(p.label for p in patches if entry_result(p, True)[0] == "FAIL")
            print(
                f"结论: FAIL — {ok}/{total} 通过，{fail} 个失败"
                f"（其中 {unverified} 个因前序失败未验证）；需人工确认: {shorten(names, 240)}。"
                "退出码 1。"
            )
    elif sequence.status == "prelude-failed":
        print(
            f"结论: INCOMPLETE — 前置补丁无法应用（{sequence.error}），"
            "构建记录与当前源码树不一致；建议重新构建一次内核。退出码 2。"
        )
    elif sequence.status == "environment":
        print(f"结论: INCOMPLETE — {sequence.error}。退出码 2。")
    else:
        if fail:
            names = ", ".join(p.label for p in patches if entry_result(p, False)[0] == "FAIL")
            print(
                f"结论: FAIL — 静态检查 {ok}/{total} 通过，{fail} 个失败；"
                f"需人工确认: {shorten(names, 240)}。退出码 1。"
            )
        else:
            print(
                f"结论: INCOMPLETE — 静态检查 {total}/{total} 通过，但顺序应用未执行"
                "（series 中存在无法定位的补丁）。退出码 1。"
            )
    return ok, fail, unverified


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="检查 XNU 补丁系列：文件、hunk 计数、按序 git apply。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--series",
        default=None,
        help="series 文件路径（默认：本脚本所在仓库的 patches/xnu/series）",
    )
    parser.add_argument(
        "--work-tree",
        default=None,
        help="构建生成的 xnu-work 路径（也可传它的 tree 目录）",
    )
    parser.add_argument(
        "--unixnu-root",
        default=None,
        help="UniXNU 检出根目录（用于解析 component:/arch: 前缀和查找构建树）",
    )
    parser.add_argument(
        "--static-only",
        action="store_true",
        help="只做文件/首行/hunk 计数检查，不需要构建树",
    )
    parser.add_argument(
        "--no-prelude",
        action="store_true",
        help="不在临时树里重放前置补丁（直接从头应用本 series）",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="保留临时克隆树，便于排查",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="输出解析到的绝对路径、构建记录和前置补丁信息",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str]) -> int:
    args = parse_args(argv)

    if shutil.which("git") is None:
        print("错误: 需要 git（用于 git apply 验证）", file=sys.stderr)
        return 2

    if args.series:
        series = Path(args.series).expanduser().resolve()
    else:
        series = (Path(__file__).resolve().parent.parent / "patches" / "xnu" / "series")

    if not series.is_file():
        print(f"错误: series 文件不存在：{series}", file=sys.stderr)
        return 2

    default_device_root = series.parents[2] if len(series.parents) > 2 else series.parent
    if args.unixnu_root:
        unixnu_root = Path(args.unixnu_root).expanduser().resolve()
        if not (unixnu_root / "profiles" / "arch").is_dir():
            print(f"错误: --unixnu-root 不像 UniXNU 检出：{unixnu_root}", file=sys.stderr)
            return 2
    else:
        unixnu_root = detect_unixnu_root(default_device_root)

    layout = Layout(series, unixnu_root)

    print(f"series: {series}")
    if unixnu_root:
        print(f"unixnu: {unixnu_root}")
    else:
        print("unixnu: 未找到（component:/arch: 前缀可能无法解析）")

    # 读取并解析 series。
    patches: List[Patch] = []
    for index, (lineno, entry) in enumerate(read_series(series), 1):
        patch = Patch(index=index, series_line=lineno, label=entry)
        patch.path, patch.resolve_error = layout.resolve_entry(entry)
        patches.append(patch)

    # 重复项。
    seen = {}
    for patch in patches:
        if patch.path is None:
            continue
        if patch.path in seen:
            first = seen[patch.path]
            patch.static_error = f"补丁在 series 中重复（第 {first.series_line} 行已出现）"
        else:
            seen[patch.path] = patch

    # 静态检查。
    for patch in patches:
        if patch.path is None or patch.static_error:
            continue
        error, note = check_patch_format(patch.path)
        patch.static_error = error
        patch.static_note = note

    if args.verbose:
        for patch in patches:
            if patch.path is not None:
                print(f"  [{patch.series_line}] {patch.label} -> {patch.path}")

    if args.static_only:
        print_report(series, layout, patches, SequenceResult(), False, True)
        return 1 if any(entry_result(p, False)[0] == "FAIL" for p in patches) else 0

    # 顺序应用需要构建树。
    target_paths = [p.path for p in patches if p.path is not None]
    if args.work_tree:
        work = normalize_work_tree(args.work_tree)
        if not work.is_dir():
            print(f"错误: --work-tree 不存在或不是目录：{work}", file=sys.stderr)
            return 2
        if not (work / ".git").exists():
            print(f"错误: --work-tree 不是 git 工作区（缺少 .git）：{work}", file=sys.stderr)
            return 2
    else:
        work = detect_work_tree(unixnu_root, layout.workspace, target_paths)

    if work is None:
        # 仍把静态结果显示出来，再按要求以 2 退出。
        print_report(series, layout, patches, SequenceResult(status="no-tree"), False, False)
        print(
            "需要先构建一次内核以生成树：未找到 tree/.cache/xnu-work"
            "（运行一次 ./unixnu build kernel，或用 --work-tree 指定）"
        )
        return 2

    print(f"tree:   {work}")

    # 有无法解析的补丁时，顺序应用没有意义；逐条保留静态结论。
    unresolved = [p for p in patches if p.path is None]
    if unresolved:
        print_report(series, layout, patches, SequenceResult(status="unresolved"), False, False)
        return 1

    if args.no_prelude:
        plan_prelude: List[Path] = []
        plan_source = "源码 HEAD（--no-prelude）"
        stale = False
        plan_warning = ""
    else:
        plan_prelude, plan_source, stale, plan_warning = build_sequence_plan(
            layout, work, target_paths
        )
    if plan_warning:
        print(f"注意: {plan_warning}")
    if args.verbose:
        print(f"前置: {len(plan_prelude)} 个补丁（{plan_source}）")
        for path in plan_prelude:
            print(f"  prelude {path}")

    sequence = replay(work, plan_prelude, patches, args.keep)
    sequence.source = plan_source
    sequence.stale = stale
    sequence.note = plan_warning
    if sequence.head:
        print(f"head:   {sequence.head}")
    print(f"base:   {plan_source}，前置 {len(plan_prelude)} 个补丁")

    sequence_attempted = sequence.status == "done"
    print_report(series, layout, patches, sequence, sequence_attempted, False)

    if sequence.status == "prelude-failed":
        return 2
    if sequence.status == "environment":
        return 2
    return 0 if all(entry_result(p, True)[0] == "OK" for p in patches) else 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print("中断", file=sys.stderr)
        sys.exit(130)
