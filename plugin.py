#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marcos Endler <marcos@endler.com.br> - https://endler.com.br
"""CoolerControl device service plugin: RGB of an MSI GeForce RTX 3090 Suprim X (1462:3882).

MSI "v1" GPU RGB controller at I2C address 0x68 on the NVIDIA "adapter 1" bus (as in OpenRGB):
  0x22 mode (0x13 static, 0x04 breathing, 0x02 flashing, 0x08 rainbow, 0x01 off)
  0x30/0x31/0x32 R/G/B, 0x36 brightness (0..100, steps of 20), 0x38 speed, 0x26 written 0 before colors.
Nothing is saved to the card's flash; the plugin re-applies its setting at start and after resume.

The lighting "speed" selector in the UI is used for brightness (20%..100%).
CoolerControl Modes store this channel's setting, so each Mode can carry its own GPU color.
"""
import json
import logging
import os
import subprocess
import sys
import threading
import time
from concurrent import futures

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "gen"))

import grpc  # noqa: E402
from coolercontrol.device_service.v1 import (  # noqa: E402
    device_service_pb2_grpc as svc_grpc,
    health_pb2,
    initialize_device_pb2,
    lighting_pb2,
    list_devices_pb2,
    reset_channel_pb2,
    shutdown_pb2,
    status_pb2,
)
from coolercontrol.models.v1 import (  # noqa: E402
    channel_info_pb2,
    device_info_pb2,
    device_pb2,
    driver_info_pb2,
    lighting_modes_pb2,
)

NAME = "rtx3090_led"
VERSION = "0.1.1"
DEVICE_ID = "rtx3090-led"
DEVICE_NAME = "RTX 3090 LED"
CHANNEL_ID = "led"
ADDRESS = os.environ.get("CC_PLUGIN_ADDRESS", "/run/coolercontrol-plugin-rtx3090_led.sock")
CONFIG_PATH = os.environ.get("CC_PLUGIN_CONFIG", os.path.join(HERE, "config.json"))
BUS_NAME_PREFIX = "NVIDIA i2c adapter 1 at"
I2C_ADDR = 0x68
VERIFY_EVERY_S = 30.0

REG_MODE, REG_BRIGHT, REG_SPEED, REG_UNKNOWN = 0x22, 0x36, 0x38, 0x26
REG_R, REG_G, REG_B = 0x30, 0x31, 0x32
SPEED_REG = 0x02  # medium effect speed

# name -> (register value, frontend name, colors)
MODES = {
    "static": (0x13, "Cor fixa", 1),
    "breathing": (0x04, "Respiração", 1),
    "flashing": (0x02, "Piscando", 1),
    "rainbow": (0x08, "Arco-íris", 0),
    "off": (0x01, "Desligado", 0),
}
BRIGHTNESS_STEPS = [20, 40, 60, 80, 100]

log = logging.getLogger(NAME)
START = time.monotonic()


def find_bus():
    base = "/sys/bus/i2c/devices"
    for d in sorted(os.listdir(base)):
        if not d.startswith("i2c-"):
            continue
        try:
            with open(os.path.join(base, d, "name")) as f:
                if f.read().strip().startswith(BUS_NAME_PREFIX):
                    return int(d[4:])
        except OSError:
            continue
    return None


class Gpu:
    def __init__(self):
        self.lock = threading.Lock()
        self.bus = None

    def _bus(self):
        if self.bus is None:
            self.bus = find_bus()
            if self.bus is None:
                raise RuntimeError("NVIDIA i2c adapter 1 not found (is i2c-dev loaded?)")
            log.info("using /dev/i2c-%d", self.bus)
        return self.bus

    def _set(self, reg, val):
        subprocess.run(["i2cset", "-y", str(self._bus()), hex(I2C_ADDR), hex(reg), hex(val), "b"],
                       check=True, capture_output=True, timeout=5)

    def _get(self, reg):
        out = subprocess.run(["i2cget", "-y", str(self._bus()), hex(I2C_ADDR), hex(reg), "b"],
                             check=True, capture_output=True, text=True, timeout=5)
        return int(out.stdout.strip(), 16)

    def write(self, mode, rgb, brightness):
        mval = MODES[mode][0]
        with self.lock:
            for attempt in range(3):
                try:
                    if mode != "off":
                        self._set(REG_UNKNOWN, 0x00)
                        self._set(REG_R, rgb[0])
                        self._set(REG_G, rgb[1])
                        self._set(REG_B, rgb[2])
                        self._set(REG_BRIGHT, brightness)
                        if mode in ("breathing", "flashing", "rainbow"):
                            self._set(REG_SPEED, SPEED_REG)
                    self._set(REG_MODE, mval)
                    return
                except Exception as e:
                    log.warning("i2c write failed (attempt %d): %s", attempt + 1, e)
                    self.bus = None
                    time.sleep(0.3)
            raise RuntimeError("could not write to GPU RGB controller")

    def read(self):
        with self.lock:
            return {
                "mode": self._get(REG_MODE),
                "bright": self._get(REG_BRIGHT),
                "rgb": [self._get(REG_R), self._get(REG_G), self._get(REG_B)],
            }


