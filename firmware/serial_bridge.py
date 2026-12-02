import json
import math
import sys
import time
import requests
import serial
import serial.tools.list_ports
import websocket

SERVER_HTTP = "http://127.0.0.1:5000"
WS_URL = "ws://127.0.0.1:5000/ws/sensor"
DEVICE_KEY = "smartblade-secret"  # Matches DEVICE_KEY in app.py
BAUD_RATE = 115200

HEADERS = {
    "Content-Type": "application/json",
    "X-Device-Key": DEVICE_KEY,
}


def find_esp32_port() -> str | None:
    """Auto-detects the USB Serial COM port for an ESP32."""
    ports = list(serial.tools.list_ports.comports())
    if not ports:
        return None

    for p in ports:
        desc = f"{p.description} {p.manufacturer or ''}".lower()
        if any(k in desc for k in ("cp210", "ch340", "ch910", "usb serial", "uart", "esp32", "jtag")):
            return p.device

    return ports[0].device


def connect_ws():
    while True:
        try:
            ws = websocket.create_connection(WS_URL, timeout=3)
            print(f"[Bridge] Connected to Flask server at {WS_URL}")
            return ws
        except Exception as e:
            print(f"[Bridge] Waiting for app.py ({e})... retrying in 2s")
            time.sleep(2)


class AttemptRecorder:
    """Tracks START/END transitions from THEWHOLECODE.ino, syncs /api/live, and saves to smartblade.db."""

    def __init__(self):
        self.active = False
        self.session_attempt_num = 1
        self.start_ms = 0
        self.last_ms = 0
        self.last_live_post = 0.0
        self.peak_tip = 0.0
        self.peak_gum = 0.0
        self.peak_angle = 0.0
        self.amber_ms = 0
        self.red_ms = 0
        self.lever_ms = 0
        self.samples = []

    def update(self, d: dict):
        is_active = bool(d.get("attempt_active", False))
        t_ms = int(d.get("time_ms", 0))
        tip_n = float(d.get("tip_force_N", 0.0))
        gum_n = float(d.get("gum_force_N", 0.0))
        angle = float(d.get("handle_angle_deg", 0.0))
        tip_lvl = d.get("tip_level", "GREEN")
        gum_lvl = d.get("gum_level", "GREEN")
        state = d.get("imu_state", "IDLE")

        # 1. START button pressed on ESP32
        if is_active and not self.active:
            self.active = True
            self.start_ms = t_ms
            self.last_ms = t_ms
            self.last_live_post = 0.0
            self.peak_tip = 0.0
            self.peak_gum = 0.0
            self.peak_angle = 0.0
            self.amber_ms = 0
            self.red_ms = 0
            self.lever_ms = 0
            self.samples = []
            print("[Attempt] Intubation started — recording telemetry...")

        # 2. Recording ongoing frames while attempt is active
        elif is_active and self.active:
            dt_ms = max(0, t_ms - self.last_ms)
            self.last_ms = t_ms

            self.peak_tip = max(self.peak_tip, tip_n)
            self.peak_gum = max(self.peak_gum, gum_n)
            self.peak_angle = max(self.peak_angle, abs(angle))

            if tip_lvl == "RED" or gum_lvl == "RED":
                self.red_ms += dt_ms
            elif tip_lvl == "AMBER" or gum_lvl == "AMBER":
                self.amber_ms += dt_ms

            if state == "LEVER_CANDIDATE":
                self.lever_ms += dt_ms

            self.samples.append({
                "t_ms": t_ms - self.start_ms,
                "tip_N": tip_n,
                "gum_N": gum_n,
                "tube_N": float(d.get("tube_N", 0.0)),
                "angle_deg": angle,
            })

            # Sync /api/live at ~5 Hz so serial reading stays fast
            now_mono = time.time()
            if now_mono - self.last_live_post >= 0.2:
                self.last_live_post = now_mono
                try:
                    requests.post(
                        f"{SERVER_HTTP}/api/live",
                        headers=HEADERS,
                        json={
                            "mode": "feedback",
                            "tip_N": tip_n,
                            "gum_N": gum_n,
                            "tube_N": float(d.get("tube_N", 0.0)),
                            "angle_deg": angle,
                        },
                        timeout=0.15,
                    )
                except Exception:
                    pass

        # 3. END button pressed on ESP32 -> save attempt under active trainee in smartblade.db
        elif not is_active and self.active:
            self.active = False
            duration_ms = max(100, self.last_ms - self.start_ms)

            learner_code = "UNASSIGNED"
            attempt_number = self.session_attempt_num
            try:
                t_res = requests.get(f"{SERVER_HTTP}/api/active-trainee", timeout=0.5).json()
                if t_res.get("reg_number"):
                    learner_code = t_res["reg_number"]
                    past = requests.get(
                        f"{SERVER_HTTP}/api/attempts",
                        params={"learner": learner_code, "limit": 1000},
                        timeout=0.5,
                    ).json()
                    attempt_number = len(past) + 1
            except Exception:
                pass

            payload = {
                "device_id": "esp32-smartblade-01",
                "learner_code": learner_code,
                "session_id": time.strftime("%Y-%m-%d"),
                "attempt_number": attempt_number,
                "mode": "feedback",
                "duration_ms": duration_ms,
                "peak_tip_N": round(self.peak_tip, 2),
                "peak_gum_N": round(self.peak_gum, 2),
                "peak_tube_N": 0.0,
                "tube_delivered": bool(d.get("tube_delivered", False)),
                "time_over_amber_ms": self.amber_ms,
                "time_over_red_ms": self.red_ms,
                "lever_ms": self.lever_ms,
                "peak_angle_deg": round(self.peak_angle, 2),
                "outcome": "not recorded",
                "samples": self.samples,
            }

            try:
                res = requests.post(f"{SERVER_HTTP}/api/attempts", headers=HEADERS, json=payload, timeout=2)
                print(f"[DB] Saved Attempt #{attempt_number} for {learner_code} -> HTTP {res.status_code}: {res.json()}")
            except Exception as e:
                print(f"[DB] Failed to save attempt: {e}")

            self.session_attempt_num += 1


