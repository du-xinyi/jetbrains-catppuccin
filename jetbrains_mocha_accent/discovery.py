"""定位已启动过的 Linux IntelliJ 平台桌面 IDE 及其实际用户目录。"""
from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Profile:
    product: str
    build: str
    home: Path
    config: Path
    plugins: Path
    state: Path
    code: str
    selector: str

    @property
    def jar(self) -> Path:
        return self.plugins / "catppuccin-mocha-blue/lib/theme.jar"


def _logged_directories(cache: Path) -> dict[tuple[str, Path], dict[str, Path]]:
    result = {}
    for folder in cache.glob("*/log"):
        for name in ("idea.log", "idea.log.1"):
            log = folder / name
            if not log.is_file():
                continue
            paths = {}
            with log.open("rb") as stream:
                for line in stream:
                    if not line.startswith(b"    idea."):
                        continue
                    key, _, value = line.strip().partition(b"=")
                    if key == b"idea.home.path":
                        paths = {}
                    if key in (b"idea.home.path", b"idea.config.path", b"idea.plugins.path"):
                        # 启动日志会为尚不存在的目录追加异常说明。
                        paths[key.split(b".")[1].decode()] = Path(
                            os.fsdecode(value.split(b" -> ", 1)[0])
                        )
            if "home" in paths:
                result[(folder.parent.name, paths["home"].resolve())] = paths
                break
    return result


def discover(install_root: Path | None = None) -> Iterator[Profile]:
    """结合安装元数据和启动日志发现 profile；显式路径限定安装搜索范围。"""
    home = Path.home()
    config_root = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "JetBrains"
    data_root = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share") / "JetBrains"
    cache_root = Path(os.environ.get("XDG_CACHE_HOME") or home / ".cache") / "JetBrains"
    state_root = Path(os.environ.get("XDG_STATE_HOME") or home / ".local/state")
    logged = _logged_directories(cache_root)
    if install_root is None:
        candidates = {ide / "product-info.json" for _, ide in logged}
        roots = [Path("/opt/jetbrains"), Path("/opt"), data_root / "Toolbox/apps"]
        candidates.update(Path("/snap").glob("*/current/product-info.json"))
        candidates.update((data_root / "Toolbox/apps").glob("*/ch-*/*/product-info.json"))
    else:
        roots = [install_root.expanduser()]
        candidates = set()
    for root in roots:
        candidates.add(root / "product-info.json")
        candidates.update(root.glob("*/product-info.json"))

    seen = set()
    for metadata in sorted({p.resolve() for p in candidates if p.is_file()}):
        info = json.loads(metadata.read_bytes())
        if not info.get("productVendor", "JetBrains").startswith("JetBrains"):
            continue
        launches = [entry for entry in info.get("launch", []) if entry.get("os") == "Linux"]
        if not launches or info.get("productCode") in ("GW", "JBC", "RDCT"):
            continue
        if ("com.intellij.modules.platform" not in info.get("modules", [])
                and not any(launch.get("mainClass") == "com.intellij.idea.Main" for launch in launches)
                and not (metadata.parent / "lib/platform-impl.jar").is_file()
                and not (metadata.parent / "lib/app.jar").is_file()):
            continue
        selector = info.get("dataDirectoryName")
        if not selector:
            continue
        paths = logged.get((selector, metadata.parent), {})
        config = paths.get("config", config_root / selector).resolve()
        if not (config / "options").is_dir() or config in seen:
            continue
        seen.add(config)
        yield Profile(
            product=info["name"], build=info["buildNumber"], code=info["productCode"],
            home=metadata.parent, config=config, plugins=paths.get("plugins", data_root / selector),
            state=state_root / "catppuccin-mocha-blue" / selector, selector=selector,
        )
