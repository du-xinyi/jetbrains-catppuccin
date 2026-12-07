"""安装、更新或恢复 IntelliJ 平台 IDE 的 Catppuccin Mocha 主题。"""

from __future__ import annotations

import argparse
import fcntl
import html
import io
import json
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import CLI_COMMAND, DATA, __version__, child_env
from .builder import ACCENTS, LOCAL_THEME, build, scheme_name
from .discovery import Profile, discover

BUILTIN = DATA / "upstream/3.6.2/Catppuccin Theme-3.6.2.jar"
WORKER_PROTOCOL = 2
# restore-theme 和 theme-only 来自旧版本的预约记录，行为分别与 restore 和 apply-accent 相同。
RESTORE_ACTIONS = ("restore", "restore-theme")
OFFICIAL_PLUGIN = "com.github.catppuccin.jetbrains"
LOCAL_PLUGIN = LOCAL_THEME + ".theme"
ISLANDS_THEME = LOCAL_THEME + ".islands"
ISLANDS_BUILD = 253
# 旧版 Blue 插件的 ID 和安装路径保持稳定，切换颜色时原地更新同一插件。
THEMES = {
    "com.github.catppuccin.mocha.jetbrains": LOCAL_THEME,
    "com.github.catppuccin.mocha.islands.jetbrains": ISLANDS_THEME,
}
SCHEME_ACCENTS = {scheme_name(accent): accent for accent in ACCENTS}
LOCAL_LAFS = {LOCAL_THEME: LOCAL_THEME, ISLANDS_THEME: ISLANDS_THEME}
for name in SCHEME_ACCENTS:
    LOCAL_LAFS[name] = LOCAL_THEME
    LOCAL_LAFS["Islands " + name] = ISLANDS_THEME

RESTORE_SCHEMES = {
    prefix + name: prefix + "Catppuccin Mocha"
    for name in SCHEME_ACCENTS for prefix in ("", "_@user_")
}


@dataclass(frozen=True)
class Setting:
    filename: str
    component: str
    tag: str
    attr: str

    def node(self, root: ET.Element) -> ET.Element | None:
        return root.find(f"./component[@name='{self.component}']/{self.tag}")


LAF = Setting("laf.xml", "LafManager", "laf", "themeId")
SCHEME = Setting("colors.scheme.xml", "EditorColorsManagerImpl", "global_color_scheme", "name")


def descriptor(jar: Path | bytes) -> ET.Element:
    source = io.BytesIO(jar) if isinstance(jar, bytes) else jar
    with zipfile.ZipFile(source) as archive:
        return ET.fromstring(archive.read("META-INF/plugin.xml"))


def find_official_jar(profile: Profile) -> tuple[Path, str] | None:
    matches = []
    for jar in (profile.plugins / "Catppuccin Theme/lib").glob("*.jar"):
        try:
            plugin = descriptor(jar)
        except KeyError:
            continue
        if plugin.findtext("id") == OFFICIAL_PLUGIN:
            matches.append((jar, plugin.findtext("version")))
    if not matches:
        return None
    if len(matches) != 1 or not matches[0][1]:
        raise ValueError(f"无法唯一识别官方主题 JAR {profile.plugins / 'Catppuccin Theme'}")
    jar, version = matches[0]
    return jar, str(version)


def theme_source(profile: Profile, profiles: list[Profile]) -> tuple[Path, str, bool]:
    installed = find_official_jar(profile)
    if installed is not None:
        return (*installed, False)
    sources = [
        installed for other in profiles if other != profile
        if (installed := find_official_jar(other)) is not None
    ]
    if sources:
        jar, version = max(sources, key=lambda source: tuple(map(int, source[1].split("."))))
        return jar, version, True
    if not BUILTIN.is_file():
        raise ValueError("未发现官方 Catppuccin Theme 和随附的构建来源")
    return BUILTIN, "3.6.2", True


def build_number(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("-", 1)[-1].split("."))


