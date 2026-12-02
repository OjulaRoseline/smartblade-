# SmartBlade Sleeve — IoT & Firmware Guide
**Workstream 2: IoT (Owner: Crystal MayMay)**  
*Neonatal Intubation Challenge: Making Every Breath Count (CDIE & CIME)*

---

## 1. Hardware Pinout Map

| Component | Pin on Component | ESP32 GPIO | Notes |
|---|---|---|---|
| **MPU6050 (IMU)** | VCC | `3V3` | Power |
| | GND | `GND` | Ground |
| | SDA | `GPIO 21` | I2C Data |
| | SCL | `GPIO 22` | I2C Clock |
| **Tip Force Sensor (FSR 1)** | Pin 1 | `3V3` | Voltage Divider |
| | Pin 2 | `GPIO 34` | ADC1 (Wi-Fi safe) + $10\text{ k}\Omega$ resistor to GND (Epiglottic Lift) |
| **Gum Force Sensor (FSR 2)** | Pin 1 | `3V3` | Voltage Divider |
| | Pin 2 | `GPIO 35` | ADC1 (Wi-Fi safe) + $10\text{ k}\Omega$ resistor to GND (Maxillary Ridge Fulcrum) |
| **Tube Passage Sensor (FSR 3)** | Pin 1 | `3V3` | Voltage Divider |
| | Pin 2 | `GPIO 32` | ADC1 (Wi-Fi safe) + $10\text{ k}\Omega$ resistor to GND (Blade Guide Channel Transit) |
| **Green LED** | Anode (+) | `GPIO 23` | Via $220\ \Omega$ resistor to GND |
| **Amber LED** | Anode (+) | `GPIO 19` | Via $220\ \Omega$ resistor to GND |
| **Red LED** | Anode (+) | `GPIO 18` | Via $220\ \Omega$ resistor to GND |
| **Passive Buzzer** | (+) | `GPIO 4` | Driven via ESP32 `ledc` PWM |
| | (-) | `GND` | Ground |
| **Zero / Tare Button** | Terminal 1 | `GPIO 25` | `INPUT_PULLUP` (shorts to GND when pressed) |
| **Mode Button** | Terminal 1 | `GPIO 26` | `INPUT_PULLUP` (Toggles Feedback / Assessment) |
| **Attempt Start/End** | Terminal 1 | `GPIO 27` | `INPUT_PULLUP` (Starts / Ends recording session) |

> ⚠️ **Critical ADC Note:** Both FSR sensors are wired to **ADC1** pins (`GPIO 34` and `GPIO 35`). **Never** use ADC2 pins (`GPIO 0, 2, 4, 12, 13, 14, 15, 25, 26, 27`) for analog sensor readings because the ESP32 Wi-Fi driver shuts down ADC2 during Wi-Fi transmission!

---

## 2. Modes of Operation

1. **Feedback Mode (Training Practice):**
   - Green LED: Safe force ($< 2.0\text{ N}$).
   - Amber LED: Caution threshold ($2.0\text{ N} - 4.0\text{ N}$) + intermittent audio beep.
   - Red LED: Critical danger ($\ge 4.0\text{ N}$) + continuous urgent audio tone.
   - Telemetry: Streams real-time readings to `POST /api/live` every 200 ms.
2. **Assessment Mode (Stealth Examination):**
   - Silent and dark: LEDs and buzzer remain completely OFF.
   - Live stream disabled so learner cannot look at screen for feedback.
   - All telemetry and samples are recorded silently and uploaded upon attempt completion.

---

## 3. Wi-Fi & Server Configuration

In `firmware/smartblade_firmware.ino`:
```cpp
const char* WIFI_SSID     = "Your_Phone_Hotspot"; 
const char* WIFI_PASSWORD = "your_password";
const char* SERVER_HOST   = "http://192.168.100.15:5000"; // Laptop IP on hotspot
const char* DEVICE_KEY    = "smartblade-secret";
```

---

## 4. Testing & Verification Tool

You can test the entire pipeline on your computer before hardware is wired:

```powershell
# 1. Verify connection and scoring thresholds:
python firmware/test_iot_device.py --check

# 2. Stream 20 seconds of live telemetry to the browser (live.html):
python firmware/test_iot_device.py --live

# 3. Post a completed attempt to test scoring & charts:
python firmware/test_iot_device.py --attempt --learner L001 --mode feedback
```

---

## 5. Online Simulation (Wokwi)

The circuit can also be simulated directly in the browser on [Wokwi.com](https://wokwi.com):
- Upload `smartblade_firmware.ino`
- Load `diagram.json` and `wokwi.toml`