class Controller:
    DEFAULT = {"mode": "static", "color": [7, 255, 0], "brightness": 20}

    def __init__(self):
        self.gpu = Gpu()
        self.state = dict(self.DEFAULT)
        try:
            with open(CONFIG_PATH) as f:
                self.state.update(json.load(f))
        except FileNotFoundError:
            pass
        except Exception as e:
            log.error("could not read %s: %s", CONFIG_PATH, e)

    def save(self):
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.state, f, indent=2)
            f.write("\n")
        os.replace(tmp, CONFIG_PATH)

    def apply(self, why):
        s = self.state
        self.gpu.write(s["mode"], s["color"], s["brightness"])
        log.info("applied %s #%02x%02x%02x at %d%% (%s)", s["mode"], *s["color"], s["brightness"], why)

    def set(self, mode, rgb, brightness):
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode}")
        if rgb is not None:
            self.state["color"] = [max(0, min(255, int(c))) for c in rgb]
        if brightness is not None:
            # hardware takes multiples of 20
            self.state["brightness"] = max(20, min(100, int(round(brightness / 20.0)) * 20))
        self.state["mode"] = mode
        self.save()
        self.apply("lighting request")

    def watch(self):
        while True:
            try:
                time.sleep(VERIFY_EVERY_S)
                cur = self.gpu.read()
                s = self.state
                want_mode = MODES[s["mode"]][0]
                ok = cur["mode"] == want_mode and (
                    s["mode"] == "off" or (cur["rgb"] == s["color"] and cur["bright"] == s["brightness"])
                )
                if not ok:
                    log.info("GPU LED state %s differs; re-applying", cur)
                    self.apply("verify")
            except Exception as e:
                log.error("watch loop: %s", e)


class Service(svc_grpc.DeviceServiceServicer):
    def __init__(self, ctl):
        self.ctl = ctl

    def Health(self, request, context):
        return health_pb2.HealthResponse(
            name=NAME, version=VERSION, status=health_pb2.HealthResponse.STATUS_OK,
            uptime_seconds=int(time.monotonic() - START),
        )

    def ListDevices(self, request, context):
        modes = lighting_modes_pb2.LightingModes(lighting_mode=[
            lighting_modes_pb2.LightingModes.LightingMode(
                name=name, frontend_name=front, min_colors=n, max_colors=n,
                speed_enabled=(name != "off"), backward_enabled=False,
            )
            for name, (_, front, n) in MODES.items()
        ])
        info = device_info_pb2.DeviceInfo(
            channels={CHANNEL_ID: channel_info_pb2.ChannelInfo(label="LEDs da placa", lighting_modes=modes)},
            lighting_speeds=[f"{b}%" for b in BRIGHTNESS_STEPS],
            model="MSI GeForce RTX 3090 Suprim X RGB",
            driver_info=driver_info_pb2.DriverInfo(name=NAME, version=VERSION, locations=["i2c 0x68"]),
        )
        dev = device_pb2.Device(id=DEVICE_ID, name=DEVICE_NAME, uid_info="1462:3882-rgb", info=info)
        return list_devices_pb2.ListDevicesResponse(devices=[dev])

    def InitializeDevice(self, request, context):
        return initialize_device_pb2.InitializeDeviceResponse()

    def Shutdown(self, request, context):
        return shutdown_pb2.ShutdownResponse()

    def Status(self, request, context):
        return status_pb2.StatusResponse(status=[])

    def ResetChannel(self, request, context):
        return reset_channel_pb2.ResetChannelResponse()

    def Lighting(self, request, context):
        if request.device_id != DEVICE_ID or request.channel_id != CHANNEL_ID:
            context.abort(grpc.StatusCode.NOT_FOUND, "unknown device/channel")
        s = request.setting
        if s.mode not in MODES:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, f"unknown mode {s.mode}")
        rgb = [s.colors[0].r, s.colors[0].g, s.colors[0].b] if len(s.colors) else None
        bright = int(s.speed.strip().rstrip("%")) if s.HasField("speed") and s.speed else None
        try:
            self.ctl.set(s.mode, rgb, bright)
        except Exception as e:
            context.abort(grpc.StatusCode.UNAVAILABLE, str(e))
        return lighting_pb2.LightingResponse()


def main():
    level = os.environ.get("CC_LOG", "INFO").upper()
    if "--debug" in sys.argv:
        level = "DEBUG"
    logging.basicConfig(level=getattr(logging, level, logging.INFO), format="%(levelname)s %(message)s")
    ctl = Controller()
    try:
        ctl.apply("startup")
    except Exception as e:
        log.error("initial apply failed: %s", e)
    threading.Thread(target=ctl.watch, daemon=True, name="watch").start()

    if ADDRESS.startswith("/"):
        try:
            os.unlink(ADDRESS)
        except FileNotFoundError:
            pass
        bind = "unix:" + ADDRESS
    else:
        bind = ADDRESS
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    svc_grpc.add_DeviceServiceServicer_to_server(Service(ctl), server)
    server.add_insecure_port(bind)
    server.start()
    log.info("%s %s listening on %s", NAME, VERSION, bind)
    server.wait_for_termination()


if __name__ == "__main__":
    main()
