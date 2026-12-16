# DynamoRIO one-step capture hook for the vLLM engine core.
#
# Two capture modes (env VLLM_DR_MODE):
#   "app"    app-control: setup_engine_core() (called at EngineCore process
#            entry, single-threaded, BEFORE CANN/device init) calls
#            dr_app_setup: DR is loaded but DORMANT (no signal handlers, no
#            instrumentation) so device init runs at native speed. At the
#            capture step, begin_step calls dr_app_start (cooperative
#            thread takeover) followed by roi_mark_start; at the next entry
#            finish_step emits roi_mark_end (client flushes the dump) then
#            dr_app_stop_and_cleanup. Client registration goes through
#            the DYNAMORIO_OPTIONS env var (-client_lib path;ID;args).
#   "launch" whole-process capture via drrun. begin_step/finish_step just
#            emit ROI markers (orr x4 = aa040084 / orr x5 = aa0500a5).
#
# Env control (read at import time):
#   VLLM_DR_MODE          app | launch            (default: app)
#   VLLM_DR_CAPTURE_AFTER capture step #(N+1)     (default -1 = disabled)
#   START_STOP_LIB        path to libstart_stop.so (markers live there)
from __future__ import annotations

import ctypes
import os
import threading

from vllm.logger import logger

_mode = os.environ.get("VLLM_DR_MODE", "app")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return default


_cfg = {
    "lib": None,
    "attached": False,      # app mode: DR attached at engine-core startup
    "count": 0,
    "capture_after": _env_int("VLLM_DR_CAPTURE_AFTER", -1),
    "armed": False,
    "done": False,
    "lock": threading.Lock(),
}

try:
    logger.info("[DR] hook loaded mode=%s capture_after=%s",
                _mode, _cfg["capture_after"])
except Exception:
    pass


def _default_lib_path() -> str:
    # No path is hardcoded: START_STOP_LIB must point at libstart_stop.so.
    return os.environ.get("START_STOP_LIB", "")


def _lib() -> ctypes.CDLL:
    if _cfg["lib"] is None:
        path = _default_lib_path()
        if not os.path.exists(path):
            raise FileNotFoundError(
                f"[DR] libstart_stop.so not found at {path}. Set START_STOP_LIB.")
        # libstart_stop.so 的 dr_app_* 来自 libdynamorio.so。若编译时未链接
        # （build_helpers.sh 未提供 DR_ROOT），未定义符号只能在全局作用域解析，
        # 这里用 RTLD_GLOBAL 预加载 DR 核心；已链接（DT_NEEDED）时该调用成功即无副作用。
        try:
            ctypes.CDLL("libdynamorio.so", mode=ctypes.RTLD_GLOBAL)
        except OSError:
            # 不在 loader 路径或已由 DT_NEEDED 满足；交给下面的 CDLL(path) 暴露真实错误。
            pass
        lib = ctypes.CDLL(path)
        lib.set_dynamorio.restype = ctypes.c_int
        lib.set_dynamorio.argtypes = []
        for name in ("roi_mark_start", "roi_mark_end"):
            fn = getattr(lib, name, None)
            if fn is not None:
                fn.restype = None
                fn.argtypes = []
        _cfg["lib"] = lib
    return _cfg["lib"]


def setup_engine_core() -> None:
    """App mode only: attach DR early (single-threaded engine-core entry)."""
    if _mode != "app" or _cfg["capture_after"] < 0 or _cfg["attached"]:
        return
    try:
        lib = _lib()
        rc = lib.set_dynamorio()
    except Exception as ex:
        logger.warning("[DR] early setup raised %r", ex)
        return
    if rc == 0:
        _cfg["attached"] = True
        logger.info("[DR] engine-core: DynamoRIO attached (capture after %s steps)",
                    _cfg["capture_after"])
    else:
        logger.warning("[DR] engine-core: set_dynamorio rc=%s (attach failed)", rc)


def _arm() -> bool:
    """Advance step counter; return True when this is the capture step."""
    if _cfg["done"]:
        return False
    with _cfg["lock"]:
        if _cfg["armed"]:
            return True
        _cfg["count"] += 1
        if _cfg["capture_after"] >= 0 and \
                _cfg["count"] == _cfg["capture_after"] + 1:
            _cfg["armed"] = True
    return _cfg["armed"]


def begin_step() -> bool:
    """Called at each _process_engine_step entry."""
    # 每步都会进这里：用 debug 避免采集前上千步刷 INFO 污染日志/蹭热路径；
    # 命中采集步的 START 仍用 info 打一行。
    logger.debug("[DR] begin_step count=%s armed=%s mode=%s",
                 _cfg["count"], _cfg["armed"], _mode)
    if not _arm():
        return False
    try:
        if _mode == "launch":
            _lib().roi_mark_start()
            return True

        # app mode: start collection (fall back to attach here if early setup missed)
        lib = _lib()
        if not _cfg["attached"]:
            rc = lib.set_dynamorio()
            if rc != 0:
                logger.warning("[DR] set_dynamorio rc=%s; no trace", rc)
                _cfg["armed"] = False
                _cfg["done"] = True
                return False
            _cfg["attached"] = True
        _sync_device()
        lib.start_dynamorio()
        # roi_mark_start 必须在 dr_app_start 之后发出: 此时本线程已在 DR 管控下,
        # client 才能在指令流里看到 orr x4 标记并开窗计数
        _lib().roi_mark_start()
        logger.info("[DR] app-mode: capture step #%s START (takeover ok, roi_mark_start)",
                    _cfg["count"])
        return True
    except Exception as ex:
        # 配错 START_STOP_LIB / 缺 .so 等错误在采集步直接降级为 no-op，绝不杀 serving。
        logger.warning("[DR] begin_step disabled: %r; no trace", ex)
        _cfg["armed"] = False
        _cfg["done"] = True
        return False


def finish_step() -> None:
    """Called at the next _process_engine_step entry (closes the window)."""
    if not _cfg["armed"]:
        return
    with _cfg["lock"]:
        if not _cfg["armed"]:
            return
        _cfg["armed"] = False
    try:
        if _mode == "launch":
            _lib().roi_mark_end()
            _cfg["done"] = True
            return
        # 先发 end 标记(本线程仍在 DR 下, client 立即写盘+fflush), 再停 DR
        try:
            _lib().roi_mark_end()
        except Exception as ex:
            logger.warning("[DR] roi_mark_end raised %r", ex)
        _sync_device()
        try:
            _lib().stop_clean_dynamorio()
        except Exception as ex:
            logger.warning("[DR] stop_clean_dynamorio raised %r", ex)
        _cfg["done"] = True
        logger.info("[DR] app-mode: capture step DONE")
    except Exception as ex:
        logger.warning("[DR] finish_step disabled: %r", ex)
        _cfg["done"] = True


def _sync_device() -> None:
    """Best-effort drain of NPU device threads back to userspace."""
    try:
        import torch_npu  # noqa: F401
        import torch
        torch.npu.synchronize()
    except Exception:
        pass
