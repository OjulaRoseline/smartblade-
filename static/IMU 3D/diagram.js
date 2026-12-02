import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

const container = document.getElementById("viewport3d");
const statusText = document.getElementById("statusText");
const pitchVal = document.getElementById("pitchVal");
const rollVal = document.getElementById("rollVal");
const yawVal = document.getElementById("yawVal");

// =====================================================
// A. TOP-RIGHT NAVBAR BADGE & TRAINEE / INTUBATION UI
// =====================================================

function mountTopRightTraineeBadge() {
  const header = document.querySelector("header, nav, .topbar, .navbar") || document.body.firstElementChild;
  if (!header) return null;

  const badge = document.createElement("div");
  badge.id = "topRightTraineeBadge";
  badge.className = "navbar-trainee-badge";
  badge.innerHTML = `
    <span class="navbar-trainee-dot"></span>
    <span id="topRightTraineeText">No Active Trainee</span>
  `;

  const rightContainer = header.querySelector("div:last-child, nav") || header;
  rightContainer.appendChild(badge);
  return badge;
}

const topRightBadge = mountTopRightTraineeBadge();
const topRightTraineeText = document.getElementById("topRightTraineeText");

const traineeBar = document.createElement("div");
traineeBar.className = "trainee-checkin-bar";
traineeBar.innerHTML = `
  <div class="trainee-inputs">
    <strong style="font-size:13px;color:#0f172a;">Active Trainee:</strong>
    <input id="traineeNameInput" type="text" placeholder="Full Name (e.g. Jane Wanjiku)" />
    <input id="traineeRegInput" type="text" placeholder="Reg No. (e.g. EN201-0452/2024)" />
    <button id="saveTraineeBtn" class="btn-trainee" type="button">Set Active Trainee</button>
  </div>
  <span id="traineeSavedHint" style="font-size:12px;color:#64748b;">Enter details before starting turn</span>
`;

const intubationBanner = document.createElement("div");
intubationBanner.id = "intubationBanner";
intubationBanner.className = "intubation-banner";
intubationBanner.innerHTML = `
  <span id="intubationStatusLabel">⏸ STANDBY — Waiting for Intubation to Start</span>
  <span id="intubationTimer" class="intubation-timer">0.0 s</span>
`;

if (container && container.parentNode) {
  container.parentNode.insertBefore(traineeBar, container);
  container.parentNode.insertBefore(intubationBanner, container);
}

const traineeNameInput = document.getElementById("traineeNameInput");
const traineeRegInput = document.getElementById("traineeRegInput");
const saveTraineeBtn = document.getElementById("saveTraineeBtn");
const traineeSavedHint = document.getElementById("traineeSavedHint");
const intubationStatusLabel = document.getElementById("intubationStatusLabel");
const intubationTimer = document.getElementById("intubationTimer");

let isIntubating = false;
let localStartTime = null;

function applyTraineeDisplay(name, reg) {
  if (!topRightBadge || !topRightTraineeText) return;
  if (name || reg) {
    const label = name && reg ? `${name} (${reg})` : name || reg;
    topRightTraineeText.textContent = isIntubating ? `Intubating: ${label}` : `Trainee: ${label}`;
    topRightBadge.classList.add("active");
    topRightBadge.classList.toggle("intubating", isIntubating);
  } else {
    topRightTraineeText.textContent = isIntubating ? "Intubating: Unassigned Trainee" : "No Active Trainee";
    topRightBadge.classList.remove("active");
    topRightBadge.classList.toggle("intubating", isIntubating);
  }
}

async function saveTrainee(name, reg) {
  localStorage.setItem("smartblade_trainee_name", name);
  localStorage.setItem("smartblade_trainee_reg", reg);
  applyTraineeDisplay(name, reg);
  traineeSavedHint.textContent = name || reg ? "Active on top-right & linked to DB" : "Cleared";

  try {
    await fetch("/api/active-trainee", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, reg_number: reg }),
    });
  } catch (_) {}
}

saveTraineeBtn?.addEventListener("click", () => {
  saveTrainee(traineeNameInput.value.trim(), traineeRegInput.value.trim());
});

