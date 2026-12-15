"""trumanboxd: the one long-running process. Serves the panel, the API and MCP, and keeps the boxes alive.

In the Docker image it runs under tini as the container's main process. On start it brings up every box
that was not stopped on purpose, then checks them every few seconds and restarts only what is down.
A second loop puts a box to sleep (browser stopped, screen kept) when nobody has used it for
``idle_sleep_minutes`` or when the container runs short of memory, and wakes it when somebody connects
to its screen.
On SIGTERM it closes the browsers cleanly (each one gets SIGINT, its normal exit) so cookies reach the disk.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time

from aiohttp import web

from . import activity, api, config, handoff, runtime, secrets, settings, vault

log = logging.getLogger("trumanbox.daemon")
SUPERVISOR: web.AppKey[asyncio.Task] = web.AppKey("trumanbox_supervisor", asyncio.Task)
IDLER: web.AppKey[asyncio.Task] = web.AppKey("trumanbox_idler", asyncio.Task)
SUPERVISE_EVERY = float(os.environ.get("TRUMANBOX_SUPERVISE_SECONDS", "15"))
IDLE_EVERY = float(os.environ.get("TRUMANBOX_IDLE_CHECK_SECONDS", "3"))


async def _supervise(app: web.Application) -> None:
    """Start the boxes one by one, then keep watching them."""
    first = True
    while True:
        try:
            cfg = config.load()
        except Exception as exc:  # noqa: BLE001 - a half-written config must not kill the loop
            log.error("could not read the configuration: %s", exc)
            cfg = None
        for box in sorted(cfg.boxes.values(), key=lambda s: s.index) if cfg else ():
            try:
                if not runtime.wanted(box):
                    continue
                status = await runtime.status(box)
                sleeping = runtime.asleep(box)
                if sleeping:
                    status.pop("browser")  # down on purpose
                if all(status.values()):
                    continue
                if not runtime.wanted(box) or box.name not in config.load().boxes:
                    continue  # stopped or removed while we were looking
                actions = await runtime.revive(box, wake=not sleeping)
                if first:
                    log.info("box %s is up (screen %s, CDP %s, RDP %s)", box.name, box.display,
                             box.cdp_port, box.rdp_port)
                elif actions:
                    log.warning("box %s repaired: %s", box.name, "; ".join(actions))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.error("box %s: %s", box.name, exc)
        first = False
        await asyncio.sleep(SUPERVISE_EVERY)


_rdp_passes: dict[str, int] = {}  # box name -> consecutive passes with an RDP client on its screen


async def _rdp_presence(cfg: config.Config, box: config.Box) -> None:
    """A person connected by RDP holds the screen like one in the web viewer does.

    xrdp reaches the screen as a VNC client of the box's Xvnc, so RDP sessions are the screen's clients
    that are not web viewers. One must be seen on two passes in a row before it counts: a connection
    with a wrong password is on the list for a moment too.
    """
    clients = max(0, runtime.screen_clients(box) - api.viewers(box.name))
    if clients:
        passes = _rdp_passes[box.name] = _rdp_passes.get(box.name, 0) + 1
        if passes >= 2:
            runtime.touch(box, person=True)
            await api.person_focus(box.name, "rdp", cfg.focus_minutes)
    elif _rdp_passes.pop(box.name, 0) >= 2 and not api.viewers(box.name):
        await api.person_focus(box.name, "rdp", 0)


async def idle_check(cfg: config.Config) -> list[str]:
    """One pass over the boxes: put the idle ones to sleep, wake the sleeping ones somebody connected to,
    and give the screen to whoever is connected by RDP. Returns what it did (for the log and the tests)."""
    done: list[str] = []
    for box in sorted(cfg.boxes.values(), key=lambda s: s.index):
        if not runtime.wanted(box):
            continue
        await _rdp_presence(cfg, box)
        if runtime.asleep(box):
            if runtime.screen_clients(box):  # an RDP client arrived (the viewer wakes the box itself)
                await runtime.ensure_up(box)
                done.append(f"{box.name}: woken up, a client connected to its screen")
            continue
        minutes = cfg.idle_sleep(box)
        if minutes <= 0:
            continue
        if api.in_use(box):  # a person on the screen, or a session with a call running or windows open
            runtime.touch(box)
            continue
        if runtime.idle_seconds(box) < minutes * 60 or await runtime.cdp_version(box) is None:
            continue
        if await runtime.sleep(box, "idle"):
            await api.box_slept(box.name)
            done.append(f"{box.name}: asleep after {minutes} min without use")
    return done


PRESSURE_QUIET_S = 120    # a session used this recently protects its box (and its Playwright process)
ACTIVITY_PRUNE_EVERY_S = 600
PRESSURE_EVERY_S = float(os.environ.get("TRUMANBOX_PRESSURE_SECONDS", "10"))  # between two actions
_pressure_acted = float("-inf")  # time.monotonic() of the last action; it starts near zero on a fresh machine
_pressure_stuck = False  # said once that nothing more can be freed


async def pressure_check(cfg: config.Config) -> list[str]:
    """When the container is short of memory, free some, one step at a time. Returns what it did.

    Above ``memory_pressure_percent`` of the container's memory: first the Playwright processes of
    quiet sessions are stopped (their windows stay); if there was none, the box that has gone unused
    the longest is put to sleep. Never a box somebody is on (viewer or RDP), one with a call running
    or a session used in the last two minutes, or one set never to sleep. One action per pass, then
    the numbers are read again a few seconds later. Nor a box with a handoff waiting for the person: they
    may be mid sign-in on its screen, and a sleep would reload the page under them.
    """
    global _pressure_acted, _pressure_stuck
    limit = cfg.memory_pressure_percent
    memory = runtime.container_memory()
    if limit <= 0 or memory["percent"] is None or memory["percent"] < limit:
        _pressure_stuck = False
        return []
    if time.monotonic() - _pressure_acted < PRESSURE_EVERY_S:
        return []
    _pressure_acted = time.monotonic()
    where = f"memory at {memory['percent']:.0f} % ({memory['used_mb']:.0f} of {memory['limit_mb']:.0f} MB)"
    retired = await api.retire_idle(PRESSURE_QUIET_S)
    if retired:
        _pressure_stuck = False
        return [f"{where}: stopped the Playwright process of {retired} quiet session(s)"]
    now, candidates = time.time(), []
    for box in cfg.boxes.values():
        if not runtime.wanted(box) or runtime.asleep(box) or cfg.idle_sleep(box) <= 0:
            continue
        if api.viewers(box.name) or runtime.screen_clients(box) or handoff.pending(box.name):
            continue
        if any(s.get("busy") or now - (s.get("last_used") or 0) < PRESSURE_QUIET_S for s in api.sessions(box.name)):
            continue
        if runtime.idle_seconds(box) < PRESSURE_QUIET_S or await runtime.cdp_version(box) is None:
            continue
        candidates.append(box)
    if not candidates:
        if _pressure_stuck:
            return []
        _pressure_stuck = True
        return [f"{where}: nothing can be put to sleep (every box is in use, asleep or set never to sleep)"]
    _pressure_stuck = False
    box = max(candidates, key=runtime.idle_seconds)
    if await runtime.sleep(box, "memory"):
        await api.box_slept(box.name)
        freed = runtime.sleep_info(box).get("freed_mb")
        return [f"{where}: put box {box.name} to sleep, the one unused the longest"
                + (f" (about {freed:.0f} MB freed)" if freed else "")]
    return []


async def _idle(app: web.Application) -> None:
    while True:
        await asyncio.sleep(IDLE_EVERY)
        try:
            cfg = config.load()
            for line in await idle_check(cfg):
                log.info("box %s", line)
            for line in await pressure_check(cfg):
                log.warning("%s", line)
            if vault.auto_lock_check():
                log.info("box secrets locked: unused past their auto-lock")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the loop must survive anything
            log.error("idle check failed: %s", exc)


async def _keep_activity_bounded() -> None:
    """Old activity lines go even when nothing new is written (trumanbox/activity.py)."""
    while True:
        try:
            await asyncio.get_running_loop().run_in_executor(None, activity.default().prune)
        except Exception:  # noqa: BLE001
            log.exception("could not prune the activity log")
        await asyncio.sleep(ACTIVITY_PRUNE_EVERY_S)


async def _on_startup(app: web.Application) -> None:
    secrets.ensure()
    settings.ensure_file()
    settings.load()  # logs what is wrong in settings.json, once
    await runtime.ensure_host()
    if not secrets.setup_done():
        cfg = config.load()
        log.info("first run: open %s/ to choose the admin password and create boxes", cfg.public_url)
    app[SUPERVISOR] = asyncio.create_task(_supervise(app))
    app[IDLER] = asyncio.create_task(_idle(app))
    api.background(app, _keep_activity_bounded())


async def _on_shutdown(app: web.Application) -> None:
    for ws in list(app[api.VIEWERS]):
        await ws.close(code=1001, message=b"trumanbox is stopping")


async def _on_cleanup(app: web.Application) -> None:
    tasks = [app[SUPERVISOR], app[IDLER], *app[api.TASKS]]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    boxes = list(config.load().boxes.values())
    if boxes:
        log.info("stopping %d box(s)", len(boxes))
        await asyncio.gather(*(runtime.shutdown(box) for box in boxes), return_exceptions=True)


def build_app() -> web.Application:
    app = web.Application(middlewares=[api.middleware], client_max_size=4 * 1024 * 1024)
    api.setup(app)
    try:
        from . import mcp
        if hasattr(mcp, "setup"):
            mcp.setup(app)
            log.info("MCP gateway mounted at /mcp/<box>")
        else:
            log.warning("the MCP gateway is not installed: /mcp/<box> is not served")
    except ImportError as exc:
        log.warning("the MCP gateway could not be loaded (%s): /mcp/<box> is not served", exc)
    api.setup_static(app)  # last: it answers every GET nobody else claimed
    app.on_startup.append(_on_startup)
    app.on_shutdown.append(_on_shutdown)
    app.on_cleanup.append(_on_cleanup)
    return app


def main() -> None:
    logging.basicConfig(level=os.environ.get("TRUMANBOX_LOG", "INFO").upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        migrated = config.migrate()
    except config.NewerData as exc:
        log.error("not starting: %s", exc)
        raise SystemExit(78) from None
    if migrated:
        log.info("data migrated from schema %d to %d (the old file is config.toml.bak-%d)", *migrated, migrated[0])
    cfg = config.load()
    port = int(os.environ.get("TRUMANBOX_PORT", config.DAEMON_PORT))
    log.info("trumanboxd %s listening on %s:%s, data in %s", api.VERSION, cfg.bind, port, config.data_dir())
    web.run_app(build_app(), host=cfg.bind, port=port, access_log=None, print=None, shutdown_timeout=2)


if __name__ == "__main__":
    main()
