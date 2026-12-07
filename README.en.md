# jetbrains-catppuccin

English · [简体中文](README.md)

Choose a [Catppuccin](https://catppuccin.com) flavor (Latte, Frappé, Macchiato, or Mocha) and one of 14 accent colors for each JetBrains IDE on Linux. For example, you can give CLion Latte with a Peach accent and keep PyCharm on Mocha Blue. The tool builds a local theme plugin from the matching official Catppuccin templates and changes only the accent, so the rest of each flavor matches the official theme. It works with IntelliJ IDEA, PyCharm, CLion, WebStorm, GoLand, and other IntelliJ Platform IDEs.

## Requirements

- Use Linux x86-64 and launch each IDE at least once so it creates its configuration directory.
- To run the desktop app from source or build the executable, install Python 3.10 or later and Tkinter. On Debian or Ubuntu, run `sudo apt install python3-tk`. On Fedora, run `sudo dnf install python3-tkinter`.
- Building also requires the Python `venv` module (`sudo apt install python3-venv` on Debian or Ubuntu) and network access to download PyInstaller.

## Run the desktop app

From the project directory, run:

```bash
python3 main.py
```

Select one or more IDEs on the left, choose a flavor and an accent on the right, then click **应用** (Apply). The preview below the pickers uses the selected flavor. Each IDE card shows its current flavor and accent. An empty dot means the local Catppuccin theme is inactive. The card also shows whether an operation is waiting for the IDE to exit.

Press **Ctrl+Enter** to apply, **Ctrl+A** to select all IDEs or clear the selection, and **F5** to refresh. If your IDE is installed in a custom location, pass `--install-root` with the path to the IDE or a parent directory containing multiple installations.

## Build a standalone executable

```bash
./build.sh
./dist/jetbrains-catppuccin
```

The build script installs PyInstaller in the project's `.venv` and produces a single executable with the Python runtime, Tk, Whiskers, and the theme templates. You can copy it to another Linux x86-64 machine with a glibc version at least as recent as the build machine's. The executable also accepts `--install-root`. To remove the build environment and the generated executable, run `./build.sh --clean`.

## Use the command line

Run these commands from the project directory. To see which IDEs the tool found, their configuration paths, current themes, and pending operations, run:

```bash
python3 -m jetbrains_catppuccin.apply --status
```

To apply Latte with a Peach accent to CLion and PyCharm, specify each target with `--ide`:

```bash
python3 -m jetbrains_catppuccin.apply --flavor latte --accent peach --ide CLion --ide PyCharm
```

`--flavor` accepts `latte`, `frappe`, `macchiato`, or `mocha`. `--accent` accepts any of the 14 Catppuccin accents. If you pass only one of them, each IDE keeps its current value for the other. `--ide` accepts a product name, a configuration directory name such as `PyCharm2026.3`, or a product code such as `PY`. The CLI also accepts `--install-root` for custom installation paths.

To update all discovered IDEs, run `python3 -m jetbrains_catppuccin.apply` without arguments. Each IDE keeps its flavor and accent. First-time installations use the official default, Mocha with a Mauve accent. After installing another IDE, launch it once and run the command again.

## When an IDE is running

JetBrains IDEs write their settings on exit. On first installation, the tool can place the plugin in the running IDE's plugin directory immediately. A background process waits for the IDE to exit before applying pending changes. The theme takes effect on the next launch. The worker writes to `pending.log` in the IDE's state directory. If logout or shutdown interrupts it, apply the theme again.

To cancel a pending operation, select the IDE and click **取消等待** (Cancel pending operation), or run:

```bash
python3 -m jetbrains_catppuccin.apply --cancel --ide CLion
```

Cancellation discards the pending changes. If the first installation already placed the plugin in the IDE's plugin directory, use the restore command to remove it.

## Restore the original theme

Click **恢复原主题** (Restore original theme), or run:

```bash
python3 -m jetbrains_catppuccin.apply --restore --ide WebStorm
```

Restore removes the local plugin and reinstates the UI theme and editor color scheme that were active before installation. Omit `--ide WebStorm` to restore all discovered IDEs. If you plan to delete this tool and want your previous theme back, run restore first.

Backups and change records are stored under `${XDG_STATE_HOME:-~/.local/state}/jetbrains-catppuccin/<config-directory-name>/`. The plugin uses the directory `catppuccin-local` under the IDE's plugin directory and the ID `local.catppuccin.theme` for every flavor and accent, so changing colors updates the same plugin.

## How it works

1. The tool reads each IDE's `product-info.json` and startup logs to locate its configuration and plugin directories.
2. It uses the official Catppuccin Theme plugin installed in the target IDE when available, then checks other discovered IDEs, and finally falls back to the bundled version (3.6.2).
3. It uses Whiskers v2.10.0 to render the selected flavor from the matching templates twice: once with the default accent and once with the requested accent. Before packaging the local plugin, it checks that the default output matches the official theme, that the palette matches the built-in palette, and that the accent changes only the expected entries. It downloads templates from GitHub when the source plugin uses a different version.
4. It backs up `laf.xml` and `colors.scheme.xml` before writing changes to each file atomically.

## License

This independent project is distributed under the [MIT License](LICENSE). Bundled third-party components carry their own licenses.

- Catppuccin JetBrains theme templates and plugin 3.6.2 — [MIT License](jetbrains_catppuccin/data/licenses/catppuccin-jetbrains.txt)
- Whiskers v2.10.0 for Linux x86-64 — [MIT License](jetbrains_catppuccin/data/licenses/whiskers.txt)

The standalone executable also includes the Python runtime (PSF License), Tcl/Tk (BSD-style licenses), and the PyInstaller bootloader (GPL with an exception permitting distribution of bundled applications). Their respective licenses apply when redistributing the executable.
