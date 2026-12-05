import json
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PINS = {17: "red", 27: "yellow", 22: "green"}
pin_states = {17: 0, 27: 0, 22: 0}
state = {
    "mode": "auto",       # auto | red | yellow | green | off
    "active_pin": None,   # red | yellow | green | None
    "running": True,
}
lock = threading.Lock()


def _on_gpio_output(pin, value):
    val = 1 if value else 0
    pin_states[pin] = val
    active = [color for p, color in PINS.items() if pin_states.get(p) == 1]
    state["active_pin"] = active[-1] if active else None


rpi = types.ModuleType("RPi")
gpio = types.SimpleNamespace(
    BCM=11,
    BOARD=10,
    OUT=1,
    IN=0,
    HIGH=1,
    LOW=0,
    setmode=lambda *a, **kw: None,
    setwarnings=lambda *a, **kw: None,
    setup=lambda *a, **kw: None,
    output=_on_gpio_output,
    input=lambda *a, **kw: 0,
    cleanup=lambda *a, **kw: None,
)
rpi.GPIO = gpio
sys.modules["RPi"] = rpi
sys.modules["RPi.GPIO"] = gpio


def set_light(color):
    for pin, pin_color in PINS.items():
        gpio.output(pin, gpio.HIGH if pin_color == color else gpio.LOW)


def sleep_interruptible(seconds, expected_mode):
    deadline = time.time() + seconds
    while time.time() < deadline:
        with lock:
            if not state["running"] or state["mode"] != expected_mode:
                return False
        time.sleep(0.1)
    return True


def traffic_loop():
    while True:
        with lock:
            if not state["running"]:
                break
            mode = state["mode"]

        if mode == "auto":
            set_light("red")
            if not sleep_interruptible(10, "auto"):
                continue
            set_light("yellow")
            if not sleep_interruptible(3, "auto"):
                continue
            set_light("green")
            if not sleep_interruptible(15, "auto"):
                continue
        elif mode in ("red", "yellow", "green"):
            set_light(mode)
            time.sleep(0.2)
        else:
            set_light(None)
            time.sleep(0.2)


HTML_PAGE = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Светофор — пульт управления</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #12161c;
      color: #f3f5f8;
      display: flex;
      justify-content: center;
      padding: 20px 14px 36px;
    }
    .app {
      width: 100%;
      max-width: 420px;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 18px;
    }
    h1 {
      margin: 0;
      font-size: 21px;
      text-align: center;
    }
    .status-card {
      width: 100%;
      background: #1d232d;
      border: 1px solid #2d3646;
      border-radius: 14px;
      padding: 12px 16px;
      display: flex;
      justify-content: space-between;
      font-size: 14px;
    }
    .light-box {
      background: #1d232d;
      border: 2px solid #2d3646;
      border-radius: 24px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .bulb {
      width: 74px;
      height: 74px;
      border-radius: 50%;
      background: #303846;
      opacity: 0.25;
      transition: all 0.2s ease;
    }
    .bulb.red.on {
      background: #ff4d4f;
      opacity: 1;
      box-shadow: 0 0 24px #ff4d4f;
    }
    .bulb.yellow.on {
      background: #faad14;
      opacity: 1;
      box-shadow: 0 0 24px #faad14;
    }
    .bulb.green.on {
      background: #52c41a;
      opacity: 1;
      box-shadow: 0 0 24px #52c41a;
    }
    .controls {
      width: 100%;
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }
    button {
      border: none;
      border-radius: 14px;
      padding: 15px 12px;
      font-size: 16px;
      font-weight: 600;
      cursor: pointer;
      color: #fff;
      background: #2b3546;
      touch-action: manipulation;
    }
    button.wide {
      grid-column: span 2;
      background: #1677ff;
    }
    button.btn-red { background: #a82024; }
    button.btn-yellow { background: #9c6b08; }
    button.btn-green { background: #236b12; }
    button.btn-off { grid-column: span 2; background: #3a414d; }
    button:active { transform: scale(0.98); }
  </style>
</head>
<body>
  <div class="app">
    <h1>Управление светофором</h1>

    <div class="status-card">
      <div>Режим: <strong id="modeText">...</strong></div>
      <div>Сигнал: <strong id="pinText">...</strong></div>
    </div>

    <div class="light-box">
      <div id="bulb-red" class="bulb red"></div>
      <div id="bulb-yellow" class="bulb yellow"></div>
      <div id="bulb-green" class="bulb green"></div>
    </div>

    <div class="controls">
      <button class="wide" onclick="sendMode('auto')">Автоматический цикл</button>
      <button class="btn-red" onclick="sendMode('red')">Красный</button>
      <button class="btn-yellow" onclick="sendMode('yellow')">Жёлтый</button>
      <button class="btn-green" onclick="sendMode('green')">Зелёный</button>
      <button class="btn-off" onclick="sendMode('off')">Выключить все</button>
    </div>
  </div>

  <script>
    const labels = {
      auto: "Авто",
      red: "Красный",
      yellow: "Жёлтый",
      green: "Зелёный",
      off: "Выключен"
    };

    async function sendMode(mode) {
      await fetch("/cmd?mode=" + encodeURIComponent(mode));
      await refresh();
    }

    async function refresh() {
      const res = await fetch("/status");
      const data = await res.json();
      document.getElementById("modeText").textContent = labels[data.mode] || data.mode;
      document.getElementById("pinText").textContent = labels[data.active_pin] || "Нет";

      document.getElementById("bulb-red").classList.toggle("on", data.active_pin === "red");
      document.getElementById("bulb-yellow").classList.toggle("on", data.active_pin === "yellow");
      document.getElementById("bulb-green").classList.toggle("on", data.active_pin === "green");
    }

    setInterval(refresh, 500);
    refresh();
  </script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/cmd":
            mode = parse_qs(parsed.query).get("mode", ["auto"])[0]
            if mode not in ("auto", "red", "yellow", "green", "off"):
                mode = "auto"
            with lock:
                state["mode"] = mode
                if mode != "auto":
                    set_light(None if mode == "off" else mode)
            body = json.dumps({"ok": True, "mode": mode}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/status":
            with lock:
                payload = {
                    "mode": state["mode"],
                    "active_pin": state["active_pin"],
                }
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=traffic_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)
    print("Мобильный пульт запущен: http://127.0.0.1:8080")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        with lock:
            state["running"] = False
        gpio.cleanup()
        srv.shutdown()