import json
import os
import pickle
import tkinter.messagebox as message_box
import tkinter.filedialog as file_dialog
import pathlib

from env import DIR
from log import logger

CONFIG_PATH = os.path.join(DIR, "config.json")
OLD_CONFIG_PATH = os.path.join(DIR, "config.pickle")

# name -> type; anything else in the file is ignored
CONFIG_FIELDS = {
    "game_data_path": str,
    "archive_path": str,
    "recent_files": list,
    "theme": str,
    "ui_scale": float,
    "rowheight_scale": float,
    "rad_tools_path": str,
    "wwise_path": str,
    "workspace_paths": set,
    "use_wwise": bool,
    "match_volume": bool,
    "last_mod": dict,
    "view": str,
}

class Config:

    def __init__(self,
                 game_data_path: str,
                 recent_files: list[str] | None = None,
                 theme: str = "super_earth",
                 ui_scale: float = 1.0,
                 rowheight_scale: float = 1.0,
                 rad_tools_path: str = "",
                 wwise_path: str = "",
                 workspace_paths: set[str] | None = None):
        self.game_data_path = game_data_path
        self.rad_tools_path = rad_tools_path
        self.wwise_path = wwise_path
        self.recent_files = [] if recent_files is None else recent_files
        self.theme = theme
        self.ui_scale = ui_scale
        self.rowheight_scale = rowheight_scale
        self.workspace_paths = set() if workspace_paths is None else workspace_paths
        self.use_wwise = False
        self.match_volume = False
        self.archive_path = "" # folder with old versions of the game
        self.view = "EventView" # how the sounds are listed
        self.last_mod: dict = {} # name, description and icon of the last export

    """
    @return (int): A status code to tell whether there are new workspace being 
    added
    """
    def add_new_workspace(self, workspace_path : str = "") -> int:
        if not os.path.exists(workspace_path):
            return 1
        if workspace_path in self.workspace_paths:
            return 1
        self.workspace_paths.add(workspace_path)
        return 0 

    def to_dict(self) -> dict:
        data = {name: getattr(self, name) for name in CONFIG_FIELDS}
        data["workspace_paths"] = sorted(self.workspace_paths)
        return data

    def save_config(self, config_path: str = CONFIG_PATH):
        """
        Write to a temporary file first, so a crash can't leave half a config
        """
        temp_path = f"{config_path}.tmp"
        try:
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(self.to_dict(), f, indent=4)
            os.replace(temp_path, config_path)
        except Exception as e:
            logger.error(f"Error occurred when saving the configuration: {e}")

    def get_workspace_paths(self) -> set[str]:
        # Validate and update all workspace paths to ensure they exists
        self.workspace_paths = set([p for p in self.workspace_paths 
                                    if os.path.exists(p)])
        return self.workspace_paths

    def get(self, attr: str, default=None):
        return getattr(self, attr, default)

class ConfigUnpickler(pickle.Unpickler):
    """
    Older versions stored the configuration as a pickle, which can run any code
    when it is loaded. Only allow the two types such a file really contains.
    """

    def find_class(self, module, name):
        if name == "Config" and module in ("config", "__main__"):
            return Config
        if (module, name) == ("builtins", "set"):
            return set
        raise pickle.UnpicklingError(f"Unexpected type in configuration: {module}.{name}")

def _from_dict(data: dict) -> Config:
    config = Config("")
    for name, field_type in CONFIG_FIELDS.items():
        if name not in data:
            continue
        try:
            setattr(config, name, field_type(data[name]))
        except (TypeError, ValueError):
            logger.warning(f"Ignoring invalid value for setting {name}")
    return config

def _read_config(config_path: str, old_config_path: str) -> Config | None:
    try:
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                return _from_dict(json.load(f))
        if os.path.exists(old_config_path):
            with open(old_config_path, "rb") as f:
                old_config = vars(ConfigUnpickler(f).load())
                if old_config.get("theme") == "dark_mode": # was the default, so start with the new one
                    del old_config["theme"]
                return _from_dict(old_config)
    except Exception as e:
        logger.error(f"Unable to read the configuration, starting with a new one: {e}")
    return None

def load_config(config_path: str = CONFIG_PATH, old_config_path: str = OLD_CONFIG_PATH) -> Config:
    config = _read_config(config_path, old_config_path)
    if config is None:
        config = Config("")

    if not os.path.exists(config.game_data_path):
        config.game_data_path = select_game_data_path() or ""

    config.get_workspace_paths()
    config.recent_files = [file for file in config.recent_files if os.path.exists(file)]
    config.save_config(config_path)
    return config

def find_game_data_path(selected_path: str) -> str | None:
    """
    Accept any folder in or above the game's folder, as far up as steamapps
    """
    path = pathlib.Path(selected_path)
    candidates = [path, *path.parents][:4]
    candidates += [path / "Helldivers 2", path / "common" / "Helldivers 2", path / "steamapps" / "common" / "Helldivers 2"]
    for candidate in candidates:
        data = candidate if candidate.name.lower() == "data" else candidate / "data"
        if data.parent.name.lower() == "helldivers 2" and data.is_dir():
            return str(data)
    return None

def select_game_data_path(parent=None) -> str:
    """
    @return (str): The selected path; empty if the user cancelled
    """
    options = {} if parent is None else {"parent": parent}
    while True:
        selected_path = file_dialog.askdirectory(
            mustexist=True,
            title="Locate game data directory for Helldivers 2",
            **options
        )
        if not selected_path:
            return ""
        game_data_path = find_game_data_path(selected_path)
        if game_data_path is not None:
            return game_data_path
        response = message_box.askyesnocancel(
            title="Unexpected folder location",
            message=f"{selected_path} does not appear to be the default install location for Helldivers 2. "
                     "Would you like to use this as your game data folder?",
            **options
        )
        if response is None:
            return ""
        if response:
            return selected_path
