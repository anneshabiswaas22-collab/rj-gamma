import importlib
import pkgutil
from pathlib import Path

from fastapi import APIRouter

from api.v2.ppt.router import API_V2_PPT_ROUTER

API_V2_ROUTER = APIRouter(prefix="/api/v2")
API_V2_ROUTER.include_router(API_V2_PPT_ROUTER)


def _discover_and_mount_r30_routers() -> None:
    """Dynamically discover and include any present R30 feature routers without static coupling."""
    v2_dir = Path(__file__).resolve().parent
    seen: set[int] = set()
    for batch_num in range(1, 17):
        batch_dir = v2_dir / f"r30_batch{batch_num}"
        if not batch_dir.is_dir():
            continue
        pkg_name = f"api.v2.r30_batch{batch_num}"
        for mod_info in sorted(pkgutil.iter_modules([str(batch_dir)]), key=lambda m: m.name):
            if not mod_info.name.endswith("_router"):
                continue
            mod = importlib.import_module(f"{pkg_name}.{mod_info.name}")
            for attr_name in sorted(dir(mod)):
                attr = getattr(mod, attr_name)
                if isinstance(attr, APIRouter) and id(attr) not in seen:
                    seen.add(id(attr))
                    API_V2_ROUTER.include_router(attr)


_discover_and_mount_r30_routers()