def check_compatibility(profile: Profile, artifact: bytes) -> None:
    plugin = descriptor(artifact)
    if plugin.findtext("id") != LOCAL_PLUGIN:
        raise ValueError("独立主题插件 ID 不匹配")
    node = plugin.find("idea-version")
    if node is None:
        return
    since, until = node.get("since-build"), node.get("until-build")
    actual = build_number(profile.build)
    if since and actual < build_number(since):
        raise ValueError(f"{profile.product} {profile.build} 低于主题最低 build {since}")
    if until:
        wildcard = until.endswith(".*")
        maximum = build_number(until[:-2] if wildcard else until)
        comparable = actual[:len(maximum)] if wildcard else actual
        if comparable > maximum:
            raise ValueError(f"{profile.product} {profile.build} 超过主题最高 build {until}")


def write_atomic(path: Path, data: bytes, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
        try:
            temp.write(data)
            temp.flush()
            os.fchmod(temp.fileno(), mode)
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


@contextmanager
def locked(profile: Profile) -> Iterator[None]:
    profile.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (profile.state / "operation.lock").open("ab") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def live_process(profile: Profile) -> int | None:
    try:
        pid = int((profile.config / ".lock").read_text().strip())
    except FileNotFoundError:
        return None
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return None
    try:
        executable = Path(os.readlink(f"/proc/{pid}/exe"))
    except FileNotFoundError:
        os.close(fd)
        return None
    if not executable.is_relative_to(profile.home):
        os.close(fd)
        return None
    return fd


def read_bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def xml_tree(data: bytes | None) -> ET.Element:
    if data is None:
        return ET.Element("application")
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    root = ET.fromstring(data, parser=parser)
    if root.tag != "application":
        raise ValueError("无法识别 IDE application XML")
    return root


def setting(data: bytes | None, spec: Setting) -> str | None:
    node = spec.node(xml_tree(data))
    return None if node is None else node.get(spec.attr)


def edit_setting(
    data: bytes | None, spec: Setting, value: str | None, original: dict | None = None,
) -> bytes | None:
    tree = xml_tree(data)
    path = f"./component[@name='{spec.component}']"
    comp = tree.find(path)
    node = spec.node(tree)
    old = None if node is None else node.get(spec.attr)
    if old == value:
        return data
    attr = spec.attr.encode()
    tag = spec.tag.encode()
    if data is not None and old is not None and value is not None:
        # Preserve the other settings and formatting when only a value changes.
        pattern = rb"(<" + tag + rb"(?=[\s>])[^<>]*?\s" + attr
        pattern += rb"""\s*=\s*)(["'])([^"'<>]*)\2"""
        encoded = html.escape(value, quote=True).encode()

        def replace(match: re.Match[bytes]) -> bytes:
            return match[1] + match[2] + encoded + match[2]

        updated, count = re.subn(pattern, replace, data)
        if count == 1 and setting(updated, spec) == value:
            return updated
    if data is not None and comp is not None:
        # Match the options format JetBrains writes so missing fields can round-trip exactly.
        if node is None and value is not None:
            pattern = rb'(?m)^(?P<indent>[ \t]*)<component name="' + spec.component.encode()
            pattern += rb'">(?P<eol>\r?\n)'
            line = b"<" + tag + b" " + attr + b'="' + html.escape(value).encode() + b'" />'
            updated, count = re.subn(
                pattern, lambda m: m[0] + m["indent"] + b"  " + line + m["eol"], data,
            )
            if count == 1 and setting(updated, spec) == value:
                return updated
        if value is None and original is not None and original["file"] and original["component"]:
            pattern = rb'(?m)^[ \t]*<' + tag + rb' ' + attr + rb'="[^"<>]*" />\r?\n'
            if not original["node"] and node is not None and len(node.attrib) == 1:
                updated, count = re.subn(pattern, b"", data)
                if count == 1 and setting(updated, spec) is None:
                    return updated
    if value is not None:
        if comp is None:
            comp = ET.SubElement(tree, "component", name=spec.component)
        if node is None:
            node = ET.SubElement(comp, spec.tag)
        node.set(spec.attr, value)
    else:
        node.attrib.pop(spec.attr)
        if not original["node"] and not (node.attrib or len(node) or (node.text or "").strip()):
            comp.remove(node)
        if not original["component"] and not (len(comp) or (comp.text or "").strip()):
            tree.remove(comp)
        if not original["file"] and not (tree.attrib or len(tree) or (tree.text or "").strip()):
            return None
    ET.indent(tree)
    return ET.tostring(tree, encoding="utf-8")


def describe_setting(data: bytes | None, spec: Setting) -> dict:
    root = xml_tree(data)
    node = spec.node(root)
    return {
        "file": data is not None,
        "component": root.find(f"./component[@name='{spec.component}']") is not None,
        "node": node is not None,
        "value": node.get(spec.attr) if node is not None else None,
    }


def update_previous_schemes(
    data: bytes, schemes: dict[str, str | None], *, restore: bool,
) -> bytes:
    root = xml_tree(data)
    prev = root.find("./component[@name='LafManager']/lafs-to-previous-schemes")
    if prev is None or not any(
        (restore and row.get("laf") in LOCAL_LAFS) or row.get("scheme") in schemes for row in prev
    ):
        return data

    def replace_entry(match: re.Match[bytes]) -> bytes:
        entry = ET.fromstring(match[0])
        old = entry.get("scheme")
        if (restore and entry.get("laf") in LOCAL_LAFS) or (old in schemes and schemes[old] is None):
            return b""
        if old not in schemes:
            return match[0]
        pattern = rb"""(\sscheme=(["']))""" + re.escape(old.encode()) + rb"\2"
        return re.sub(
            pattern, lambda field: field[1] + html.escape(schemes[old]).encode() + field[2], match[0],
        )

    section = rb"<lafs-to-previous-schemes>.*?</lafs-to-previous-schemes>"
    updated, count = re.subn(
        section, lambda match: re.sub(
            rb"<laf-to-scheme(?=[\s>])[^<>]*/>", replace_entry, match[0],
        ), data, flags=re.DOTALL,
    )
    if count != 1:
        raise ValueError("无法唯一定位 XML 中记录的主题配色")
    ET.fromstring(updated)
    return updated


def config_changes(profile: Profile, action: str, name: str | None) -> dict[Path, bytes | None]:
    baseline = profile.state / "original-settings.json"
    data = {
        spec: read_bytes(profile.config / "options" / spec.filename) for spec in (LAF, SCHEME)
    }
    theme = setting(data[LAF], LAF)
    scheme = setting(data[SCHEME], SCHEME)
    changes = {}
    if name is not None:
        already_managed = baseline.is_file() or theme in LOCAL_LAFS
        if already_managed and action == "apply":
            return changes
        selected = LOCAL_LAFS.get(theme) or THEMES.get(theme, ISLANDS_THEME)
        if build_number(profile.build)[0] < ISLANDS_BUILD:
            selected = LOCAL_THEME
        laf_data = data[LAF]
        if laf_data and already_managed:
            mapping = {
                old: ("_@user_" if old.startswith("_@user_") else "") + name
                for old in RESTORE_SCHEMES if old.removeprefix("_@user_") != name
            }
            laf_data = update_previous_schemes(laf_data, mapping, restore=False)
        changes[profile.config / "options" / LAF.filename] = edit_setting(laf_data, LAF, selected)
        # IDE 可能保存当前方案的可编辑副本。重复应用同一颜色时保留该副本。
        if scheme not in (name, "_@user_" + name):
            changes[profile.config / "options" / SCHEME.filename] = edit_setting(data[SCHEME], SCHEME, name)
        if not already_managed:
            recorded = {
                key: describe_setting(data[spec], spec) for key, spec in (("theme", LAF), ("scheme", SCHEME))
            }
            changes[baseline] = json.dumps(recorded, ensure_ascii=False).encode()
        return changes

    originals = json.loads(baseline.read_bytes()) if baseline.is_file() else None
    if originals is None and profile.jar.is_file():
        # 旧安装只保存了原始 XML；用户可能在安装后切换过普通和 Islands 变体。
        snapshots = sorted((profile.state / "backups").glob("*-first-install"), reverse=True)
        if snapshots and all((snapshots[0] / s.filename).is_file() for s in (LAF, SCHEME)):
            originals = {
                name: describe_setting((snapshots[0] / spec.filename).read_bytes(), spec)
                for name, spec in (("theme", LAF), ("scheme", SCHEME))
            }
    if originals is not None and isinstance(originals["theme"], str):
        # The earlier WebStorm script stored only the original values.
        originals = {
            name: {
                "file": True, "component": True, "node": value != "未设置",
                "value": None if value == "未设置" else value,
            }
            for name, value in originals.items()
        }
    schemes = dict.fromkeys(RESTORE_SCHEMES, originals["scheme"]["value"]) if originals else RESTORE_SCHEMES
    updated_laf = data[LAF]
    if updated_laf is not None:
        updated_laf = update_previous_schemes(updated_laf, schemes, restore=True)
        if theme in LOCAL_LAFS:
            if originals:
                origin = originals["theme"]
            else:
                fallback = {blue: official for official, blue in THEMES.items()}
                origin = {"value": fallback[LOCAL_LAFS[theme]]}
            updated_laf = edit_setting(updated_laf, LAF, origin["value"], origin)
    updated_scheme = data[SCHEME]
    if updated_scheme is not None and scheme in schemes:
        origin = originals["scheme"] if originals else None
        updated_scheme = edit_setting(updated_scheme, SCHEME, schemes[scheme], origin)
    for spec, updated in ((LAF, updated_laf), (SCHEME, updated_scheme)):
        if updated != data[spec]:
            changes[profile.config / "options" / spec.filename] = updated
    if originals:
        changes[baseline] = None
    return changes


def backup(profile: Profile, paths: list[Path], action: str) -> dict[Path, Path | None]:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    directory = profile.state / "backups" / f"{stamp}-{action}"
    directory.mkdir(mode=0o700, parents=True)
    files: dict[Path, Path | None] = {}
    for path in paths:
        saved = directory / path.name
        if saved.exists():
            saved = directory / f"{len(files)}-{path.name}"
        files[path] = saved if path.is_file() else None
        if files[path] is not None:
            shutil.copy2(path, saved)
    manifest = {str(path): saved.name if saved else None for path, saved in files.items()}
    (directory / "files.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(f"{profile.product} 备份位于 {directory}", flush=True)
    return files


def requested_changes(
    profile: Profile, action: str, artifact: bytes | None,
) -> dict[Path, bytes | None]:
    path = profile.jar
    restore = action in RESTORE_ACTIONS
    old_jar = read_bytes(path)
    if old_jar is not None and descriptor(old_jar).findtext("id") != LOCAL_PLUGIN:
        raise ValueError(f"目录中已有其他插件 {path}")
    changes: dict[Path, bytes | None] = {}
    if not restore and old_jar != artifact:
        changes[path] = artifact
    name = None if restore else descriptor(artifact).findtext("name")
    if action != "install-only":
        changes.update(config_changes(profile, action, name))
    if old_jar is not None and (restore or action in ("theme-only", "apply-accent")):
        # IDE 切换主题后还会保存上次的编辑器方案。只修复指向本地插件的引用。
        other = profile.config / "options/other.xml"
        data = changes[other] if other in changes else read_bytes(other)
        if data and b"Catppuccin Mocha " in data:
            properties = xml_tree(data).findtext("./component[@name='PropertyService']")
            previous = json.loads(properties).get("keyToString", {}).get("previousColorScheme") if properties else None
            colors = profile.config / "options" / SCHEME.filename
            target = setting(changes[colors] if colors in changes else read_bytes(colors), SCHEME)
            if not restore and previous in RESTORE_SCHEMES:
                target = ("_@user_" if previous.startswith("_@user_") else "") + name
            if previous in RESTORE_SCHEMES and target and previous != target:
                if target == "Catppuccin Mocha":
                    target = RESTORE_SCHEMES[previous]
                for quote in (b'"', b"&quot;"):
                    key = quote + b"previousColorScheme" + quote
                    old = quote + previous.encode() + quote
                    new = json.dumps(target, ensure_ascii=False)[1:-1]
                    replacement = new if quote == b'"' else html.escape(new, quote=True)
                    pattern = rb"(" + key + rb"\s*:\s*)" + old
                    updated, count = re.subn(pattern, lambda m: m[1] + quote + replacement.encode() + quote, data)
                    if count == 1:
                        xml_tree(updated)
                        changes[other] = updated
                        break
    if restore and old_jar is not None:
        changes[path] = None
    return {target: data for target, data in changes.items() if data != read_bytes(target)}


def commit(profile: Profile, action: str, changes: dict[Path, bytes | None]) -> None:
    if not changes:
        print(f"{profile.product} 已处于目标状态", flush=True)
        return
    previous = backup(profile, list(changes), action)
    written = []
    try:
        for path, data in changes.items():
            if data is None:
                path.unlink(missing_ok=True)
            else:
                write_atomic(path, data)
            written.append(path)
    except OSError:
        for path in reversed(written):
            saved = previous[path]
            if saved is None:
                path.unlink(missing_ok=True)
            else:
                write_atomic(path, saved.read_bytes(), stat.S_IMODE(saved.stat().st_mode))
        raise
    path = profile.jar
    if action in RESTORE_ACTIONS and path in changes:
        for directory in (path.parent, path.parent.parent):
            if not directory.is_dir() or any(directory.iterdir()):
                break
            directory.rmdir()
    print(f"{profile.product} 已执行 {action}", flush=True)


def worker_is_alive(request: dict) -> bool:
    if "pid" not in request:
        return False
    try:
        command = Path(f"/proc/{request['pid']}/cmdline").read_bytes().split(b"\0")
    except FileNotFoundError:
        return False
    return request["token"].encode() in command


def staged_path(profile: Profile, request: dict) -> Path:
    if request.get("protocol") == WORKER_PROTOCOL:
        return profile.state / f"pending-{request['token']}.jar"
    return profile.state / "pending.jar"


def clear_pending(profile: Profile, request: dict) -> None:
    (profile.state / "pending.json").unlink(missing_ok=True)
    if request:
        staged_path(profile, request).unlink(missing_ok=True)


def defer(
    profile: Profile, action: str, artifact: bytes | None,
    process: int, install_root: Path | None, previous: dict,
) -> None:
    if (
        previous.get("protocol") == WORKER_PROTOCOL
        and previous.get("action") == action
        and read_bytes(staged_path(profile, previous)) == artifact and worker_is_alive(previous)
    ):
        print(f"{profile.product} 已预约，正常退出后执行 {action}", flush=True)
        return
    token = os.urandom(16).hex()
    request = {"protocol": WORKER_PROTOCOL, "action": action, "token": token}
    staged = staged_path(profile, request)
    if artifact is not None:
        write_atomic(staged, artifact)
    command = [*CLI_COMMAND]
    if install_root is not None:
        command.extend(("--install-root", str(install_root)))
    command.extend(("--ide", profile.selector, "--worker", token, str(process), str(profile.config)))
    try:
        with (profile.state / "pending.log").open("ab") as log:
            child = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=child_env(),
                pass_fds=(process,), start_new_session=True,
            )
        request["pid"] = child.pid
        write_atomic(profile.state / "pending.json", json.dumps(request, ensure_ascii=False).encode())
    except OSError:
        staged.unlink(missing_ok=True)
        raise
    if previous:
        staged_path(profile, previous).unlink(missing_ok=True)
    print(f"{profile.product} 将在正常退出后执行 {action}。日志 {profile.state / 'pending.log'}")


def pending_request(profile: Profile) -> dict:
    path = profile.state / "pending.json"
    return json.loads(path.read_bytes()) if path.is_file() else {}


def worker(profile: Profile, token: str, process: int) -> None:
    while True:
        monitor = select.poll()
        monitor.register(process, select.POLLIN)
        monitor.poll()
        os.close(process)
        with locked(profile):
            request = pending_request(profile)
            if request.get("protocol") != WORKER_PROTOCOL or request.get("token") != token:
                return
            process = live_process(profile)
            if process is not None:
                continue
            action = request["action"]
            artifact = None if action in RESTORE_ACTIONS else staged_path(profile, request).read_bytes()
            changes = requested_changes(profile, action, artifact)
            commit(profile, action, changes)
            clear_pending(profile, request)
            return


def cancel(profile: Profile) -> None:
    """撤销等待 IDE 退出后执行的操作，已写入的文件保持不变。"""
    with locked(profile):
        request = pending_request(profile)
        if not request:
            print(f"{profile.product} 没有等待中的操作", flush=True)
            return
        # 先删除预约记录：等待进程醒来后核对不到自己的 token 就不会写入。
        clear_pending(profile, request)
        stop_worker(request)
    print(f"{profile.product} 已取消等待中的 {request.get('action')}", flush=True)


def stop_worker(request: dict) -> None:
    try:
        handle = os.pidfd_open(request["pid"])
    except (KeyError, ProcessLookupError):
        return
    try:
        # pidfd 固定指向打开时的进程，核对命令行中的 token 后再发信号，避免误杀复用了 PID 的进程。
        if worker_is_alive(request):
            signal.pidfd_send_signal(handle, signal.SIGTERM)
    except ProcessLookupError:
        pass
    finally:
        os.close(handle)


def apply(
    profile: Profile, action: str, install_root: Path | None, profiles: list[Profile],
    accent: str | None = None,
) -> None:
    with locked(profile):
        previous = pending_request(profile)
        artifact = None
        if action not in RESTORE_ACTIONS:
            if accent is None:
                # 无参数更新使用这个 IDE 已预约或已安装的颜色，首次安装沿用 Blue。
                source_jar = profile.jar
                if previous and previous.get("action") not in RESTORE_ACTIONS:
                    pending = staged_path(profile, previous)
                    if pending.is_file():
                        source_jar = pending
                        if action == "apply" and previous["action"] in ("theme-only", "apply-accent"):
                            action = "apply-accent"
                accent = "blue"
                if source_jar.is_file():
                    plugin = descriptor(source_jar)
                    if plugin.findtext("id") != LOCAL_PLUGIN:
                        raise ValueError(f"目录中已有其他插件 {source_jar}")
                    accent = SCHEME_ACCENTS[plugin.findtext("name")]
            jar, version, standalone = theme_source(profile, profiles)
            print(f"{profile.product} {profile.build} 使用 Catppuccin Theme {version} · {accent}", flush=True)
            artifact = build(jar, standalone=standalone, accent=accent)
            check_compatibility(profile, artifact)
        changes = requested_changes(profile, action, artifact)
        if not changes:
            clear_pending(profile, previous)
            print(f"{profile.product} 已处于目标状态", flush=True)
            return
        process = live_process(profile)
        if process is None:
            commit(profile, action, changes)
            clear_pending(profile, previous)
            return
        try:
            path = profile.jar
            if path in changes and changes[path] is not None and not path.exists():
                backup(profile, list(changes), "first-install")
                write_atomic(path, artifact)
                del changes[path]
            if changes:
                defer(profile, action, artifact, process, install_root, previous)
            else:
                clear_pending(profile, previous)
                print(f"{profile.product} 已安装插件，将在下次启动时加载", flush=True)
        finally:
            os.close(process)


def matches(profile: Profile, query: str) -> bool:
    return query.casefold() in {
        profile.product.casefold(), profile.selector.casefold(), profile.code.casefold(),
    }


def status(profile: Profile) -> None:
    installed = find_official_jar(profile)
    version = installed[1] if installed else "未安装"
    request = pending_request(profile)
    action = request["action"] if request else "无"
    if request and not worker_is_alive(request):
        action += "（等待进程已退出，可重新应用或取消）"
    theme = setting(read_bytes(profile.config / "options" / LAF.filename), LAF)
    scheme = setting(read_bytes(profile.config / "options" / SCHEME.filename), SCHEME)
    print(
        f"{profile.product} {profile.build} · {profile.code}/{profile.selector} · Catppuccin Theme {version}\n"
        f"  配置 {profile.config}\n"
        f"  插件 {profile.plugins}\n"
        f"  本地主题 {'已安装' if profile.jar.is_file() else '未安装'}\n"
        f"  主题 ID {theme or '未设置'}\n"
        f"  编辑器配色 {scheme or '未设置'}\n"
        f"  待执行 {action}"
    )


def main(argv: list[str] | None = None) -> int:
    """按当前安装位置发现并处理相应 IDE。"""
    parser = argparse.ArgumentParser(prog="python -m jetbrains_mocha_accent.apply", description=__doc__)
    parser.add_argument("--ide", action="append", help="按名称、配置目录标识或产品代码选择 IDE")
    parser.add_argument("--install-root", type=Path)
    parser.add_argument("--config-dir", type=Path, action="append", help="按完整配置目录选择 IDE")
    parser.add_argument("--version", action="version", version=f"jetbrains-mocha-accent {__version__}")
    parser.add_argument("--accent", choices=ACCENTS, help="Mocha 主题强调色")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--restore", action="store_const", const="restore", help="恢复原主题和配色，卸载本地插件")
    modes.add_argument("--install-only", action="store_true", help="仅安装插件")
    modes.add_argument("--status", action="store_true", help="查看主题、配色和待执行操作")
    modes.add_argument("--cancel", action="store_true", help="取消等待 IDE 退出后执行的操作")
    modes.add_argument("--worker", nargs=3, help=argparse.SUPPRESS)
    options = parser.parse_args(argv)
    try:
        profiles = list(discover(options.install_root))
        selected = [
            profile for profile in profiles
            if not options.ide or any(matches(profile, query) for query in options.ide)
        ]
        if options.config_dir:
            wanted = {path.resolve() for path in options.config_dir}
            selected = [profile for profile in selected if profile.config in wanted]
            missing = wanted.difference(profile.config for profile in selected)
            if missing:
                raise ValueError("未找到 IDE 配置目录 " + ", ".join(map(str, sorted(missing))))
        if options.worker:
            selected = [profile for profile in selected if str(profile.config) == options.worker[2]]
        if not selected or any(
            not any(matches(profile, query) for profile in selected) for query in options.ide or ()
        ):
            raise ValueError("未找到相应的 IntelliJ 平台桌面 IDE")
        failed = False
        for profile in selected:
            try:
                if options.status:
                    status(profile)
                elif options.cancel:
                    cancel(profile)
                elif options.worker:
                    token, fd, _ = options.worker
                    worker(profile, token, int(fd))
                else:
                    action = options.restore or ("install-only" if options.install_only else "apply")
                    if action == "apply" and options.accent:
                        action = "apply-accent"
                    apply(profile, action, options.install_root, profiles, options.accent)
            except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile, KeyError) as error:
                print(f"{profile.product} {error}", file=sys.stderr)
                failed = True
        return int(failed)
    except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