def run_bridge(port_arg: str | None = None):
    ws = connect_ws()
    recorder = AttemptRecorder()

    while True:
        port = port_arg or find_esp32_port()
        if not port:
            print("[Bridge] No ESP32 USB port found. Plug in ESP32 or pass COM port (e.g. COM3)... retrying in 2s")
            time.sleep(2)
            continue

        try:
            print(f"[Bridge] Opening serial port {port} at {BAUD_RATE} baud...")
            with serial.serial_for_url(port, baudrate=BAUD_RATE, timeout=1) as ser:
                print("[Bridge] Streaming ESP32 telemetry to 3D dashboard. Press Ctrl+C to stop.")
                while True:
                    raw_line = ser.readline().decode("utf-8", errors="ignore").strip()
                    if not raw_line:
                        continue

                    # Forward JSON telemetry lines; print human-readable summaries to console
                    if raw_line.startswith("{") and raw_line.endswith("}"):
                        try:
                            data = json.loads(raw_line)
                        except json.JSONDecodeError:
                            continue

                        if data.get("type") == "telemetry":
                            recorder.update(data)

                            angle_deg = float(data.get("handle_angle_deg", 0.0))
                            rad = math.radians(angle_deg)

                            # Enrich with pitch & quaternion for the 3D model
                            data["pitch"] = angle_deg
                            data["roll"] = 0.0
                            data["yaw"] = 0.0
                            data["w"] = round(math.cos(rad / 2.0), 4)
                            data["x"] = round(math.sin(rad / 2.0), 4)
                            data["y"] = 0.0
                            data["z"] = 0.0

                            try:
                                ws.send(json.dumps(data))
                            except Exception:
                                print("[Bridge] Lost connection to app.py. Reconnecting...")
                                ws = connect_ws()
                    else:
                        print(f"[ESP32] {raw_line}")

        except serial.SerialException as e:
            print(f"[Bridge] Serial disconnected ({e}). Reconnecting in 2s...")
            time.sleep(2)


if __name__ == "__main__":
    cli_port = sys.argv[1] if len(sys.argv) > 1 else None
    run_bridge(cli_port)