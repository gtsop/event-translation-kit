"""Hardware driver discovery, persistent profile storage, and model selection."""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Literal, Mapping, Optional, Type, overload

from .base import (
    CATEGORIES,
    CATEGORY_LABELS,
    HardwareCategory,
    HardwareDriver,
    LaptopDriver,
    RouterDriver,
    SwitchDriver,
    WapDriver,
    read_kv_file,
    update_kv_file,
)

CATEGORY_BASE_CLASSES: Dict[HardwareCategory, Type[HardwareDriver]] = {
    "laptop": LaptopDriver,
    "router": RouterDriver,
    "wap": WapDriver,
    "switch": SwitchDriver,
}

STATE_KEYS: Dict[HardwareCategory, str] = {
    "laptop": "LAPTOP_MODEL",
    "router": "ROUTER_MODEL",
    "wap": "WAP_MODEL",
    "switch": "SWITCH_MODEL",
}

ENV_OVERRIDE_KEYS: Dict[HardwareCategory, str] = {
    "laptop": "HALLSPEAK_LAPTOP",
    "router": "HALLSPEAK_ROUTER",
    "wap": "HALLSPEAK_WAP",
    "switch": "HALLSPEAK_SWITCH",
}


@dataclass(frozen=True)
class HardwareSelection:
    laptop: str
    router: str
    wap: str
    switch: str

    def get(self, category: HardwareCategory) -> str:
        return str(getattr(self, category))


