/* ==============================================================================
 * SmartBlade Sleeve — ESP32 Firmware
 * Workstream 2: IoT (Crystal MayMay)
 * Neonatal Intubation Challenge: Making Every Breath Count
 * ==============================================================================
 * Hardware Pin Mapping:
 *   - MPU6050 IMU:       SDA -> GPIO 21, SCL -> GPIO 22 (I2C)
 *   - Tip Force Sensor:  GPIO 34 (ADC1 - Safe with Wi-Fi)
 *   - Gum Force Sensor:  GPIO 35 (ADC1 - Safe with Wi-Fi)
 *   - Green LED:         GPIO 23 (via 220 Ohm resistor)
 *   - Amber LED:         GPIO 19 (via 220 Ohm resistor)
 *   - Red LED:           GPIO 18 (via 220 Ohm resistor)
 *   - Passive Buzzer:    GPIO 4  (PWM ledc audio alert)
 *   - Zero/Tare Button:  GPIO 25 (INPUT_PULLUP to GND)
 *   - Mode Button:       GPIO 26 (INPUT_PULLUP to GND) [Feedback vs Assessment]
 *   - Attempt Button:    GPIO 27 (INPUT_PULLUP to GND) [Start / Stop Attempt]
 * ==============================================================================
 */

#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <ArduinoJson.h>

// ---------------- CONFIGURATION ----------------
const char* WIFI_SSID     = "SmartBlade_Hotspot"; // Replace with your phone hotspot or venue Wi-Fi
const char* WIFI_PASSWORD = "password123";
const char* SERVER_HOST   = "http://192.168.100.15:5000"; // Replace with server laptop IP
const char* DEVICE_KEY    = "smartblade-secret";
const char* DEVICE_ID     = "esp32-blade-01";

// Pin Definitions
#define PIN_TIP_SENSOR   34 // FSR 1: Vallecula / Epiglottic Lift Force
#define PIN_GUM_SENSOR   35 // FSR 2: Maxillary Gum Ridge / Fulcrum Force
#define PIN_TUBE_SENSOR  32 // FSR 3: Tube Passage Channel (Transit & Delivery)
#define PIN_LED_GREEN    23
#define PIN_LED_AMBER    19
#define PIN_LED_RED      18
#define PIN_BUZZER       4
#define PIN_BTN_ZERO     25
#define PIN_BTN_MODE     26
#define PIN_BTN_ATTEMPT  27

// MPU6050 I2C Address
#define MPU_ADDR 0x68

// Buzzer PWM channel
#define BUZZER_CHANNEL 0
#define BUZZER_FREQ    2000
#define BUZZER_RES     8

// Clinical Defaults (Overridden by server /api/config)
float thresh_amber_N   = 2.0;
float thresh_red_N     = 4.0;
int   config_version   = 1;

// Device State
enum Mode { MODE_FEEDBACK, MODE_ASSESSMENT };
Mode currentMode = MODE_FEEDBACK;

bool attemptActive = false;
unsigned long attemptStartTime = 0;
unsigned long lastSampleTime = 0;
unsigned long lastLivePostTime = 0;

// Tare / Zeroing offsets (raw ADC counts)
int tareTip = 0;
int tareGum = 0;
int tareTube = 0;
float angleOffset = 0.0;

// Attempt Aggregates
int attemptNumber = 1;
char learnerCode[16] = "L001";
char sessionId[16]   = "S101";

float peakTip_N = 0.0;
float peakGum_N = 0.0;
float peakTube_N = 0.0;
bool  tubeDelivered = false;
float peakAngle_deg = 0.0;
unsigned long timeOverAmber_ms = 0;
unsigned long timeOverRed_ms   = 0;
unsigned long lever_ms         = 0;

// In-memory sample buffer (recording up to 300 samples @ 10 Hz = 30 seconds)
struct Sample {
  uint16_t t_ms;
  float tip_N;
  float gum_N;
  float tube_N;
  float angle_deg;
};
#define MAX_SAMPLES 300
Sample samples[MAX_SAMPLES];
int sampleCount = 0;

// ---------------- CALIBRATION HELPER ----------------
// Convert raw ADC count (12-bit, 0-4095) above tare to Newtons
// Calibration equation: N = slope * (counts)
// Based on calibration jig round A (known masses: 50g-500g -> 0.49N-4.9N)
float adcToNewtons(int raw, int tare) {
  int counts = raw - tare;
  if (counts < 15) return 0.0; // Noise deadband
  // Typical FSR 10k divider response (adjust with empirical jig values):
  float N = (float)counts * 0.0022;
  return max(0.0f, N);
}

// ---------------- MPU6050 HELPER ----------------
void initMPU() {
  Wire.begin(21, 22);
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x6B); // PWR_MGMT_1
  Wire.write(0);    // Wake up
  Wire.endTransmission(true);
}

