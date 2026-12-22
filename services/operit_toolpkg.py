"""Operit ToolPkg 脚本插件执行器（自研）：清单 toolpkg_id/display_name/version/main/tools/permissions；
脚本在宿主 Node vm 沙箱执行（无 require/process/fs，仅注入 args 与超时），结果 JSON 返回。"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIRS = (ROOT / "config" / "operit" / "toolpkg", ROOT / "data" / "operit" / "toolpkg")
_ALLOWED = frozenset({"workspace.read", "workspace.write", "clipboard.read", "notify", "net.read"})

_RUNNER = r"""
const fs=require('fs'),vm=require('vm');const raw=process.argv[1]||'{}',L=[];
const s=Object.create(null);s.__raw=raw;vm.createContext(s,{codeGeneration:{strings:false,wasm:false}});
const d=(o,r,e)=>process.stdout.write(JSON.stringify({ok:o,result:r,error:e,logs:L}));
try{vm.runInContext("globalThis.args=JSON.parse(__raw);delete globalThis.__raw;globalThis.__logs=[];globalThis.console=Object.freeze({log:function(){for(var i=0;i<arguments.length;i++)globalThis.__logs.push(String(arguments[i]));}});",s,{timeout:1e3});
vm.runInContext(fs.readFileSync(0,'utf8'),s,{timeout:2e3});const f=s.main;
if(typeof f!=='function')throw Error('main(args) not defined');
Promise.resolve(f(s.args)).then(v=>{try{L.push.apply(L,JSON.parse(vm.runInContext('JSON.stringify(__logs)',s,{timeout:500})))}catch(_){}d(true,v,null)}).catch(e=>d(false,null,String(e&&e.message||e)));}
catch(e){d(false,null,String(e&&e.message||e));}
"""


class ToolPkgError(RuntimeError):
    pass


@dataclass
class ToolPkg:
    pkg_id: str
    display_name: str
    version: str
    main: str
    tools: list[dict[str, Any]]
    permissions: list[str]
    manifest_path: Path
    script_path: Path

    @property
    def safe_permissions(self) -> list[str]:
        return [p for p in self.permissions if p in _ALLOWED]


class ToolPkgRegistry:
    def __init__(self, dirs: tuple[Path, ...] | None = None) -> None:
        self.dirs = list(dirs) if dirs is not None else list(DEFAULT_DIRS)

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[str] = set()
        for directory in self.dirs:
            if not directory.is_dir():
                continue
            for manifest in sorted(directory.glob("*.json")):
                pkg = self._load(manifest)
                if pkg is None or pkg.pkg_id in seen:
                    continue
                seen.add(pkg.pkg_id)
                rel = str(manifest.parent.relative_to(ROOT))
                out.append({"toolpkg_id": pkg.pkg_id, "display_name": pkg.display_name, "version": pkg.version,
                    "main": pkg.main, "tools": pkg.tools, "permissions": pkg.safe_permissions,
                    "installed": pkg.script_path.is_file(),
                    "source": rel if str(manifest.parent).startswith(str(ROOT)) else str(manifest.parent)})
        return out

    def get(self, pkg_id: str) -> ToolPkg:
        for directory in self.dirs:
            manifest = directory / f"{pkg_id}.json"
            if manifest.is_file():
                pkg = self._load(manifest)
                if pkg is not None and pkg.pkg_id == pkg_id:
                    return pkg
        raise ToolPkgError(f"toolpkg not found: {pkg_id}")

    def _load(self, manifest: Path) -> ToolPkg | None:
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        pid = str(raw.get("toolpkg_id") or raw.get("id") or "").strip()
        if not pid or not all(c.isalnum() or c in "_-" for c in pid):
            return None
        main = str(raw.get("main") or f"{pid}.js")
        if "/" in main or "\\" in main or main.startswith("."):
            main = f"{pid}.js"
        tools = raw.get("tools") if isinstance(raw.get("tools"), list) else []
        perms = [str(p) for p in raw.get("permissions") or []]
        return ToolPkg(pkg_id=pid, display_name=str(raw.get("display_name") or raw.get("name") or pid),
            version=str(raw.get("version") or ""), main=main, tools=tools, permissions=perms,
            manifest_path=manifest, script_path=manifest.parent / main)

    def run(self, pkg_id: str, args: dict[str, Any] | None = None, timeout_s: float = 4.0) -> dict[str, Any]:
        pkg = self.get(pkg_id)
        if not pkg.script_path.is_file():
            raise ToolPkgError(f"script missing for {pkg_id}: {pkg.main}")
        env = {"PATH": os.environ.get("PATH", ""), "NODE_OPTIONS": ""}
        if os.name == "nt":
            for key in ("SystemRoot", "TEMP", "TMP"):
                if os.environ.get(key):
                    env[key] = os.environ[key]
        try:
            proc = subprocess.run([os.environ.get("AGF_NODE_BIN") or "node", "-e", _RUNNER, json.dumps(args or {}, ensure_ascii=False)],
                input=pkg.script_path.read_text(encoding="utf-8"), capture_output=True, text=True, timeout=timeout_s, env=env)
        except FileNotFoundError as exc:
            raise ToolPkgError("node runtime not available") from exc
        except subprocess.TimeoutExpired as exc:
            raise ToolPkgError(f"toolpkg timeout after {timeout_s}s") from exc
        if proc.returncode != 0:
            raise ToolPkgError(f"node exited {proc.returncode}: {proc.stderr.strip()[:200]}")
        try:
            data = json.loads(proc.stdout or "{}")
        except ValueError as exc:
            raise ToolPkgError(f"invalid toolpkg output: {proc.stdout[:200]}") from exc
        if not data.get("ok"):
            raise ToolPkgError(str(data.get("error") or "toolpkg failed"))
        return {"toolpkg_id": pkg.pkg_id, "result": data.get("result"), "logs": data.get("logs") or []}


def list_packages() -> list[dict[str, Any]]:
    return ToolPkgRegistry().list()


def run_package(pkg_id: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    return ToolPkgRegistry().run(pkg_id, args)
