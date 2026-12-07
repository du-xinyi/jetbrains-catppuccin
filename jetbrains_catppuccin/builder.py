"""从同版本官方模板生成指定配色和强调色的 Catppuccin 插件。"""
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import CACHE, DATA
from .palette import ACCENT_NAMES, FLAVORS

WHISKERS_SHA256 = "75a1d3e208e8691fb78a8f0c281e411cb6fb6a6b82a14266b3cdb725c2289aa9"
UPSTREAM = "com.github.catppuccin.jetbrains"
LOCAL_THEME = "local.catppuccin"
PREFIX = "local-catppuccin"
DEFAULT_FLAVOR = "mocha"
DEFAULT_ACCENT = "mauve"


def scheme_name(flavor: str, accent: str) -> str:
    """返回本地编辑器配色的显示名称，例如 Catppuccin Frappé Peach。"""
    return f"Catppuccin {FLAVORS[flavor].name} {accent.title()}"


def source(version: str, name: str) -> bytes:
    bundled = DATA / "upstream" / version / name
    if bundled.is_file():
        return bundled.read_bytes()
    url = f"https://raw.githubusercontent.com/catppuccin/jetbrains/v{version}/{name}"
    with urllib.request.urlopen(url, timeout=25) as response:
        return response.read()


def whiskers() -> Path:
    """校验随附的 Whiskers；安装过程丢失执行权限时，复制到缓存目录再执行。"""
    if sys.platform != "linux" or platform.machine() not in ("x86_64", "AMD64"):
        raise ValueError("随附的 Whiskers 只支持 Linux x86-64")
    bundled = DATA / "whiskers"
    data = bundled.read_bytes()
    if hashlib.sha256(data).hexdigest() != WHISKERS_SHA256:
        raise ValueError("Whiskers v2.10.0 的 SHA-256 不匹配")
    if os.access(bundled, os.X_OK):
        return bundled
    target = CACHE / f"whiskers-{WHISKERS_SHA256[:16]}"
    if not target.is_file() or target.read_bytes() != data or not os.access(target, os.X_OK):
        CACHE.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(target.name + ".tmp")
        staged.write_bytes(data)
        staged.chmod(0o755)
        staged.replace(target)
    return target


def render(tool: Path, work: Path, flavor: str, accent: str | None = None) -> dict[str, bytes]:
    output = work / "src/main/resources/themes"
    for template in ("ui.theme.tera", "editor.tera"):
        command = [str(tool), "--flavor", flavor]
        if accent is not None:
            command.extend(["--overrides", json.dumps({"accent": accent})])
        subprocess.run([*command, template], cwd=work, check=True, stdout=subprocess.DEVNULL)
    return {file.name: file.read_bytes() for file in output.iterdir()}


def scheme_xml(original: bytes, rendered: bytes, flavor: str, accent: str) -> bytes:
    before = ET.fromstring(original)
    after = ET.fromstring(rendered)
    # 只允许强调色影响 Git Blame 年龄梯度和选中的编辑器标签。
    for i in range(1, 6):
        key = f"colors/option[@name='VCS_ANNOTATIONS_COLOR_{i}']"
        old, new = before.find(key), after.find(key)
        if old is None or new is None:
            raise ValueError(f"编辑器方案缺少 {key}")
        old.set("value", new.attrib["value"])
    mauve = FLAVORS[flavor].colors["mauve"][1:]
    color = FLAVORS[flavor].colors[accent][1:]
    # 旧模板把这三项绑定到 Mauve，新模板可以直接使用选中的强调色。
    for key in (
        "colors/option[@name='TAB_UNDERLINE']",
        "attributes/option[@name='TAB_SELECTED']/value/option[@name='FOREGROUND']",
        "attributes/option[@name='TAB_SELECTED_INACTIVE']/value/option[@name='FOREGROUND']",
    ):
        old, new = before.find(key), after.find(key)
        if old is None or new is None or new.get("value", "").lower() not in (mauve, color):
            raise ValueError(f"编辑器标签的定义已改变，请检查 {key}")
        old.set("value", color)
        new.set("value", color)
    if ET.tostring(before) != ET.tostring(after):
        raise ValueError("官方编辑器 accent 影响范围已改变，请审查新版本")
    after.set("name", scheme_name(flavor, accent))
    return ET.tostring(after, encoding="utf-8")