(async function initTrainee() {
  const savedName = localStorage.getItem("smartblade_trainee_name") || "";
  const savedReg = localStorage.getItem("smartblade_trainee_reg") || "";
  if (savedName || savedReg) {
    traineeNameInput.value = savedName;
    traineeRegInput.value = savedReg;
    saveTrainee(savedName, savedReg);
  } else {
    try {
      const res = await fetch("/api/active-trainee");
      const data = await res.json();
      if (data.name || data.reg_number) {
        traineeNameInput.value = data.name || "";
        traineeRegInput.value = data.reg_number || "";
        applyTraineeDisplay(data.name || "", data.reg_number || "");
      }
    } catch (_) {}
  }
})();

function updateIntubationBanner(intubInfo) {
  if (!intubInfo) return;
  const event = intubInfo.event;

  if (event === "STARTED" || event === "ACTIVE") {
    if (!isIntubating) {
      isIntubating = true;
      localStartTime = performance.now();
    }
    intubationBanner.className = "intubation-banner started";
    const startStr = intubInfo.started_at ? ` at ${intubInfo.started_at}` : "";
    intubationStatusLabel.textContent = `● INTUBATION STARTED${startStr} — In Progress`;
    applyTraineeDisplay(traineeNameInput.value.trim(), traineeRegInput.value.trim());
  } else if (event === "ENDED" && isIntubating) {
    isIntubating = false;
    localStartTime = null;
    intubationBanner.className = "intubation-banner ended";
    const endStr = intubInfo.ended_at ? ` at ${intubInfo.ended_at}` : "";
    const dur = Number(intubInfo.duration_s || 0).toFixed(1);
    intubationStatusLabel.textContent = `■ INTUBATION ENDED${endStr} — Total Time: ${dur} s`;
    intubationTimer.textContent = `${dur} s`;
    applyTraineeDisplay(traineeNameInput.value.trim(), traineeRegInput.value.trim());
  }
}

// =====================================================
// B. CLINICAL STUDIO 3D SCENE & METALLIC ENVIRONMENT
// =====================================================

const scene = new THREE.Scene();
scene.background = new THREE.Color(0xf1f5f9);

const width = container.clientWidth || 780;
const height = container.clientHeight || 450;

const camera = new THREE.PerspectiveCamera(36, width / height, 0.1, 100);
// Front-three-quarter perspective matching the sagittal clinical view
camera.position.set(0.28, 0.22, 2.95);

const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setSize(width, height);
renderer.setPixelRatio(window.devicePixelRatio);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFSoftShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
container.appendChild(renderer.domElement);

const pmremGenerator = new THREE.PMREMGenerator(renderer);
scene.environment = pmremGenerator.fromScene(new RoomEnvironment(), 0.04).texture;
scene.environmentIntensity = 0.65;

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.target.set(0.08, -0.05, 0.0);

// Studio Lighting
scene.add(new THREE.HemisphereLight(0xffffff, 0xcbd5e1, 0.95));

const keyLight = new THREE.DirectionalLight(0xffffff, 1.45);
keyLight.position.set(2.5, 5.0, 3.8);
keyLight.castShadow = true;
keyLight.shadow.mapSize.set(1024, 1024);
keyLight.shadow.bias = -0.0005;
scene.add(keyLight);

const rimLight = new THREE.DirectionalLight(0xe0f2fe, 0.75);
rimLight.position.set(-3.0, 2.0, -2.5);
scene.add(rimLight);

// Reference Floor Plane below the hanging tip
const floor = new THREE.Mesh(
  new THREE.PlaneGeometry(14, 14),
  new THREE.ShadowMaterial({ opacity: 0.12 })
);
floor.rotation.x = -Math.PI / 2;
floor.position.y = -0.95;
floor.receiveShadow = true;
scene.add(floor);

const grid = new THREE.GridHelper(8, 20, 0xcbd5e1, 0xe2e8f0);
grid.position.y = -0.951;
scene.add(grid);

// =====================================================
// C. SAGITTAL MACINTOSH LARYNGOSCOPE BUILDER
// =====================================================

