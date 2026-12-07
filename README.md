# jetbrains-catppuccin

[English](README.en.md) · 简体中文

为 Linux 上的 IntelliJ 平台 IDE（IntelliJ IDEA、PyCharm、CLion、WebStorm、GoLand 等）选择 [Catppuccin](https://catppuccin.com) 的配色（Latte、Frappé、Macchiato、Mocha）和 14 种强调色。工具从官方 Catppuccin JetBrains 主题的同版本模板生成本地主题插件，只改变强调色，其余颜色与官方一致。不同 IDE 可以使用不同的配色和强调色。

## 要求

- Linux x86-64
- IDE 至少启动过一次
- 打包好的可执行文件不需要安装 Python，但要求 glibc 不低于打包机器的版本
- 从源码运行或打包需要 Python 3.10 及以上和 Tkinter（Debian/Ubuntu：`sudo apt install python3-tk`；Fedora：`sudo dnf install python3-tkinter`）；打包还需要 venv 模块（Debian/Ubuntu：`sudo apt install python3-venv`），并能联网下载 PyInstaller

## 打包

```bash
./build.sh
```

脚本在项目目录的 `.venv` 中安装 PyInstaller，生成单个可执行文件 `dist/jetbrains-catppuccin`。其中包含 Python 运行时、Tk、Whiskers 和官方主题模板，可以复制到任意位置运行。`./build.sh --clean` 删除虚拟环境和打包产物。

## 使用

### 桌面界面

```bash
./dist/jetbrains-catppuccin
```

从源码运行：`python3 main.py`。两种方式都接受 `--install-root`。

左侧列出发现的 IDE，右上角是当前的配色和强调色，空心圆表示未使用本地 Catppuccin 主题；有等待 IDE 退出后执行的操作时，卡片上会标出。点击卡片选择目标，在右侧选择配色和强调色后点击“应用”，下方的示意图会按所选配色显示。“恢复原主题”会卸载本地主题并恢复原来的界面主题和编辑器配色。选中的 IDE 有等待中的操作时，会出现“取消等待”。

快捷键：Ctrl+Enter 应用，Ctrl+A 全选或清空，F5 刷新。

### 命令行

在项目目录中运行：

```bash
python3 -m jetbrains_catppuccin.apply --status
python3 -m jetbrains_catppuccin.apply --flavor latte --accent peach --ide CLion --ide PyCharm
python3 -m jetbrains_catppuccin.apply --flavor frappe
python3 -m jetbrains_catppuccin.apply
```

- `--flavor` 可选 `latte`、`frappe`、`macchiato`、`mocha`；`--accent` 可选 14 种强调色。只指定其中一项时，另一项沿用 IDE 当前的选择。
- 不带参数时更新所有发现的 IDE，沿用各自的配色和强调色。首次安装使用官方默认的 Mocha Mauve。新装的 IDE 首次启动后再运行一次即可。
- `--ide` 按产品名、配置目录名（如 `PyCharm2026.3`）或产品代码（如 `PY`）选择，可重复。
- `--install-root` 指定自定义安装位置的 IDE 目录，或包含多个 IDE 的父目录。
- `--status` 查看每个 IDE 的配置位置、主题和待执行操作。
- `--cancel` 取消等待 IDE 退出后执行的操作。

## 运行中的 IDE

IDE 会在退出时覆盖配置文件。对运行中的 IDE，工具先安装插件，再启动一个后台进程，等 IDE 正常退出后写入主题设置，下次启动生效。等待日志在状态目录的 `pending.log`。如果注销或关机中断了等待进程，重新应用一次即可。

改主意时可以在界面中点击“取消等待”，或运行 `python3 -m jetbrains_catppuccin.apply --cancel`。取消只撤销还没写入的设置；首次安装时已放进插件目录的插件会保留，需要移除时执行恢复。

## 恢复与卸载

在桌面界面中点击“恢复原主题”，或运行：

```bash
python3 -m jetbrains_catppuccin.apply --restore
python3 -m jetbrains_catppuccin.apply --restore --ide WebStorm
```

恢复会卸载本地主题插件，并恢复安装前的界面主题和编辑器配色。每次修改前的备份和记录保存在 `${XDG_STATE_HOME:-~/.local/state}/jetbrains-catppuccin/<配置目录名>/`。删除本工具不会改动 IDE，如需恢复主题，请先执行恢复。

本地插件安装在 IDE 插件目录下的 `catppuccin-local`，插件 ID 为 `local.catppuccin.theme`。换色时在原位置更新，这些名称不随配色和强调色变化。

## 工作原理

1. 结合 IDE 的 `product-info.json` 和启动日志，找到各版本实际使用的配置目录和插件目录。
2. 优先使用 IDE 已安装的官方 Catppuccin Theme 插件作为来源；没有时使用其他 IDE 中的版本，或随附的 3.6.2。
3. 用随附的 [Whiskers](https://github.com/catppuccin/whiskers) v2.10.0 从同版本官方模板分别渲染所选配色的默认结果和所选强调色。确认默认结果与官方插件完全一致、色板与内置色板一致、强调色只影响预期的项目后，打包为本地插件。随附版本以外的模板从 GitHub 下载。
4. 修改 `laf.xml` 和 `colors.scheme.xml` 前先备份，再原子写入。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。随附的第三方组件：

- Catppuccin JetBrains 主题模板及插件 3.6.2，MIT，见 [catppuccin-jetbrains.txt](jetbrains_catppuccin/data/licenses/catppuccin-jetbrains.txt)
- Whiskers v2.10.0 Linux x86-64 可执行文件，MIT，见 [whiskers.txt](jetbrains_catppuccin/data/licenses/whiskers.txt)

打包好的可执行文件还包含 Python 运行时（PSF 许可证）、Tcl/Tk（BSD 风格许可证）和 PyInstaller 引导程序（GPL，附带允许分发打包程序的例外条款），分发时适用各自的许可证。

本项目不是 Catppuccin 或 JetBrains 的官方项目。