def build(
    source_jar: Path, *, standalone: bool = False, flavor: str = DEFAULT_FLAVOR, accent: str = DEFAULT_ACCENT,
) -> bytes:
    """复现官方默认主题，返回采用指定配色和强调色的主题 JAR。"""
    if flavor not in FLAVORS:
        raise ValueError(f"不支持的配色：{flavor}")
    if accent not in ACCENT_NAMES:
        raise ValueError(f"不支持的强调色：{accent}")
    palette = FLAVORS[flavor]
    name = scheme_name(flavor, accent)
    tool = whiskers()
    with ZipFile(source_jar) as jar, tempfile.TemporaryDirectory() as tmp:
        if jar.testzip() is not None:
            raise ValueError(f"官方 JAR 的 CRC 错误：{source_jar}")
        descriptor = ET.fromstring(jar.read("META-INF/plugin.xml"))
        version = descriptor.findtext("version", "")
        if descriptor.findtext("id") != UPSTREAM or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
            raise ValueError("无法识别官方插件 ID 或版本")
        work = Path(tmp)
        for template in ("ui.theme.tera", "editor.tera"):
            (work / template).write_bytes(source(version, "templates/" + template))
        default = render(tool, work, flavor)
        recolored = render(tool, work, flavor, accent)
        resources = {"META-INF/LICENSE": source(version, "LICENSE")}
        plugin = ET.Element("idea-plugin")
        for tag, value in (("id", LOCAL_THEME + ".theme"), ("name", name),
                           ("version", version + ".1"), ("vendor", "Local"),
                           ("description", f"Catppuccin {palette.name} with a {accent} UI accent."),
                           ("depends", "com.intellij.modules.platform")):
            ET.SubElement(plugin, tag).text = value
        if not standalone:
            ET.SubElement(plugin, "depends").text = UPSTREAM
        compatibility = descriptor.find("idea-version")
        if compatibility is not None:
            plugin.append(compatibility)
        extensions = ET.SubElement(plugin, "extensions", defaultExtensionNs="com.intellij")
        for suffix in ("", ".islands"):
            provider = descriptor.find(
                f"extensions/themeProvider[@id='com.github.catppuccin.{flavor}{suffix}.jetbrains']"
            )
            if provider is None:
                raise ValueError(f"缺少官方 {palette.name}{suffix} 主题注册")
            original_path = provider.attrib["path"].lstrip("/")
            filename = Path(original_path).name
            original = json.loads(jar.read(original_path))
            if original != json.loads(default[filename]):
                raise ValueError(f"{filename} 与同版本默认模板生成结果不同")
            theme = json.loads(recolored[filename])
            colors = theme["colors"]
            if any(colors.get(key) != value for key, value in palette.colors.items()) \
                    or colors["accentColor"] != palette.colors[accent]:
                raise ValueError(f"官方 {palette.name} 色板或 accent 参数已改变")
            editor_path = original["editorScheme"].lstrip("/")
            editor_file = Path(editor_path).name
            editor = jar.read(editor_path)
            if ET.tostring(ET.fromstring(editor)) != ET.tostring(ET.fromstring(default[editor_file])):
                raise ValueError(f"{editor_path} 与同版本默认模板生成结果不同")
            scheme_path = f"{PREFIX}/scheme.xml"
            generated = scheme_xml(editor, recolored[editor_file], flavor, accent)
            if scheme_path in resources and generated != resources[scheme_path]:
                raise ValueError("两种变体使用了不同编辑器配色，请审查新版本")
            resources[scheme_path] = generated
            theme["name"] = f"{original['name']} {accent.title()}"
            theme["editorScheme"] = "/" + scheme_path
            path = f"{PREFIX}/{filename}"
            resources[path] = json.dumps(theme, ensure_ascii=False, indent=2).encode()
            ET.SubElement(extensions, "themeProvider", {
                **provider.attrib, "id": LOCAL_THEME + suffix, "path": "/" + path
            })
        ET.SubElement(extensions, "bundledColorScheme", id=LOCAL_THEME + ".editor", path=f"/{PREFIX}/scheme")
        resources["META-INF/plugin.xml"] = ET.tostring(plugin, encoding="utf-8")
    output = io.BytesIO()
    with ZipFile(output, "w") as target:
        for path, data in sorted(resources.items()):
            target.writestr(ZipInfo(path), data, compress_type=ZIP_DEFLATED)
    with ZipFile(output) as result:
        if result.testzip() is not None:
            raise ValueError("生成 JAR 的 CRC 错误")
        metadata = ET.fromstring(result.read("META-INF/plugin.xml"))
        for entry in metadata.findall("extensions/themeProvider"):
            theme = json.loads(result.read(entry.attrib["path"].lstrip("/")))
            if ET.fromstring(result.read(theme["editorScheme"].lstrip("/"))).get("name") != name:
                raise ValueError(f"主题没有关联到 {name} 编辑器方案")
        for entry in metadata.findall("extensions/bundledColorScheme"):
            ET.fromstring(result.read(entry.attrib["path"].lstrip("/") + ".xml"))
    return output.getvalue()