function createStainlessKnurlTexture() {
  const canvas = document.createElement("canvas");
  canvas.width = 256;
  canvas.height = 256;
  const ctx = canvas.getContext("2d");

  ctx.fillStyle = "#808080";
  ctx.fillRect(0, 0, 256, 256);

  for (let x = 0; x < 256; x += 6) {
    ctx.fillStyle = x % 12 === 0 ? "#b8b8b8" : "#585858";
    ctx.fillRect(x, 0, 2, 256);
  }

  ctx.strokeStyle = "rgba(220, 220, 220, 0.25)";
  ctx.lineWidth = 1;
  for (let i = -256; i < 512; i += 8) {
    ctx.beginPath();
    ctx.moveTo(i, 0);
    ctx.lineTo(i + 256, 256);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(i + 256, 0);
    ctx.lineTo(i, 256);
    ctx.stroke();
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(4, 3);
  return tex;
}

// Builds the curved Macintosh blade sweeping down-left from the top hinge apex (0,0,0)
function buildArchMacintoshBlade(material) {
  const segments = 52;
  const ringPts = 10;
  const positions = [];
  const indices = [];

  for (let i = 0; i <= segments; i++) {
    const t = i / segments; // 0 = hinge apex, 1 = downward-pointing distal tip

    // Spine curve in XY plane: starts going down-left, curves steeper downward toward tip
    const cx = -1.04 * t + 0.31 * t * t;
    const cy = -0.44 * t - 0.86 * t * t;

    // Tangent & outward normal (pointing up-left toward convex back of blade)
    const tx = -1.04 + 0.62 * t;
    const ty = -0.44 - 1.72 * t;
    const tLen = Math.hypot(tx, ty) || 1;
    const nx = -ty / tLen; // Points up-left (convex back)
    const ny = tx / tLen;

    // Taper width (Z), flange depth (along -n), and lip toward the tip
    const halfZ = THREE.MathUtils.lerp(0.145, 0.068, Math.pow(t, 1.25));
    const flangeD = THREE.MathUtils.lerp(0.19, 0.036, Math.pow(t, 1.35));
    const lipZ = THREE.MathUtils.lerp(0.075, 0.018, Math.pow(t, 1.1));
    const thick = 0.022;

    // Cross-section in local (n, z) coordinates:
    // +n is the smooth outer/upper-left spatula back; -n extends inward/down-right for the tongue flange
    const profileNZ = [
      [0.0, -halfZ + 0.015],                  // 0: Outer upper-left rounded corner
      [0.0, halfZ - 0.012],                   // 1: Outer front spatula edge
      [-thick * 0.5, halfZ],                  // 2: Rounded front spatula rim
      [-thick, halfZ - 0.012],                // 3: Inner front spatula face
      [-thick, -halfZ + thick],               // 4: Inner trough corner
      [-flangeD + thick, -halfZ + thick],     // 5: Inner flange corner under lip
      [-flangeD + thick, -halfZ + lipZ],      // 6: Inner edge of overhanging lip
      [-flangeD, -halfZ + lipZ],              // 7: Outer edge of overhanging lip
      [-flangeD, -halfZ + 0.012],             // 8: Rounded inner flange crest
      [-0.015, -halfZ],                       // 9: Outer back flange wall
    ];

    for (const [pn, pz] of profileNZ) {
      positions.push(cx + pn * nx, cy + pn * ny, pz);
    }

    if (i < segments) {
      const rowA = i * ringPts;
      const rowB = (i + 1) * ringPts;
      for (let s = 0; s < ringPts; s++) {
        const nextS = (s + 1) % ringPts;
        indices.push(rowA + s, rowB + s, rowB + nextS);
        indices.push(rowA + s, rowB + nextS, rowA + nextS);
      }
    }
  }

  // Cap hinge heel (i = 0)
  for (let s = 1; s < ringPts - 1; s++) {
    indices.push(0, s + 1, s);
  }

  // Cap distal tip (i = segments)
  const tipOffset = segments * ringPts;
  for (let s = 1; s < ringPts - 1; s++) {
    indices.push(tipOffset, tipOffset + s, tipOffset + s + 1);
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geo.setIndex(indices);
  geo.computeVertexNormals();

  const mesh = new THREE.Mesh(geo, material);
  mesh.castShadow = true;
  mesh.receiveShadow = true;
  return mesh;
}

// Pivot elevated so the arched laryngoscope hovers cleanly above the grid
const scopePivot = new THREE.Group();
scopePivot.position.set(0.0, 0.65, 0.0);
scene.add(scopePivot);

let ledMaterial = null;
let tipLight = null;

function buildReferencePoseLaryngoscope() {
  const scope = new THREE.Group();
  const knurlMap = createStainlessKnurlTexture();

  const bladeSteel = new THREE.MeshStandardMaterial({
    color: 0xf1f5f9,
    metalness: 0.88,
    roughness: 0.2,
  });

  const satinSteel = new THREE.MeshStandardMaterial({
    color: 0xdbeafe,
    metalness: 0.82,
    roughness: 0.28,
  });

  const handleSteel = new THREE.MeshStandardMaterial({
    color: 0xe2e8f0,
    metalness: 0.84,
    roughness: 0.34,
    bumpMap: knurlMap,
    bumpScale: 0.012,
  });

  const darkSlotMat = new THREE.MeshStandardMaterial({
    color: 0x334155,
    metalness: 0.5,
    roughness: 0.6,
  });

  // ---------------------------------------------------
  // 1. CURVED BLADE (Sweeping down-left from hinge apex)
  // ---------------------------------------------------
  const bladeMesh = buildArchMacintoshBlade(bladeSteel);
  scope.add(bladeMesh);

  // Atraumatic rounded tip bead at bottom end of blade (t = 1 -> x = -0.73, y = -1.30)
  const tipBead = new THREE.Mesh(
    new THREE.CylinderGeometry(0.022, 0.022, 0.145, 16),
    bladeSteel
  );
  tipBead.rotation.x = Math.PI / 2;
  tipBead.position.set(-0.73, -1.30, 0);
  scope.add(tipBead);

  // Fiber-optic light carrier & glowing bulb nestled on the inner/underside curve
  const lightPath = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.08, -0.10, -0.06),
    new THREE.Vector3(-0.34, -0.45, -0.05),
    new THREE.Vector3(-0.54, -0.84, -0.04),
  ]);
  const lightTube = new THREE.Mesh(
    new THREE.TubeGeometry(lightPath, 24, 0.014, 12, false),
    satinSteel
  );
  scope.add(lightTube);

  const bulbHousing = new THREE.Mesh(
    new THREE.CylinderGeometry(0.022, 0.02, 0.075, 16),
    bladeSteel
  );
  bulbHousing.rotation.z = 0.42;
  bulbHousing.position.set(-0.55, -0.86, -0.04);
  scope.add(bulbHousing);

  ledMaterial = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    emissive: 0xfef3c7,
    emissiveIntensity: 3.2,
  });
  const ledBulb = new THREE.Mesh(new THREE.SphereGeometry(0.022, 16, 16), ledMaterial);
  ledBulb.position.set(-0.565, -0.895, -0.04);
  scope.add(ledBulb);

  tipLight = new THREE.PointLight(0xfef3c7, 1.5, 2.5);
  tipLight.position.set(-0.50, -0.92, 0.05);
  scope.add(tipLight);

  // ---------------------------------------------------
  // 2. HINGE APEX & HANDLE ANGLING DOWN-RIGHT (~45°)
  // ---------------------------------------------------
  const handleGroup = new THREE.Group();
  // Rotate around +Z by +0.82 rad (~47°) so handle extends down-right from top apex,
  // and slight -Y turn so the flat circular battery end-cap faces front-right
  handleGroup.rotation.set(0.06, -0.24, 0.82);
  scope.add(handleGroup);

  // Machined hook-on hinge block at apex (0,0,0)
  const hingeBlock = new THREE.Mesh(
    new THREE.BoxGeometry(0.26, 0.24, 0.28),
    satinSteel
  );
  hingeBlock.position.set(0, -0.09, 0);
  hingeBlock.castShadow = true;
  handleGroup.add(hingeBlock);

  const hookSlot = new THREE.Mesh(
    new THREE.BoxGeometry(0.06, 0.08, 0.29),
    darkSlotMat
  );
  hookSlot.position.set(-0.04, -0.08, 0);
  handleGroup.add(hookSlot);

  const hingePin = new THREE.Mesh(
    new THREE.CylinderGeometry(0.036, 0.036, 0.30, 16),
    bladeSteel
  );
  hingePin.rotation.x = Math.PI / 2;
  hingePin.position.set(-0.02, -0.08, 0);
  handleGroup.add(hingePin);

  // Tapered neck collar extending downward along -Y
  const neckPoints = [
    new THREE.Vector2(0.0, -0.20),
    new THREE.Vector2(0.115, -0.20),
    new THREE.Vector2(0.105, -0.25),
    new THREE.Vector2(0.155, -0.34),
    new THREE.Vector2(0.168, -0.38),
    new THREE.Vector2(0.0, -0.38),
  ];
  const taperedNeck = new THREE.Mesh(new THREE.LatheGeometry(neckPoints, 32), satinSteel);
  taperedNeck.castShadow = true;
  handleGroup.add(taperedNeck);

  // Upper machined band
  const upperBand = new THREE.Mesh(
    new THREE.CylinderGeometry(0.172, 0.172, 0.08, 36),
    satinSteel
  );
  upperBand.position.set(0, -0.42, 0);
  upperBand.castShadow = true;
  handleGroup.add(upperBand);

  // Knurled/fluted stainless battery barrel
  const barrelLength = 1.02;
  const handleBarrel = new THREE.Mesh(
    new THREE.CylinderGeometry(0.168, 0.168, barrelLength, 36),
    handleSteel
  );
  handleBarrel.position.set(0, -0.46 - barrelLength / 2, 0);
  handleBarrel.castShadow = true;
  handleGroup.add(handleBarrel);

  // Lower machined ring, groove & flat circular end-cap
  const lowerBand = new THREE.Mesh(
    new THREE.CylinderGeometry(0.172, 0.172, 0.07, 36),
    satinSteel
  );
  lowerBand.position.set(0, -1.515, 0);
  handleGroup.add(lowerBand);

  const capGroove = new THREE.Mesh(
    new THREE.CylinderGeometry(0.16, 0.16, 0.025, 36),
    darkSlotMat
  );
  capGroove.position.set(0, -1.56, 0);
  handleGroup.add(capGroove);

  const endCap = new THREE.Mesh(
    new THREE.CylinderGeometry(0.172, 0.162, 0.075, 36),
    satinSteel
  );
  endCap.position.set(0, -1.61, 0);
  endCap.castShadow = true;
  handleGroup.add(endCap);

  return scope;
}

