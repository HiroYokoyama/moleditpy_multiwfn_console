"""Multiwfn Console: a front end for a Multiwfn that the user has installed.

Multiwfn itself is not part of this plugin.  Its menus are read from the
installed program, so no option numbers are stored here.
"""

import json
import logging
import os
import shutil

PLUGIN_NAME = "Multiwfn Console"
PLUGIN_VERSION = "0.1.3"
PLUGIN_AUTHOR = "HiroYokoyama"
PLUGIN_DESCRIPTION = (
    "Browse the menus of your installed Multiwfn as a tree, run it in a console, "
    "save the steps as recipes and open the output files in MoleditPy."
)
PLUGIN_CATEGORY = "Analysis"
PLUGIN_TAGS = ["Analysis"]
PLUGIN_DEPENDENCIES = []
PLUGIN_OPTIONAL_DEPENDENCIES = []
PLUGIN_SUPPORTED_MOLEDITPY_VERSION = ">=5.0.0, <6.0.0"
PLUGIN_LICENSE = "LGPL-3.0-or-later"

# The Plugin Installer keeps only this file name when it updates the plugin.
SETTINGS_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "settings.json"
)
WINDOW_ID = "multiwfn_console_dialog"
BUILTIN_EXTENSIONS = (".xyz", ".mol", ".sdf")


def load_settings(path=None):
    """Read the settings; raises OSError when the file exists but cannot be read.

    A damaged file is set aside, never overwritten: it may hold recipes.
    """
    path = path or SETTINGS_FILE
    try:
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        logging.warning("%s: the settings are damaged: %s", PLUGIN_NAME, exc)
        os.replace(path, _spare_name(path))
        return {}
    if isinstance(data, dict) and isinstance(data.get("recipes", {}), dict):
        return data
    shutil.copyfile(path, _spare_name(path))
    if not isinstance(data, dict):
        return {}
    return {**data, "recipes": {}}


def _spare_name(path):
    name, number = f"{path}.bad", 2
    while os.path.exists(name):
        name, number = f"{path}.bad{number}", number + 1
    return name


def update_settings(options, recipe_changes=None, path=None):
    """Save options and the given recipes, and return all settings.

    The file is read again first, because another MoleditPy may have saved
    recipes meanwhile.  A recipe changed to None is deleted.
    """
    path = path or SETTINGS_FILE
    settings = load_settings(path)
    settings.update(options)
    recipes = settings.setdefault("recipes", {})
    for name, steps in (recipe_changes or {}).items():
        if steps is None:
            recipes.pop(name, None)
        else:
            recipes[name] = steps
    # Through a temporary file, so that recipes survive a failed write.
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(settings, handle, indent=2, ensure_ascii=False)
    os.replace(temporary, path)
    return settings


def can_open(main_window, path):
    extension = os.path.splitext(path)[1].lower()
    openers = (
        getattr(getattr(main_window, "plugin_manager", None), "file_openers", None)
        or {}
    )
    return extension in openers or extension in BUILTIN_EXTENSIONS


def open_in_app(main_window, path):
    """Open a file as MoleditPy would, through the opener plugins and then its own loaders."""
    main_window.init_manager.load_command_line_file(path)


def initialize(context):
    def show_dialog():
        from .main_dialog import MultiwfnDialog

        existing = context.get_window(WINDOW_ID)
        if existing is not None:
            try:
                existing.show()
                existing.use_current_file()
                existing.raise_()
                existing.activateWindow()
                return
            except RuntimeError:
                pass  # the window was already destroyed
        try:
            settings = load_settings()
        except OSError as exc:
            logging.warning("%s: could not read the settings: %s", PLUGIN_NAME, exc)
            settings = {}
        main_window = context.get_main_window()
        dialog = MultiwfnDialog(
            parent=main_window,
            settings=settings,
            save_settings=update_settings,
            can_open=lambda path: can_open(main_window, path),
            open_file=lambda path: open_in_app(main_window, path),
            current_file=context.get_current_file,
            versions=(
                f"{PLUGIN_NAME}: {PLUGIN_VERSION}",
                # Added to the plugin API in MoleditPy 5.2.0.
                f"MoleditPy: {getattr(context, 'moleditpy_version', 'before 5.2')}",
            ),
        )
        context.register_window(WINDOW_ID, dialog)
        dialog.show()

    context.add_analysis_tool("Multiwfn Console...", show_dialog)