float readBladeAngle() {
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x3B); // Starting from ACCEL_XOUT_H
  Wire.endTransmission(false);
  Wire.requestFrom((uint8_t)MPU_ADDR, (uint8_t)6, (uint8_t)true);

  if (Wire.available() >= 6) {
    int16_t AcX = Wire.read() << 8 | Wire.read();
    int16_t AcY = Wire.read() << 8 | Wire.read();
    int16_t AcZ = Wire.read() << 8 | Wire.read();

    // Calculate pitch angle in degrees relative to vertical
    float ax = (float)AcX;
    float ay = (float)AcY;
    float az = (float)AcZ;
    float pitch = atan2(-ax, sqrt(ay * ay + az * az)) * 180.0 / PI;
    return pitch - angleOffset;
  }
  return 0.0;
}

// ---------------- LED & BUZZER FEEDBACK ----------------
void setFeedbackOutputs(float tip_N, float gum_N) {
  if (currentMode == MODE_ASSESSMENT) {
    // Assessment mode is silent and dark (stealth test)
    digitalWrite(PIN_LED_GREEN, LOW);
    digitalWrite(PIN_LED_AMBER, LOW);
    digitalWrite(PIN_LED_RED, LOW);
    ledcWrite(BUZZER_CHANNEL, 0);
    return;
  }

  float maxF = max(tip_N, gum_N);

  if (maxF >= thresh_red_N) {
    digitalWrite(PIN_LED_GREEN, LOW);
    digitalWrite(PIN_LED_AMBER, LOW);
    digitalWrite(PIN_LED_RED, HIGH);
    ledcWriteTone(BUZZER_CHANNEL, 2500); // Continuous urgent high tone
  } else if (maxF >= thresh_amber_N) {
    digitalWrite(PIN_LED_GREEN, LOW);
    digitalWrite(PIN_LED_AMBER, HIGH);
    digitalWrite(PIN_LED_RED, LOW);
    // Beep intermittently at 1500 Hz
    if ((millis() / 150) % 2 == 0) {
      ledcWriteTone(BUZZER_CHANNEL, 1500);
    } else {
      ledcWrite(BUZZER_CHANNEL, 0);
    }
  } else {
    digitalWrite(PIN_LED_GREEN, HIGH);
    digitalWrite(PIN_LED_AMBER, LOW);
    digitalWrite(PIN_LED_RED, LOW);
    ledcWrite(BUZZER_CHANNEL, 0);
  }
}

// ---------------- SERVER SYNC ----------------
void fetchConfig() {
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  String url = String(SERVER_HOST) + "/api/config";
  http.begin(url);
  int code = http.GET();
  if (code == 200) {
    String payload = http.getString();
    DynamicJsonDocument doc(1024);
    if (deserializeJson(doc, payload) == DeserializationError::Ok) {
      config_version = doc["version"] | 1;
      thresh_amber_N = doc["thresholds"]["amber_N"] | 2.0;
      thresh_red_N   = doc["thresholds"]["red_N"] | 4.0;
      Serial.printf("[CONFIG] Synced v%d (Amber: %.1f N, Red: %.1f N)\n", config_version, thresh_amber_N, thresh_red_N);
    }
  }
  http.end();
}

void postLiveTelemetry(float tip_N, float gum_N, float tube_N, float angle_deg) {
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  String url = String(SERVER_HOST) + "/api/live";
  http.begin(url);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);

  StaticJsonDocument<256> doc;
  doc["mode"]      = (currentMode == MODE_FEEDBACK) ? "feedback" : "assessment";
  doc["tip_N"]     = round(tip_N * 100.0) / 100.0;
  doc["gum_N"]     = round(gum_N * 100.0) / 100.0;
  doc["tube_N"]    = round(tube_N * 100.0) / 100.0;
  doc["angle_deg"] = round(angle_deg * 10.0) / 10.0;

  String json;
  serializeJson(doc, json);
  http.POST(json);
  http.end();
}