const proceduralScope = buildReferencePoseLaryngoscope();
scopePivot.add(proceduralScope);

// Optional custom CAD model override
const gltfLoader = new GLTFLoader();
gltfLoader.load(
  "/static/imu-3d/models/laryngoscope.glb",
  (gltf) => {
    const model = gltf.scene;
    const box = new THREE.Box3().setFromObject(model);
    const size = box.getSize(new THREE.Vector3());
    const maxDim = Math.max(size.x, size.y, size.z) || 1;
    model.scale.setScalar(2.1 / maxDim);

    scopePivot.remove(proceduralScope);
    scopePivot.add(model);
  },
  undefined,
  () => {}
);

// =====================================================
// D. WEBSOCKET TELEMETRY & 60 FPS RENDER LOOP
// =====================================================

let rawQuat = new THREE.Quaternion();
let zeroOffsetQuat = new THREE.Quaternion();
let simulating = false;

const hudOverlay = document.querySelector(".hud-overlay");
const sensorStrip = document.createElement("div");
sensorStrip.style.cssText =
  "margin-top:6px;padding-top:6px;border-top:1px solid #cbd5e1;display:flex;gap:14px;font-size:12px;color:#334155;";
sensorStrip.innerHTML = `
  <span>State: <strong id="imuStateVal">IDLE</strong></span>
  <span>Tip: <strong id="tipForceVal">0.00 N</strong></span>
  <span>Gum: <strong id="gumForceVal">0.00 N</strong></span>
`;
hudOverlay?.appendChild(sensorStrip);

