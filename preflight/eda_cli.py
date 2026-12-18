"""嘉立创 EDA 专业版官方命令行 ``lceda-pro``（4.1.128+）适配器，只读使用。

安全约定（都由代码强制，不靠调用方自觉）：

1. **只打开副本**：``.eprj3`` 文件夹工程被打开后与磁盘双向同步，编辑器里的任何改动都会落盘。
   所以 :func:`live_board` 总是先把整个工程文件夹复制到临时目录，只打开副本；
   结束后核对原工程所有文件的 SHA256 未变，变了就报错。
2. **只关自己开的会话**：``session list`` 里 ``origin=user`` 的是用户自己的窗口，绝不触碰。
3. **不弹窗**：Windows 下子进程隐藏控制台窗口；工程以 ``--headless true`` 无界面打开。
4. **异常也要收尾**：无论中途成功失败，会话都会 ``session close --destroy``。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ENV_EXE = "LCEDA_PRO_EXE"
DEFAULT_TIMEOUT_S = 180

# 运行在编辑器里的只读脚本：等待并打开目标 PCB 文档 → 激活标签页 → 读图元 ID 与网络 → （可选）跑官方 DRC
LIVE_JS = r"""
const sleep = ms => new Promise(r => setTimeout(r, ms));
const a = __CLI__.args;
let opened = null;
for (let i = 0; i < 60; i++) {
  try {
    opened = await eda.dmt_EditorControl.openDocument(a.pcb);
    if (opened && String(opened).indexOf(a.pcb) === 0) break;
  } catch (e) {}
  await sleep(500);
}
if (!opened || String(opened).indexOf(a.pcb) !== 0) throw new Error("OPEN_DOCUMENT_FAILED " + opened);
try { await eda.dmt_EditorControl.activateDocument(opened); } catch (e) {}
for (let i = 0; i < 20; i++) {
  try {
    const cur = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    if (cur && cur.uuid === a.pcb) break;
  } catch (e) {}
  await sleep(300);
}
await sleep(800);
const pidOf = p => (p && p.primitiveId !== undefined && p.primitiveId !== null)
  ? p.primitiveId
  : (p && typeof p.getState_PrimitiveId === "function" ? p.getState_PrimitiveId() : null);