void postAttemptData() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("[ATTEMPT] Wi-Fi offline. Save attempt to local queue.");
    return;
  }

  HTTPClient http;
  String url = String(SERVER_HOST) + "/api/attempts";
  http.begin(url);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_KEY);

  // Dynamic document to hold complete attempt payload + sample stream
  DynamicJsonDocument doc(16384);
  doc["device_id"]           = DEVICE_ID;
  doc["learner_code"]        = learnerCode;
  doc["session_id"]          = sessionId;
  doc["attempt_number"]      = attemptNumber++;
  doc["mode"]                = (currentMode == MODE_FEEDBACK) ? "feedback" : "assessment";
  doc["config_version"]      = config_version;
  doc["duration_ms"]         = millis() - attemptStartTime;
  doc["peak_tip_N"]          = round(peakTip_N * 100.0) / 100.0;
  doc["peak_gum_N"]          = round(peakGum_N * 100.0) / 100.0;
  doc["peak_tube_N"]         = round(peakTube_N * 100.0) / 100.0;
  doc["tube_delivered"]      = tubeDelivered;
  doc["time_over_amber_ms"]  = timeOverAmber_ms;
  doc["time_over_red_ms"]    = timeOverRed_ms;
  doc["lever_ms"]            = lever_ms;
  doc["peak_angle_deg"]      = round(peakAngle_deg * 10.0) / 10.0;
  doc["outcome"]             = "not recorded";

  JsonArray jsonSamples = doc.createNestedArray("samples");
  for (int i = 0; i < sampleCount; i++) {
    JsonObject s = jsonSamples.createNestedObject();
    s["t_ms"]      = samples[i].t_ms;
    s["tip_N"]     = round(samples[i].tip_N * 100.0) / 100.0;
    s["gum_N"]     = round(samples[i].gum_N * 100.0) / 100.0;
    s["tube_N"]    = round(samples[i].tube_N * 100.0) / 100.0;
    s["angle_deg"] = round(samples[i].angle_deg * 10.0) / 10.0;
  }

  String json;
  serializeJson(doc, json);
  int httpCode = http.POST(json);
  if (httpCode >= 200 && httpCode < 300) {
    Serial.printf("[ATTEMPT] Successfully uploaded attempt #%d (Code %d)\n", attemptNumber - 1, httpCode);
  } else {
    Serial.printf("[ATTEMPT] Upload failed with code %d\n", httpCode);
  }
  http.end();
}

