import json
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None

MQTT_BROKER = "broker.hivemq.com"
MQTT_PORT = 1883
MQTT_PREFIX = "georgeraskol"
MQTT_CMD_TOPIC = f"{MQTT_PREFIX}/cmd"
MQTT_STATUS_TOPIC = f"{MQTT_PREFIX}/status"

VALID_MODES = ("auto", "red", "yellow", "green", "off")
PINS = {17: "red", 27: "yellow", 22: "green"}
pin_states = {17: 0, 27: 0, 22: 0}

state = {
    "mode": "auto",       # auto | red | yellow | green | off
    "active_pin": None,   # red | yellow | green | None
    "running": True,
    "mqtt_connected": False,
}
lock = threading.Lock()
mqtt_client = None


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


def get_status_payload():
    with lock:
        return {
            "mode": state["mode"],
            "active_pin": state["active_pin"],
            "mqtt_connected": state["mqtt_connected"],
            "prefix": MQTT_PREFIX,
        }


def publish_mqtt_status():
    if mqtt_client is None:
        return
    payload = json.dumps(get_status_payload(), ensure_ascii=False)
    try:
        mqtt_client.publish(MQTT_STATUS_TOPIC, payload, qos=0, retain=True)
    except Exception:
        pass


def apply_mode(mode, publish_status=True):
    if mode not in VALID_MODES:
        mode = "auto"
    with lock:
        state["mode"] = mode
        if mode != "auto":
            set_light(None if mode == "off" else mode)
    if publish_status:
        publish_mqtt_status()
    return mode


def sleep_interruptible(seconds, expected_mode):
    deadline = time.time() + seconds
    while time.time() < deadline:
        with lock:
            if not state["running"] or state["mode"] != expected_mode:
                return False
        time.sleep(0.1)
    return True


def traffic_loop():
    last_pin = None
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

        with lock:
            current_pin = state["active_pin"]
        if current_pin != last_pin:
            last_pin = current_pin
            publish_mqtt_status()


def _on_mqtt_connect(client, userdata, flags, reason_code, properties=None):
    rc_val = getattr(reason_code, "value", reason_code)
    connected = rc_val == 0
    with lock:
        state["mqtt_connected"] = connected
    if connected:
        client.subscribe(MQTT_CMD_TOPIC, qos=0)
        publish_mqtt_status()


def _on_mqtt_disconnect(client, userdata, disconnect_flags=None, reason_code=None, properties=None):
    with lock:
        state["mqtt_connected"] = False


def _on_mqtt_message(client, userdata, msg):
    raw = msg.payload.decode("utf-8", errors="ignore").strip()
    cmd_mode = None
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            cmd_mode = str(data.get("mode", "")).strip().lower()
        except Exception:
            cmd_mode = None
    else:
        cmd_mode = raw.lower()

    if cmd_mode in VALID_MODES:
        apply_mode(cmd_mode, publish_status=True)


def start_mqtt():
    global mqtt_client
    if mqtt is None:
        print("MQTT: пакет paho-mqtt не установлен, работаем только по HTTP")
        return

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = _on_mqtt_connect
    client.on_disconnect = _on_mqtt_disconnect
    client.on_message = _on_mqtt_message

    def _connect_worker():
        while True:
            with lock:
                if not state["running"]:
                    break
                already = state["mqtt_connected"]
            if not already:
                try:
                    client.connect(MQTT_BROKER, MQTT_PORT, keepalive=60)
                    client.loop_start()
                    break
                except Exception:
                    time.sleep(3)
            else:
                time.sleep(2)

    mqtt_client = client
    threading.Thread(target=_connect_worker, daemon=True).start()


HTML_PAGE = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Светофор — HTTP + MQTT</title>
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
      gap: 16px;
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
      flex-direction: column;
      gap: 6px;
      font-size: 14px;
    }
    .status-row {
      display: flex;
      justify-content: space-between;
    }
    .mqtt-badge {
      font-size: 12px;
      color: #9fb0c7;
      text-align: center;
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
      <div class="status-row">
        <span>Режим:</span>
        <strong id="modeText">...</strong>
      </div>
      <div class="status-row">
        <span>Сигнал:</span>
        <strong id="pinText">...</strong>
      </div>
      <div class="status-row">
        <span>MQTT:</span>
        <strong id="mqttText">Проверка...</strong>
      </div>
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

    <div class="mqtt-badge">Топики: georgeraskol/cmd и georgeraskol/status</div>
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
      document.getElementById("mqttText").textContent = data.mqtt_connected ? "Подключён" : "Нет связи";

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
            applied = apply_mode(mode, publish_status=True)
            body = json.dumps({"ok": True, "mode": applied}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/status":
            body = json.dumps(get_status_payload(), ensure_ascii=False).encode("utf-8")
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
    start_mqtt()
    threading.Thread(target=traffic_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)
    print("HTTP + MQTT пульт запущен: http://127.0.0.1:8080")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        with lock:
            state["running"] = False
        if mqtt_client is not None:
            try:
                mqtt_client.loop_stop()
                mqtt_client.disconnect()
            except Exception:
                pass
        gpio.cleanup()
        srv.shutdown()