const ids = async (cls) => (await eda[cls].getAll()).map(pidOf).filter(Boolean);
const out = {
  components: await ids("pcb_PrimitiveComponent"),
  tracks: await ids("pcb_PrimitiveLine"),
  vias: await ids("pcb_PrimitiveVia"),
  pours: await ids("pcb_PrimitivePour"),
  nets: (await eda.pcb_Net.getAllNetsName()).filter(Boolean),
};
if (a.drc) out.drc = JSON.parse(JSON.stringify(await eda.pcb_Drc.check(true, false, true)));
return out;
"""


class CliError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


# 传输层：输入参数列表与超时秒数，返回 (退出码, 标准输出, 标准错误)。测试时可替换。
Transport = Callable[[list, float], tuple]


def _default_exe_candidates() -> list[str]:
    """跨平台常规安装位置自动发现（仅读取标准系统环境变量，不含任何硬编码私人路径）。"""
    cands: list[str] = []
    env_val = os.environ.get(ENV_EXE)
    if env_val:
        cands.append(env_val)
    which_val = shutil.which("lceda-pro")
    if which_val:
        cands.append(which_val)
    exe_name = "lceda-pro.exe" if os.name == "nt" else "lceda-pro"
    for root_var in ("LOCALAPPDATA", "ProgramFiles", "ProgramW6432"):
        root = os.environ.get(root_var)
        if not root:
            continue
        for sub in ("lceda-pro", "LCEDA-Pro", os.path.join("Programs", "lceda-pro"), os.path.join("Programs", "LCEDA-Pro")):
            cands.append(os.path.join(root, sub, exe_name))
    return cands


def find_exe(explicit: str | None = None) -> str:
    """显式指定的路径不存在时直接报错，不悄悄换用别的安装。"""
    if explicit:
        if Path(explicit).exists():
            return str(explicit)
        raise CliError("EXE_NOT_FOUND", f"指定的 lceda-pro 不存在：{explicit}")
    for cand in _default_exe_candidates():
        if cand and Path(cand).is_file():
            return str(cand)
    raise CliError("EXE_NOT_FOUND", f"找不到 lceda-pro 可执行文件：请用 --exe 指定，或设置环境变量 {ENV_EXE}")


def subprocess_transport(exe: str) -> Transport:
    def run(args: list, timeout: float):
        kw = {}
        if sys.platform == "win32":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0
            kw = {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": si}
        p = subprocess.run([exe, *args], capture_output=True, timeout=timeout, **kw)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    return run


def parse_envelope(stdout: str):
    """命令行输出是 ``{"ok":..,"value":..}`` 信封；ok 为 false 时抛 CliError。"""
    try:
        env = json.loads(stdout[stdout.index("{"):stdout.rindex("}") + 1])
    except ValueError as e:
        raise CliError("BAD_OUTPUT", f"无法解析命令行输出：{stdout[:200]!r}") from e
    if not env.get("ok"):
        err = env.get("error") or {}
        raise CliError(str(err.get("code") or "CLI_FAILED"), str(err.get("message") or err or env)[:500])
    return env.get("value")


class LcedaCli:
    def __init__(self, transport: Transport):
        self._t = transport

    def _call(self, args: list, timeout: float = DEFAULT_TIMEOUT_S):
        try:
            rc, out, err = self._t(args, timeout)
        except subprocess.TimeoutExpired as e:
            raise CliError("TIMEOUT", f"{args[0]} 超过 {timeout} 秒") from e
        if not out.strip():
            raise CliError("NO_OUTPUT", f"{args[0]} 无输出（退出码 {rc}）：{err[:200]}")
        return parse_envelope(out)

    def doctor(self) -> dict:
        return self._call(["doctor"], 30)

    def sessions(self) -> list:
        return self._call(["session", "list"], 30) or []

    def open_headless(self, project_file: Path) -> str:
        v = self._call(["open", "--path", str(project_file), "--headless", "true"])
        sid = (v or {}).get("sessionId")
        if not sid:
            raise CliError("NO_SESSION", f"open 未返回 sessionId：{v}")
        return sid

    def invoke(self, sid: str, code: str, args: dict | None = None, timeout_ms: int = 120_000):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
            fh.write(code)
            js = fh.name
        try:
            cmd = ["invoke", "--session", sid, "--code-file", js, "--timeout", str(timeout_ms)]
            if args is not None:
                cmd += ["--args", json.dumps(args, ensure_ascii=False)]
            return self._call(cmd, timeout_ms / 1000 + 30)
        finally:
            os.unlink(js)

    def close_own(self, sid: str) -> None:
        """只关闭本工具打开的会话：若该会话被列为 origin=user，拒绝关闭。"""
        try:
            listed = {s.get("sessionId"): s for s in self.sessions()}
        except CliError:
            listed = {}
        if (listed.get(sid) or {}).get("origin") == "user":
            raise CliError("REFUSE_USER_SESSION", f"会话 {sid} 属于用户窗口，拒绝关闭")
        self._call(["session", "close", "--session", sid, "--destroy"], 60)


def tree_sha256(folder: Path) -> dict:
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(folder))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def flatten_drc(drc) -> list:
    """官方 DRC 结果是多层 {name, list:[...]} 树；取出叶子违规项。"""
    items = []

    def walk(node, path):
        if isinstance(node, list):
            for n in node:
                walk(n, path)
        elif isinstance(node, dict):
            if "errorType" in node:
                items.append({
                    "category": " / ".join(path) or node.get("errorType"),
                    "rule": node.get("ruleName"),
                    "type": node.get("errorType"),
                    "explanation": ((node.get("explanation") or {}).get("str")),
                    "objects": [o.get("typeName") for o in (node.get("obj1"), node.get("obj2")) if isinstance(o, dict)],
                })
            elif "list" in node:
                name = node.get("name")
                walk(node["list"], path + [str(name)] if name and (not path or path[-1] != name) else path)

    walk(drc, [])
    return items


@dataclass
class LiveResult:
    components: list = field(default_factory=list)
    tracks: list = field(default_factory=list)
    vias: list = field(default_factory=list)
    pours: list = field(default_factory=list)
    nets: list = field(default_factory=list)
    drc: list | None = None


@contextmanager
def _copied_project(project_file: Path, work_dir: Path | None):
    src = project_file.resolve().parent
    wd = None
    if work_dir is not None:
        wd = Path(work_dir).resolve()
        if wd == src or src in wd.parents:
            raise CliError("INVALID_WORK_DIR", f"临时工作目录不能位于原工程目录内：{wd}")
        wd.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="preflight-", dir=wd))
    try:
        dst = tmp / src.name
        shutil.copytree(src, dst, symlinks=True)
        yield dst / project_file.name
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def live_board(project_file, pcb_uuid: str, cli: LcedaCli, run_drc: bool = True,
               work_dir: Path | None = None) -> LiveResult:
    """用官方命令行读取一块 PCB（在副本上），返回实机图元 id 与官方 DRC 结果。"""
    project_file = Path(project_file).resolve()
    before = tree_sha256(project_file.parent)
    try:
        with _copied_project(project_file, work_dir) as copy_file:
            if copy_file.resolve() == project_file:
                raise CliError("NOT_A_COPY", "内部错误：试图打开原工程")
            sid = cli.open_headless(copy_file)
            try:
                v = cli.invoke(sid, LIVE_JS, {"pcb": pcb_uuid, "drc": run_drc}) or {}
            finally:
                cli.close_own(sid)
    finally:
        if tree_sha256(project_file.parent) != before:
            raise CliError("ORIGINAL_CHANGED", "原工程文件在读取期间发生变化")
    return LiveResult(
        components=v.get("components") or [], tracks=v.get("tracks") or [],
        vias=v.get("vias") or [], pours=v.get("pours") or [], nets=v.get("nets") or [],
        drc=flatten_drc(v["drc"]) if run_drc and "drc" in v else None,
    )