// ---------------- SETUP ----------------
void setup() {
  Serial.begin(115200);
  Serial.println("\n--- SmartBlade Sleeve Initializing ---");

  // Pin modes
  pinMode(PIN_LED_GREEN, OUTPUT);
  pinMode(PIN_LED_AMBER, OUTPUT);
  pinMode(PIN_LED_RED, OUTPUT);
  pinMode(PIN_BTN_ZERO, INPUT_PULLUP);
  pinMode(PIN_BTN_MODE, INPUT_PULLUP);
  pinMode(PIN_BTN_ATTEMPT, INPUT_PULLUP);

  // Initialize Buzzer PWM
  ledcSetup(BUZZER_CHANNEL, BUZZER_FREQ, BUZZER_RES);
  ledcAttachPin(PIN_BUZZER, BUZZER_CHANNEL);

  // Startup LED sequence
  digitalWrite(PIN_LED_GREEN, HIGH); delay(150);
  digitalWrite(PIN_LED_AMBER, HIGH); delay(150);
  digitalWrite(PIN_LED_RED, HIGH);   delay(150);
  digitalWrite(PIN_LED_GREEN, LOW);
  digitalWrite(PIN_LED_AMBER, LOW);
  digitalWrite(PIN_LED_RED, LOW);

  // Init MPU6050
  initMPU();

  // Baseline tare
  tareTip = analogRead(PIN_TIP_SENSOR);
  tareGum = analogRead(PIN_GUM_SENSOR);
  angleOffset = readBladeAngle();

  // Wi-Fi Connection
  Serial.printf("Connecting to Wi-Fi '%s'...", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  int retries = 0;
  while (WiFi.status() != WL_CONNECTED && retries < 15) {
    delay(500);
    Serial.print(".");
    retries++;
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("\n[WiFi] Connected! IP: " + WiFi.localIP().toString());
    fetchConfig();
  } else {
    Serial.println("\n[WiFi] Failed to connect. Running in offline mode.");
  }
}

// ---------------- MAIN LOOP ----------------
void loop() {
  unsigned long now = millis();

  // 1. Zero Button Check (Short press)
  if (digitalRead(PIN_BTN_ZERO) == LOW) {
    delay(50); // Debounce
    if (digitalRead(PIN_BTN_ZERO) == LOW) {
      tareTip = analogRead(PIN_TIP_SENSOR);
      tareGum = analogRead(PIN_GUM_SENSOR);
      angleOffset += readBladeAngle();
      Serial.println("[ZERO] Tare set: Sensors and IMU zeroed.");
      // Confirmation beep
      ledcWriteTone(BUZZER_CHANNEL, 1800); delay(100); ledcWrite(BUZZER_CHANNEL, 0);
      while (digitalRead(PIN_BTN_ZERO) == LOW); // Wait for release
    }
  }

  // 2. Mode Button Check (Feedback vs Assessment)
  if (digitalRead(PIN_BTN_MODE) == LOW) {
    delay(50);
    if (digitalRead(PIN_BTN_MODE) == LOW) {
      currentMode = (currentMode == MODE_FEEDBACK) ? MODE_ASSESSMENT : MODE_FEEDBACK;
      Serial.println((currentMode == MODE_FEEDBACK) ? "[MODE] Switched to FEEDBACK mode" : "[MODE] Switched to ASSESSMENT mode");
      // Double beep for assessment mode, single long for feedback
      if (currentMode == MODE_FEEDBACK) {
        digitalWrite(PIN_LED_GREEN, HIGH);
        ledcWriteTone(BUZZER_CHANNEL, 2000); delay(200); ledcWrite(BUZZER_CHANNEL, 0);
        digitalWrite(PIN_LED_GREEN, LOW);
      } else {
        digitalWrite(PIN_LED_AMBER, HIGH);
        ledcWriteTone(BUZZER_CHANNEL, 1000); delay(100); ledcWrite(BUZZER_CHANNEL, 0); delay(100);
        ledcWriteTone(BUZZER_CHANNEL, 1000); delay(100); ledcWrite(BUZZER_CHANNEL, 0);
        digitalWrite(PIN_LED_AMBER, LOW);
      }
      while (digitalRead(PIN_BTN_MODE) == LOW);
    }
  }

  // 3. Attempt Start / Stop Button
  if (digitalRead(PIN_BTN_ATTEMPT) == LOW) {
    delay(50);
    if (digitalRead(PIN_BTN_ATTEMPT) == LOW) {
      attemptActive = !attemptActive;
      if (attemptActive) {
        // Start Attempt
        attemptStartTime = now;
        sampleCount = 0;
        peakTip_N = 0.0;
        peakGum_N = 0.0;
        peakAngle_deg = 0.0;
        timeOverAmber_ms = 0;
        timeOverRed_ms = 0;
        lever_ms = 0;
        Serial.println("\n>>> [ATTEMPT] Started! Recording telemetry...");
        ledcWriteTone(BUZZER_CHANNEL, 2200); delay(100); ledcWrite(BUZZER_CHANNEL, 0);
      } else {
        // Stop Attempt
        Serial.println("\n<<< [ATTEMPT] Finished! Processing and sending to server...");
        ledcWriteTone(BUZZER_CHANNEL, 1600); delay(250); ledcWrite(BUZZER_CHANNEL, 0);
        setFeedbackOutputs(0, 0);
        postAttemptData();
      }
      while (digitalRead(PIN_BTN_ATTEMPT) == LOW);
    }
  }

  // 4. Read Sensors
  int rawTip  = analogRead(PIN_TIP_SENSOR);
  int rawGum  = analogRead(PIN_GUM_SENSOR);
  int rawTube = analogRead(PIN_TUBE_SENSOR);
  float tip_N  = adcToNewtons(rawTip, tareTip);
  float gum_N  = adcToNewtons(rawGum, tareGum);
  float tube_N = adcToNewtons(rawTube, tareTube);
  float angle_deg = abs(readBladeAngle());

  // 5. Active Attempt Sampling (10 Hz = 100ms interval)
  if (attemptActive) {
    setFeedbackOutputs(tip_N, gum_N);

    // Track aggregates
    if (tip_N > peakTip_N) peakTip_N = tip_N;
    if (gum_N > peakGum_N) peakGum_N = gum_N;
    if (tube_N > peakTube_N) peakTube_N = tube_N;
    if (tube_N >= 0.25) tubeDelivered = true;
    if (angle_deg > peakAngle_deg) peakAngle_deg = angle_deg;

    float maxF = max(tip_N, gum_N);
    unsigned long dt = (lastSampleTime > 0) ? (now - lastSampleTime) : 100;
    if (maxF >= thresh_red_N) {
      timeOverRed_ms += dt;
      timeOverAmber_ms += dt;
    } else if (maxF >= thresh_amber_N) {
      timeOverAmber_ms += dt;
    }

    // Lever condition: gum force active with significant blade tilt
    if (gum_N >= thresh_amber_N || (gum_N > 1.0 && angle_deg > 30.0)) {
      lever_ms += dt;
    }

    // Sample logging at 10 Hz
    if (now - lastSampleTime >= 100) {
      lastSampleTime = now;
      if (sampleCount < MAX_SAMPLES) {
        samples[sampleCount].t_ms     = (uint16_t)(now - attemptStartTime);
        samples[sampleCount].tip_N    = tip_N;
        samples[sampleCount].gum_N    = gum_N;
        samples[sampleCount].tube_N   = tube_N;
        samples[sampleCount].angle_deg = angle_deg;
        sampleCount++;
      }
    }

    // Send Live telemetry every 200ms (Feedback mode only)
    if (currentMode == MODE_FEEDBACK && (now - lastLivePostTime >= 200)) {
      lastLivePostTime = now;
      postLiveTelemetry(tip_N, gum_N, tube_N, angle_deg);
    }
  } else {
    // Idle: LEDs off
    setFeedbackOutputs(0, 0);
  }

  delay(20);
}
