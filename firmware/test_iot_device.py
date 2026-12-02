#!/usr/bin/env python3
"""
=============================================================================
SmartBlade Sleeve — IoT Verification & Hardware Bridge Tool
Workstream 2: IoT (Crystal MayMay)
=============================================================================
Usage:
  # Stream live telemetry to live.html for 15 seconds (Feedback Mode):
  python test_iot_device.py --live

  # Post a completed attempt to test the end-to-end scoring and dashboard:
  python test_iot_device.py --attempt --learner L001 --mode feedback

  # Check server connection and fetch active scoring thresholds:
  python test_iot_device.py --check
=============================================================================
"""

import sys
import time
import json
import math
import argparse
import urllib.request
import websocket
import urllib.error

DEFAULT_HOST = "http://127.0.0.1:5000"
DEFAULT_KEY  = "smartblade-secret"
ws = websocket.create_connection("ws://127.0.0.1:5000/ws/sensor")
t = 0.0
def post_json(url, payload, key=DEFAULT_KEY):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "X-Device-Key": key
        }
    )
    with urllib.request.urlopen(req) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))

def get_json(url):
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))

def cmd_check(host):
    print(f"[*] Checking connection to SmartBlade server at: {host}")
    try:
        status, cfg = get_json(f"{host}/api/config")
        print(f"[OK] Connected successfully! HTTP {status}")
        print(f"[OK] Active Config Version: v{cfg.get('version')}")
        print(f"     - Amber Threshold: {cfg['thresholds']['amber_N']} N")
        print(f"     - Red Threshold:   {cfg['thresholds']['red_N']} N")
        print(f"     - Target Time:     {cfg['thresholds']['time_full_s']} s")
        return True
    except Exception as e:
        print(f"[FAIL] Failed to connect: {e}")
        return False

def cmd_live_stream(host, duration_sec=20):
    print(f"[*] Streaming live telemetry to {host}/api/live for {duration_sec}s...")
    print("    Open 'http://127.0.0.1:5000/static/live.html' in your browser to watch!")
    
    start = time.time()
    t = 0.0
    while time.time() - start < duration_sec:
        elapsed = time.time() - start
        # Simulate realistic neonatal laryngoscopy force profile
        # Smooth lift with slight variance
        tip_force = max(0.2, 1.6 + 0.8 * math.sin(t * 0.8))
        gum_force = max(0.05, 0.4 + 0.3 * math.sin(t * 0.5))
        # Tube slides through channel midway through procedure
        tube_force = 0.85 if (8.0 <= elapsed <= 14.0) else 0.05
        angle_deg = 20.0 + 12.0 * math.sin(t * 0.4)

        payload = {
            "mode": "feedback",
            "tip_N": round(tip_force, 2),
            "gum_N": round(gum_force, 2),
            "tube_N": round(tube_force, 2),
            "angle_deg": round(angle_deg, 1)
        }
        try:
            status, res = post_json(f"{host}/api/live", payload)
            sys.stdout.write(f"\r[LIVE {elapsed:4.1f}s] Tip: {tip_force:.2f}N | Gum: {gum_force:.2f}N | Tube: {tube_force:.2f}N | Angle: {angle_deg:.1f} deg")
            sys.stdout.flush()
        except Exception as e:
            print(f"\n[!] Live stream error: {e}")
            break
        time.sleep(0.2)
        t += 0.2
    print("\n[OK] Live telemetry stream ended.")