const imuStateVal = document.getElementById("imuStateVal");
const tipForceVal = document.getElementById("tipForceVal");
const gumForceVal = document.getElementById("gumForceVal");

const LEVEL_COLORS = { GREEN: "#16a34a", AMBER: "#d97706", RED: "#dc2626" };
const LED_HEX = { GREEN: 0xfef3c7, AMBER: 0xf59e0b, RED: 0xef4444 };

function mapMpuToThree(w, x, y, z) {
  return new THREE.Quaternion(-y, z, -x, w).normalize();
}

function connectBackendStream() {
  const wsProtocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${wsProtocol}//${window.location.host}/ws/viewer`);

  ws.onopen = () => {
    if (!simulating) statusText.textContent = "Connected to app.py — Waiting for ESP32...";
  };
  ws.onclose = () => {
    if (!simulating) statusText.textContent = "Waiting for app.py WebSocket...";
    setTimeout(connectBackendStream, 2500);
  };
  ws.onmessage = (event) => {
    const d = JSON.parse(event.data);

    if (d.type === "trainee_update" && d.trainee) {
      traineeNameInput.value = d.trainee.name || "";
      traineeRegInput.value = d.trainee.reg_number || "";
      applyTraineeDisplay(d.trainee.name || "", d.trainee.reg_number || "");
      return;
    }

    if (simulating) return;

    if (d.intubation) {
      updateIntubationBanner(d.intubation);
    }

    if (d.handle_angle_deg !== undefined) {
      // Rotate around Z in the sagittal XY plane so lifting/rocking matches the reference view
      const pitchRad = THREE.MathUtils.degToRad(Number(d.handle_angle_deg));
      rawQuat.setFromEuler(new THREE.Euler(0, 0, pitchRad, "YXZ"));
    } else if (d.w !== undefined) {
      rawQuat.copy(mapMpuToThree(d.w, d.x, d.y, d.z));
    }

    if (d.score !== undefined) {
      statusText.textContent = `Score: ${d.score}% — ${d.feedback}`;
    }

    if (imuStateVal && d.imu_state) {
      imuStateVal.textContent = d.imu_state;
      imuStateVal.style.color = d.imu_state === "LEVER_CANDIDATE" ? "#dc2626" : "#0f172a";
    }
    if (tipForceVal && d.tip_force_N !== undefined) {
      tipForceVal.textContent = `${Number(d.tip_force_N).toFixed(2)} N`;
      tipForceVal.style.color = LEVEL_COLORS[d.tip_level] || "#0f172a";
    }
    if (gumForceVal && d.gum_force_N !== undefined) {
      gumForceVal.textContent = `${Number(d.gum_force_N).toFixed(2)} N`;
      gumForceVal.style.color = LEVEL_COLORS[d.gum_level] || "#0f172a";
    }

    const worstLevel =
      d.tip_level === "RED" || d.gum_level === "RED"
        ? "RED"
        : d.tip_level === "AMBER" || d.gum_level === "AMBER"
        ? "AMBER"
        : "GREEN";
    if (ledMaterial && tipLight) {
      ledMaterial.emissive.setHex(LED_HEX[worstLevel]);
      tipLight.color.setHex(LED_HEX[worstLevel]);
    }
  };
}