class HardwareRegistry:
    """Discovers concrete ``HardwareDriver`` classes and persists ``hardware.conf``."""

    def __init__(
        self,
        hardware_root: Optional[Path] = None,
        state_file: Optional[Path] = None,
    ) -> None:
        self.hardware_root = (hardware_root or Path(__file__).resolve().parent).resolve()
        default_state = os.environ.get("HALLSPEAK_HARDWARE_CONF", "/opt/hallspeak/hardware.conf")
        self.state_file = Path(state_file) if state_file is not None else Path(default_state)
        self._classes: Dict[HardwareCategory, Dict[str, Type[HardwareDriver]]] = {
            cat: {} for cat in CATEGORIES
        }
        self._discover_all()

    def _discover_all(self) -> None:
        use_pkg_import = self.hardware_root == Path(__file__).resolve().parent
        for cat in CATEGORIES:
            cat_dir = self.hardware_root / cat
            if not cat_dir.is_dir():
                continue
            expected_base = CATEGORY_BASE_CLASSES[cat]
            for model_dir in sorted(cat_dir.iterdir()):
                driver_py = model_dir / "driver.py"
                if not model_dir.is_dir() or not driver_py.is_file():
                    continue
                if use_pkg_import:
                    module = importlib.import_module(f"hardware.{cat}.{model_dir.name}.driver")
                else:
                    mod_name = f"_hallspeak_hw_{abs(hash(str(driver_py)))}_{cat}_{model_dir.name}"
                    module = sys.modules.get(mod_name)
                    if module is None:
                        spec = importlib.util.spec_from_file_location(mod_name, driver_py)
                        if spec is None or spec.loader is None:
                            continue
                        module = importlib.util.module_from_spec(spec)
                        sys.modules[mod_name] = module
                        spec.loader.exec_module(module)

                for _, obj in inspect.getmembers(module, inspect.isclass):
                    if (
                        issubclass(obj, expected_base)
                        and obj is not expected_base
                        and not inspect.isabstract(obj)
                    ):
                        drv_id = getattr(obj, "driver_id", model_dir.name)
                        self._classes[cat][drv_id] = obj
                        break

    def list_driver_classes(self, category: HardwareCategory) -> List[Type[HardwareDriver]]:
        return [self._classes[category][k] for k in sorted(self._classes[category])]

    def list_drivers(self, category: HardwareCategory) -> List[Dict[str, str]]:
        return [
            {"id": cls.driver_id, "name": cls.driver_name}
            for cls in self.list_driver_classes(category)
        ]

    def driver_exists(self, category: HardwareCategory, driver_id: str) -> bool:
        return bool(driver_id) and driver_id in self._classes.get(category, {})

    def driver_display_name(self, category: HardwareCategory, driver_id: str) -> str:
        cls = self._classes.get(category, {}).get(driver_id)
        return cls.driver_name if cls is not None else driver_id

    @overload
    def get_driver(self, category: Literal["laptop"], driver_id: str) -> LaptopDriver: ...

    @overload
    def get_driver(self, category: Literal["router"], driver_id: str) -> RouterDriver: ...

    @overload
    def get_driver(self, category: Literal["wap"], driver_id: str) -> WapDriver: ...

    @overload
    def get_driver(self, category: Literal["switch"], driver_id: str) -> SwitchDriver: ...

    def get_driver(self, category: HardwareCategory, driver_id: str) -> HardwareDriver:
        cls = self._classes.get(category, {}).get(driver_id)
        if cls is None:
            available = ", ".join(sorted(self._classes.get(category, {}))) or "none"
            raise KeyError(
                f"Unknown {category} hardware driver {driver_id!r} (supported: {available})"
            )
        return cls(registry=self)

    def get_laptop_driver(self, driver_id: str) -> LaptopDriver:
        drv = self.get_driver("laptop", driver_id)
        assert isinstance(drv, LaptopDriver)
        return drv

    def get_router_driver(self, driver_id: str) -> RouterDriver:
        drv = self.get_driver("router", driver_id)
        assert isinstance(drv, RouterDriver)
        return drv

    def get_wap_driver(self, driver_id: str) -> WapDriver:
        drv = self.get_driver("wap", driver_id)
        assert isinstance(drv, WapDriver)
        return drv

    def get_switch_driver(self, driver_id: str) -> SwitchDriver:
        drv = self.get_driver("switch", driver_id)
        assert isinstance(drv, SwitchDriver)
        return drv

    def read_state_all(self) -> Dict[str, str]:
        return read_kv_file(self.state_file)

    def get_state(self, key: str, default: str = "") -> str:
        return self.read_state_all().get(key, default)

    def set_state(self, key: str, value: str, *, require_root: bool = True) -> None:
        if require_root and os.geteuid() != 0:
            return
        update_kv_file(self.state_file, {key: value})

    def has_saved_profile(self) -> bool:
        if not self.state_file.is_file():
            return False
        state = self.read_state_all()
        return all(
            self.driver_exists(
                cat, os.environ.get(ENV_OVERRIDE_KEYS[cat]) or state.get(STATE_KEYS[cat], "")
            )
            for cat in CATEGORIES
        )

    def load_saved_or_default_selection(self) -> HardwareSelection:
        state = self.read_state_all()
        resolved: Dict[str, str] = {}
        for cat in CATEGORIES:
            val = os.environ.get(ENV_OVERRIDE_KEYS[cat]) or state.get(STATE_KEYS[cat], "")
            if not self.driver_exists(cat, val):
                classes = self.list_driver_classes(cat)
                val = classes[0].driver_id if classes else ""
            resolved[cat] = val
        return HardwareSelection(
            laptop=resolved["laptop"],
            router=resolved["router"],
            wap=resolved["wap"],
            switch=resolved["switch"],
        )

    def save_selection(self, selection: HardwareSelection, *, require_root: bool = True) -> None:
        if require_root and os.geteuid() != 0:
            return
        prev_switch = self.get_state("SWITCH_MODEL")
        updates: Dict[str, str] = {
            "LAPTOP_MODEL": selection.laptop,
            "ROUTER_MODEL": selection.router,
            "WAP_MODEL": selection.wap,
            "SWITCH_MODEL": selection.switch,
        }
        if prev_switch and prev_switch != selection.switch:
            updates["SWITCH_LABELS_CONFIRMED"] = "0"
        update_kv_file(self.state_file, updates)

    def prompt_category_model(
        self,
        category: HardwareCategory,
        current_val: str = "",
        *,
        force_prompt: bool = False,
        auto_yes: bool = False,
    ) -> str:
        drivers = self.list_drivers(category)
        if not drivers:
            raise RuntimeError(
                f"No supported {category} drivers found under {self.hardware_root / category}"
            )

        if current_val and not self.driver_exists(category, current_val):
            print(
                f"Warning: unknown {category} driver {current_val!r}; selecting from supported drivers.",
                file=sys.stderr,
            )
            current_val = ""

        if current_val and not force_prompt:
            return current_val

        default_idx = 0
        for idx, item in enumerate(drivers):
            if item["id"] == current_val:
                default_idx = idx
                break

        if auto_yes or not sys.stdin.isatty():
            if current_val:
                return current_val
            if len(drivers) == 1:
                return drivers[0]["id"]
            raise RuntimeError(
                f"Multiple {category} drivers exist; pass --{category} <id> in non-interactive mode."
            )

        print(f"\nSupported {CATEGORY_LABELS[category]} hardware:", file=sys.stderr)
        for idx, item in enumerate(drivers, start=1):
            print(f"  {idx}) {item['name']} [{item['id']}]", file=sys.stderr)

        while True:
            sys.stderr.write(f"Select {category} [{default_idx + 1}: {drivers[default_idx]['id']}]: ")
            sys.stderr.flush()
            choice = sys.stdin.readline().strip()
            if not choice:
                return drivers[default_idx]["id"]
            if choice.isdigit():
                pick = int(choice) - 1
                if 0 <= pick < len(drivers):
                    return drivers[pick]["id"]
            for item in drivers:
                if item["id"] == choice:
                    return item["id"]
            print(
                f"Invalid selection {choice!r}. Enter a number (1-{len(drivers)}) or driver ID.",
                file=sys.stderr,
            )

    def ensure_selection(
        self,
        *,
        force_prompt: bool = False,
        auto_yes: bool = False,
        overrides: Optional[Mapping[str, Optional[str]]] = None,
        require_root: bool = True,
    ) -> HardwareSelection:
        state = self.read_state_all()
        ovr = overrides or {}
        initial: Dict[HardwareCategory, str] = {}
        for cat in CATEGORIES:
            initial[cat] = (
                (ovr.get(cat) or "")
                or os.environ.get(ENV_OVERRIDE_KEYS[cat], "")
                or state.get(STATE_KEYS[cat], "")
            )

        missing_any = any(not self.driver_exists(cat, initial[cat]) for cat in CATEGORIES)
        if (force_prompt or missing_any) and not auto_yes and sys.stdin.isatty():
            print("==> Select kit hardware models (press Enter to accept the default)", file=sys.stderr)

        chosen = {
            cat: self.prompt_category_model(
                cat,
                initial[cat],
                force_prompt=force_prompt,
                auto_yes=auto_yes,
            )
            for cat in CATEGORIES
        }
        selection = HardwareSelection(
            laptop=chosen["laptop"],
            router=chosen["router"],
            wap=chosen["wap"],
            switch=chosen["switch"],
        )
        self.save_selection(selection, require_root=require_root)
        summary = ", ".join(
            f"{cat}={selection.get(cat)} ({self.driver_display_name(cat, selection.get(cat))})"
            for cat in CATEGORIES
        )
        print(f"==> Active hardware profile: {summary}", file=sys.stderr)
        return selection

    def ensure_category_model(
        self,
        category: HardwareCategory,
        cli_override: Optional[str] = None,
        *,
        force_prompt: bool = False,
        auto_yes: bool = False,
    ) -> str:
        state = self.read_state_all()
        current = (
            (cli_override or "")
            or os.environ.get(ENV_OVERRIDE_KEYS[category], "")
            or state.get(STATE_KEYS[category], "")
        )
        chosen = self.prompt_category_model(
            category,
            current,
            force_prompt=force_prompt,
            auto_yes=auto_yes,
        )
        self.set_state(STATE_KEYS[category], chosen)
        return chosen
