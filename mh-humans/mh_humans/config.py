"""Load configs/*.yaml into one dict {file stem: content} (with --set dotted overrides)."""

from pathlib import Path

import yaml

from .paths import CONFIG_DIR


class ConfigError(RuntimeError):
    pass


def load_config(config_dir=None, overrides=None) -> dict:
    d = Path(config_dir) if config_dir else CONFIG_DIR
    if not d.is_dir():
        raise ConfigError(f"config directory not found: {d}")
    cfg = {p.stem: (yaml.safe_load(p.read_text()) or {}) for p in sorted(d.glob("*.yaml"))}
    for item in overrides or []:
        key, _, value = item.partition("=")
        node = cfg
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = yaml.safe_load(value)
    for required in ("unreal", "wardrobe", "export", "metahuman", "population", "appearance", "clothing"):
        if required not in cfg:
            raise ConfigError(f"missing configs/{required}.yaml")
    return cfg