connectBackendStream();

document.getElementById("zeroBtn")?.addEventListener("click", () => {
  zeroOffsetQuat.copy(rawQuat).invert();
});

document.getElementById("simBtn")?.addEventListener("click", (e) => {
  simulating = !simulating;
  e.target.textContent = simulating ? "Stop Simulation" : "Simulate 3D";
  statusText.textContent = simulating ? "3D Simulation Mode" : "Connected to app.py";
});

window.addEventListener("resize", () => {
  if (!container.clientWidth || !container.clientHeight) return;
  camera.aspect = container.clientWidth / container.clientHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(container.clientWidth, container.clientHeight);
});

const eulerHelper = new THREE.Euler(0, 0, 0, "YXZ");

function animate(time) {
  requestAnimationFrame(animate);

  if (isIntubating && localStartTime !== null && intubationTimer) {
    const elapsedSec = (time - localStartTime) / 1000;
    intubationTimer.textContent = `${elapsedSec.toFixed(1)} s`;
  }

  if (simulating) {
    const t = time * 0.0014;
    const simEuler = new THREE.Euler(
      Math.cos(t * 0.9) * 0.12, // Roll
      Math.sin(t * 0.6) * 0.16, // Yaw
      Math.sin(t) * 0.26,       // Sagittal pitch/lift
      "YXZ"
    );
    rawQuat.setFromEuler(simEuler);
  }

  const calibratedQuat = zeroOffsetQuat.clone().multiply(rawQuat);
  scopePivot.quaternion.slerp(calibratedQuat, 0.35);

  eulerHelper.setFromQuaternion(calibratedQuat, "YXZ");
  const radToDeg = 180 / Math.PI;
  if (pitchVal) pitchVal.textContent = `${(eulerHelper.z * radToDeg).toFixed(1)}°`;
  if (yawVal) yawVal.textContent = `${(eulerHelper.y * radToDeg).toFixed(1)}°`;
  if (rollVal) rollVal.textContent = `${(eulerHelper.x * radToDeg).toFixed(1)}°`;

  controls.update();
  renderer.render(scene, camera);
}

requestAnimationFrame(animate);