def cmd_post_attempt(host, learner_code="L001", mode="feedback", duration_sec=18.5):
    print(f"[*] Generating and posting real attempt for Learner {learner_code} ({mode} mode)...")
    
    dur_ms = int(duration_sec * 1000)
    samples = []
    
    num_samples = int(duration_sec * 10) # 10 Hz sampling
    peak_tip = 0.0
    peak_gum = 0.0
    peak_tube = 0.0
    peak_angle = 0.0
    time_amber = 0
    time_red = 0
    lever_ms = 0

    for i in range(num_samples):
        t_ms = i * 100
        progress = i / num_samples
        
        # Parabolic insertion and lift curve
        tip_N = max(0.1, 2.5 * math.sin(progress * math.pi) + 0.1 * math.sin(i * 0.5))
        gum_N = max(0.05, 0.6 * math.sin(progress * math.pi * 0.7))
        # Tube advances between 55% and 85% of procedure
        tube_N = max(0.02, 0.95 * math.sin((progress - 0.55) / 0.3 * math.pi)) if 0.55 <= progress <= 0.85 else 0.02
        angle = max(5.0, 32.0 * math.sin(progress * math.pi * 0.85))

        if tip_N > peak_tip: peak_tip = tip_N
        if gum_N > peak_gum: peak_gum = gum_N
        if tube_N > peak_tube: peak_tube = tube_N
        if angle > peak_angle: peak_angle = angle

        if tip_N >= 4.0 or gum_N >= 4.0:
            time_red += 100
            time_amber += 100
        elif tip_N >= 2.0 or gum_N >= 2.0:
            time_amber += 100

        if gum_N >= 2.0:
            lever_ms += 100

        samples.append({
            "t_ms": t_ms,
            "tip_N": round(tip_N, 2),
            "gum_N": round(gum_N, 2),
            "tube_N": round(tube_N, 2),
            "angle_deg": round(angle, 1)
        })

    payload = {
        "device_id": "esp32-blade-01",
        "learner_code": learner_code,
        "session_id": "S101",
        "attempt_number": int(time.time()) % 1000,
        "mode": mode,
        "duration_ms": dur_ms,
        "peak_tip_N": round(peak_tip, 2),
        "peak_gum_N": round(peak_gum, 2),
        "peak_tube_N": round(peak_tube, 2),
        "tube_delivered": 1,
        "time_over_amber_ms": time_amber,
        "time_over_red_ms": time_red,
        "lever_ms": lever_ms,
        "peak_angle_deg": round(peak_angle, 1),
        "outcome": "success",
        "samples": samples
    }

    try:
        status, resp = post_json(f"{host}/api/attempts", payload)
        print(f"[OK] Attempt uploaded successfully! HTTP {status}")
        print(f"     - Attempt ID:    #{resp.get('id')}")
        print(f"     - Total Score:   {resp.get('total_score')}%")
        print(f"     - Force Score:   {resp.get('force_score')}%")
        print(f"     - Angle Score:   {resp.get('angle_score')}%")
        print(f"     - Time Score:    {resp.get('time_score')}%")
        print(f"\nView the report at: {host}/static/attempt.html?id={resp.get('id')}")
    except Exception as e:
        print(f"[FAIL] Failed to post attempt: {e}")

def main():
    parser = argparse.ArgumentParser(description="SmartBlade IoT Test Utility")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Server host URL")
    parser.add_argument("--check", action="store_true", help="Check server connectivity and config")
    parser.add_argument("--live", action="store_true", help="Stream live telemetry to /api/live")
    parser.add_argument("--attempt", action="store_true", help="Post a completed attempt payload")
    parser.add_argument("--learner", default="L001", help="Learner code for attempt")
    parser.add_argument("--mode", default="feedback", choices=["feedback", "assessment"], help="Attempt mode")
    parser.add_argument("--duration", type=float, default=18.5, help="Attempt duration in seconds")

    args = parser.parse_args()

    if args.check:
        cmd_check(args.host)
    elif args.live:
        cmd_live_stream(args.host, duration_sec=args.duration if args.duration != 18.5 else 20)
    elif args.attempt:
        cmd_post_attempt(args.host, learner_code=args.learner, mode=args.mode, duration_sec=args.duration)
    else:
        # Default run: check server and show usage
        cmd_check(args.host)
        print("\nReady! Try running:")
        print("  python test_iot_device.py --live        # Stream real-time telemetry to live.html")
        print("  python test_iot_device.py --attempt     # Post an attempt to test scoring & charts")
while True:
    pitch_rad = math.sin(t) * 0.45
    # Convert pitch rotation to quaternion (w, x, y, z)
    w = math.cos(pitch_rad / 2)
    y = math.sin(pitch_rad / 2)

    payload = {
        "w": round(w, 4),
        "x": 0.0,
        "y": round(y, 4),
        "z": 0.0,
        "pitch": round(math.degrees(pitch_rad), 1),
        "roll": 0.0,
        "yaw": 0.0,
    }
    ws.send(json.dumps(payload))
    t += 0.05
    time.sleep(0.02)  # 50 Hz
if __name__ == "__main__":
    main()
