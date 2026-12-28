const apiBaseInput = document.getElementById("apiBaseUrl");
const saveApiBaseButton = document.getElementById("saveApiBase");
const mapUploadInput = document.getElementById("mapUpload");
const signPhotoInput = document.getElementById("signPhoto");
const signObservedTextInput = document.getElementById("signObservedText");
const analyzeSignButton = document.getElementById("analyzeSign");
const scenarioTypeSelect = document.getElementById("scenarioType");
const modelIdSelect = document.getElementById("modelId");
const scenarioFields = document.getElementById("scenarioFields");
const constantOverrides = document.getElementById("constantOverrides");
const runScenarioButton = document.getElementById("runScenario");
const runImpactZonesButton = document.getElementById("runImpactZones");
const pipelineModeButton = document.getElementById("pipelineMode");
const sourceModeButton = document.getElementById("sourceMode");
const receptorModeButton = document.getElementById("receptorMode");
const resetMapButton = document.getElementById("resetMap");
const resultsContainer = document.getElementById("results");
const modelDocsContainer = document.getElementById("modelDocs");

const apiTokenInput = document.getElementById("apiToken");
apiBaseInput.value = "browser://local";
let connectedBase = apiBaseInput.value;
let apiToken = "";

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
}

function referenceLink(value) {
  if (!value) return "";
  try {
    const url = new URL(value);
    if (url.protocol === "https:" && !url.username && !url.password) {
      return ` (<a href="${escapeHtml(url.href)}" target="_blank" rel="noreferrer">link</a>)`;
    }
  } catch {
    return "";
  }
  return "";
}

function apiId(value) {
  if (typeof value !== "string" || !/^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$/.test(value)) {
    throw new Error("Invalid API resource ID.");
  }
  return value;
}

const state = {
  mapMode: "pipeline",
  source: null,
  sourceMarker: null,
  pipelinePoints: [],
  pipelineMarkers: [],
  pipelineLayer: null,
  pipelineRouteId: null,
  receptorMarkers: [],
  zoneLayers: [],
  overlayLayer: null,
  modelsByScenario: {},
};

const map = L.map("map", { zoomControl: false }).setView([51.505, -0.09], 5);
L.control.zoom({ position: "topright" }).addTo(map);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: "&copy; OpenStreetMap contributors",
}).addTo(map);

function apiBase() {
  return apiBaseInput.value.replace(/\/$/, "");
}

function isBrowserLocalMode() {
  return apiBase() === "browser://local";
}

function setStatus(message) {
  resultsContainer.innerHTML = `<div class="status">${escapeHtml(message)}</div>`;
}

function getScenarioConfig(type) {
  if (type === "fire") {
    return [
      {
        key: "burning_rate_kg_s",
        label: "Burning rate (kg/s)",
        value: "4.5",
        help: "Mass burning rate used by the fire radiation model.",
      },
      {
        key: "heat_of_combustion_kj_kg",
        label: "Heat of combustion (kJ/kg)",
        value: "46000",
        help: "Energy released per kilogram of fuel burned.",
      },
      {
        key: "impact_threshold_kw_m2",
        label: "Impact threshold (kW/m^2)",
        value: "12.5",
        help: "Thermal radiation threshold used to draw the impact circle.",
      },
    ];
  }

  return [
    {
      key: "line_pressure_kpa",
      label: "Line pressure (kPa)",
      value: "6000",
      help: "Internal line pressure used to estimate gas release if a leak occurs.",
    },
    {
      key: "gas_temperature_c",
      label: "Gas temperature (degC)",
      value: "18",
      help: "Gas temperature at release conditions.",
    },
    {
      key: "diameter_m",
      label: "Line diameter (m)",
      value: "0.015",
      help: "Pipe or release connection diameter used in the source-term model.",
    },
    {
      key: "hole_diameter_m",
      label: "Leak hole diameter (m)",
      value: "0.005",
      help: "Estimated opening size for the leak itself.",
    },
    {
      key: "pipe_length_m",
      label: "Pipe length to source (m)",
      value: "30",
      help: "Used for simple friction-limited pipe discharge screening.",
    },
    {
      key: "molecular_weight_kg_kmol",
      label: "Molecular weight (kg/kmol)",
      value: "28.97",
      help: "Used to derive the gas constant for source-term calculations.",
    },
    {
      key: "heat_capacity_ratio",
      label: "Heat capacity ratio",
      value: "1.3",
      help: "Specific heat ratio used for choked and non-choked gas discharge screening.",
    },
    {
      key: "leak_duration_s",
      label: "Leak duration (s)",
      value: "60",
      help: "Duration before isolation, depletion, or intervention.",
    },
    {
      key: "stability_class",
      label: "Stability class (A-F)",
      value: "D",
      help: "Atmospheric stability class used for dispersion screening.",
    },
    {
      key: "impact_threshold_kg_m3",
      label: "Concern threshold (kg/m^3)",
      value: "0.02",
      help: "Concentration threshold used to draw the leak impact circle.",
    },
    {
      key: "Q",
      label: "Receptor screening release mass (kg)",
      value: "25",
      help: "Optional direct released mass used for receptor screening in the puff model.",
    },
    {
      key: "u",
      label: "Receptor screening wind speed (m/s)",
      value: "3.5",
      help: "Wind speed used for receptor concentration screening.",
    },
  ];
}

function renderScenarioFields() {
  const fields = getScenarioConfig(scenarioTypeSelect.value);
  scenarioFields.innerHTML = fields
    .map(
      (field) => `
        <label class="field">
          <span class="field-label-row">
            <span>${field.label}</span>
            <span class="info-badge" title="${field.help.replace(/"/g, "&quot;")}">?</span>
          </span>
          <input data-input-key="${field.key}" value="${field.value}" />
          <small class="field-help">${field.help}</small>
        </label>
      `,
    )
    .join("");
}

function clearZoneLayers() {
  state.zoneLayers.forEach((layer) => map.removeLayer(layer));
  state.zoneLayers = [];
}

function resetMapState() {
  state.source = null;
  state.pipelineRouteId = null;
  if (state.sourceMarker) {
    map.removeLayer(state.sourceMarker);
    state.sourceMarker = null;
  }
  state.pipelineMarkers.forEach((marker) => map.removeLayer(marker));
  state.pipelineMarkers = [];
  state.pipelinePoints = [];
  if (state.pipelineLayer) {
    map.removeLayer(state.pipelineLayer);
    state.pipelineLayer = null;
  }
  state.receptorMarkers.forEach((marker) => map.removeLayer(marker));
  state.receptorMarkers = [];
  clearZoneLayers();
  setStatus("Map reset. Draw a pipeline route or place a source pin to begin.");
}

function addReceptorMarker(latlng) {
  const marker = L.circleMarker(latlng, {
    radius: 8,
    weight: 2,
    color: "#143642",
    fillColor: "#ea6a47",
    fillOpacity: 0.85,
  }).addTo(map);
  marker.bindPopup(`Receptor ${state.receptorMarkers.length + 1}`);
  state.receptorMarkers.push(marker);
}

function redrawPipeline() {
  if (state.pipelineLayer) {
    map.removeLayer(state.pipelineLayer);
    state.pipelineLayer = null;
  }
  if (state.pipelinePoints.length >= 2) {
    state.pipelineLayer = L.polyline(state.pipelinePoints, {
      color: "#143642",
      weight: 4,
      dashArray: "10 8",
    }).addTo(map);
    state.pipelineLayer.bindTooltip("Pipeline route", { sticky: true });
  }
}

function addPipelinePoint(latlng) {
  const marker = L.circleMarker(latlng, {
    radius: 6,
    weight: 2,
    color: "#143642",
    fillColor: "#2a9d8f",
    fillOpacity: 0.9,
  }).addTo(map);
  marker.bindPopup(`Route point ${state.pipelinePoints.length + 1}`);
  state.pipelineMarkers.push(marker);
  state.pipelinePoints.push(latlng);
  state.pipelineRouteId = null;
  redrawPipeline();
}

map.on("click", (event) => {
  if (state.mapMode === "pipeline") {
    clearZoneLayers();
    addPipelinePoint(event.latlng);
    setStatus(`Added pipeline point ${state.pipelinePoints.length}. Place at least two points, then switch to source mode.`);
    return;
  }
  if (state.mapMode === "source") {
    if (state.sourceMarker) {
      map.removeLayer(state.sourceMarker);
    }
    clearZoneLayers();
    state.source = event.latlng;
    state.sourceMarker = L.marker(event.latlng).addTo(map);
    state.sourceMarker.bindPopup(state.pipelinePoints.length >= 2 ? "Pipeline release" : "Source").openPopup();
    setStatus("Release source set. Switch to receptor mode to add points or run the scenario.");
    return;
  }

  addReceptorMarker(event.latlng);
  setStatus(`Added receptor ${state.receptorMarkers.length}. You can keep dropping pins or run the scenario.`);
});

apiBaseInput.addEventListener("input", () => {
  connectedBase = "";
  apiToken = "";
  apiTokenInput.value = "";
  state.pipelineRouteId = null;
});

function saveApiBase() {
  const base = apiBase();
  try {
    if (!isBrowserLocalMode()) {
      const url = new URL(base);
      const local = url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname);
      if (!/^https?:\/\//i.test(base) || (!local && url.protocol !== "https:") || url.username || url.password ||
          /[?#\\\s]/.test(base) || !apiTokenInput.value.trim()) {
        throw new Error();
      }
    }
  } catch {
    setStatus("Use browser://local or a trusted HTTPS API with a token. HTTP is limited to loopback.");
    return;
  }
  apiToken = isBrowserLocalMode() ? "" : apiTokenInput.value.trim();
  apiTokenInput.value = "";
  connectedBase = base;
  state.pipelineRouteId = null;
  setStatus("Applied API settings for this tab.");
  hydrateScenarioModels();
}

async function fetchJson(path, options = {}) {
  if (connectedBase !== apiBase()) throw new Error("Apply the API settings first.");
  if (isBrowserLocalMode()) {
    const body = options.body ? JSON.parse(options.body) : undefined;
    return window.DeepSafetyBrowserApi.request(options.method || "GET", path, body);
  }
  const response = await fetch(`${connectedBase}${path}`, {
    ...options,
    headers: { ...options.headers, Authorization: `Bearer ${apiToken}` },
    redirect: "error", credentials: "omit", referrerPolicy: "no-referrer",
  });
  if (!response.ok) throw new Error(`Request failed with status ${response.status}`);
  return response.json();
}

async function hydrateScenarioModels() {
  try {
    const scenarios = await fetchJson("/scenario-catalog");
    state.modelsByScenario = scenarios;
    populateModels();
  } catch (error) {
    setStatus(`Unable to reach API: ${error.message}`);
  }
}

function populateModels() {
  const scenario = state.modelsByScenario[scenarioTypeSelect.value];
  if (!scenario) {
    modelIdSelect.innerHTML = "";
    return;
  }

  modelIdSelect.innerHTML = scenario.models
    .filter((model) => model.status === "implemented")
    .map(
      (model) =>
        `<option value="${escapeHtml(model.id)}" ${model.id === scenario.default_model_id ? "selected" : ""}>${escapeHtml(model.name)}</option>`,
    )
    .join("");

  renderModelDocs();
}

function parseInputs() {
  const inputs = {};
  scenarioFields.querySelectorAll("[data-input-key]").forEach((input) => {
    const key = input.dataset.inputKey;
    const rawValue = input.value.trim();
    const numericValue = Number(rawValue);
    inputs[key] = Number.isNaN(numericValue) ? rawValue : numericValue;
  });
  return inputs;
}

function parseConstants() {
  const raw = constantOverrides.value.trim();
  if (!raw) {
    return {};
  }
  return JSON.parse(raw);
}

function receptorsPayload() {
  return state.receptorMarkers.map((marker, index) => ({
    id: `receptor-${index + 1}`,
    label: `Receptor ${index + 1}`,
    latitude: marker.getLatLng().lat,
    longitude: marker.getLatLng().lng,
  }));
}

async function ensurePipelineRoute() {
  if (state.pipelinePoints.length < 2) {
    return null;
  }
  if (state.pipelineRouteId) {
    return state.pipelineRouteId;
  }
  const route = await fetchJson("/gis/pipeline-routes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: "Web App Pipeline Route",
      description: "Drawn from the interactive map.",
      points: state.pipelinePoints.map((point, index) => ({
        latitude: point.lat,
        longitude: point.lng,
        label: `Route point ${index + 1}`,
      })),
    }),
  });
  state.pipelineRouteId = route.id;
  return route.id;
}

function renderResultsMarkup(cards) {
  resultsContainer.innerHTML = cards.join("");
}

async function renderModelDocs() {
  const modelId = modelIdSelect.value;
  if (!modelId) {
    modelDocsContainer.innerHTML = "";
    return;
  }

  try {
    const model = await fetchJson(`/models/${apiId(modelId)}`);
    const equationTooltip =
      model.equations.length > 0 ? model.equations.join(" | ") : "No equations documented.";
    const constantTooltip =
      model.constants.length > 0
        ? model.constants
            .map(
              (constant) =>
                `${constant.name} = ${constant.value} ${constant.unit}; ${constant.description}; source=${constant.source}`,
            )
            .join(" | ")
        : "No constants documented.";
    const referenceTooltip =
      model.references && model.references.length > 0
        ? model.references
            .map((reference) => `${reference.title}${reference.notes ? `: ${reference.notes}` : ""}`)
            .join(" | ")
        : "Source references are not listed for this model yet.";
    const equations = model.equations.map((equation) => `<li>${escapeHtml(equation)}</li>`).join("");
    const constants = model.constants
      .map(
        (constant) =>
          `<li>${escapeHtml(constant.name)}: <strong>${escapeHtml(constant.value)}</strong> ${escapeHtml(constant.unit)} - ${escapeHtml(constant.description)} (${escapeHtml(constant.source)})</li>`,
      )
      .join("");
    const references =
      model.references && model.references.length > 0
        ? model.references
            .map(
              (reference) =>
                `<li>${escapeHtml(reference.title)}${reference.notes ? ` - ${escapeHtml(reference.notes)}` : ""}${referenceLink(reference.url)}</li>`,
            )
            .join("")
        : "<li>No explicit references listed for this model yet.</li>";
    modelDocsContainer.innerHTML = `
      <article class="doc-card">
        <h3>${escapeHtml(model.name)}</h3>
        <p class="result-meta">${escapeHtml(model.summary)}</p>
        <div class="detail-chip-row">
          <span class="detail-chip" title="${escapeHtml(equationTooltip)}">Equation details</span>
          <span class="detail-chip" title="${escapeHtml(constantTooltip)}">Constant details</span>
          <span class="detail-chip" title="${escapeHtml(referenceTooltip)}">Data source details</span>
        </div>
        <h4>Equations</h4>
        <ul class="equation-list">${equations || "<li>No equations documented yet.</li>"}</ul>
        <h4>Default constants</h4>
        <ul class="constant-list">${constants || "<li>No model constants.</li>"}</ul>
        <h4>References</h4>
        <ul class="reference-list">${references}</ul>
      </article>
    `;
  } catch (error) {
    modelDocsContainer.innerHTML = `<div class="status">${escapeHtml(error.message)}</div>`;
  }
}

function renderZoneLayers(payload) {
  clearZoneLayers();
  payload.geojson.features
    .filter((feature) => feature.geometry.type === "LineString")
    .forEach((feature) => {
      const layer = L.geoJSON(feature, {
        style: {
          color: "#143642",
          weight: 4,
          dashArray: "10 8",
        },
      }).addTo(map);
      state.zoneLayers.push(layer);
    });
  const palette = ["#8b0000", "#ea6a47", "#ffb703", "#2a9d8f"];
  payload.geojson.features
    .filter((feature) => feature.geometry.type === "Polygon")
    .forEach((feature, index) => {
      const layer = L.geoJSON(feature, {
        style: {
          color: palette[index % palette.length],
          weight: 2,
          fillOpacity: 0.18,
        },
      }).addTo(map);
      if (feature.properties && feature.properties.label) {
        layer.bindTooltip(
          `${escapeHtml(feature.properties.label)}: ${Number(feature.properties.radius_m || 0).toFixed(1)} m`,
          { sticky: true },
        );
      }
      state.zoneLayers.push(layer);
    });
}

function leakCriteria(threshold) {
  return [
    {
      label: "Severe consequence ring",
      threshold: threshold * 3,
      unit: "kg/m^3",
      effect: "Severe acute exposure screening zone",
    },
    {
      label: "Primary consequence ring",
      threshold,
      unit: "kg/m^3",
      effect: "Primary concern screening zone",
    },
    {
      label: "Awareness ring",
      threshold: threshold * 0.3,
      unit: "kg/m^3",
      effect: "Extended awareness and planning zone",
    },
  ];
}

function fireCriteria(threshold) {
  return [
    {
      label: "Severe thermal ring",
      threshold: Math.max(threshold * 2.5, threshold + 10),
      unit: "kW/m^2",
      effect: "High lethality thermal exposure screening zone",
    },
    {
      label: "Primary thermal ring",
      threshold,
      unit: "kW/m^2",
      effect: "Primary burn and escalation screening zone",
    },
    {
      label: "Cautionary thermal ring",
      threshold: Math.max(threshold * 0.32, 4),
      unit: "kW/m^2",
      effect: "Lower-intensity thermal exposure screening zone",
    },
  ];
}

async function runScenario() {
  if (!state.source) {
    setStatus("Place a source pin first.");
    return;
  }

  try {
    const formInputs = parseInputs();
    const payload = {
      scenario_type: scenarioTypeSelect.value,
      model_id: modelIdSelect.value,
      source: {
        latitude: state.source.lat,
        longitude: state.source.lng,
        label: "Source",
      },
      receptors: receptorsPayload(),
      inputs:
        scenarioTypeSelect.value === "fire"
          ? {
              burning_rate_kg_s: formInputs.burning_rate_kg_s,
              heat_of_combustion_kj_kg: formInputs.heat_of_combustion_kj_kg,
            }
          : {
              Q: formInputs.Q,
              u: formInputs.u,
              stability_class: formInputs.stability_class,
            },
      constants: parseConstants(),
    };

    const pipelineRouteId =
      scenarioTypeSelect.value === "leak" ? await ensurePipelineRoute() : null;
    const scenarioPath = pipelineRouteId
      ? `/gis/pipeline-routes/${apiId(pipelineRouteId)}/evaluate`
      : "/gis/scenarios/evaluate";
    const result = await fetchJson(scenarioPath, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (!result.receptors.length) {
      setStatus("No receptor pins were provided.");
      return;
    }

    renderResultsMarkup(
      result.receptors.map((receptor) => {
        const outputRows = Object.entries(receptor.outputs)
          .map(([key, value]) => `<li>${escapeHtml(key)}: <strong>${escapeHtml(value)}</strong></li>`)
          .join("");
        return `
          <article class="result-card">
            <h3>${escapeHtml(receptor.label || receptor.id)}</h3>
            <p class="result-meta">Distance: ${escapeHtml(receptor.distance_m)} m</p>
            <ul class="result-meta">${outputRows}</ul>
          </article>
        `;
      }),
    );
    renderModelDocs();
  } catch (error) {
    setStatus(`Scenario run failed: ${error.message}`);
  }
}

async function runImpactZones() {
  if (!state.source) {
    setStatus("Place a source pin first.");
    return;
  }

  try {
    const formInputs = parseInputs();
    const payload =
      scenarioTypeSelect.value === "fire"
        ? {
            scenario_type: "fire",
            source: {
              latitude: state.source.lat,
              longitude: state.source.lng,
              label: "Source",
            },
            asset: {
              burning_rate_kg_s: formInputs.burning_rate_kg_s,
              heat_of_combustion_kj_kg: formInputs.heat_of_combustion_kj_kg,
            },
            criteria: fireCriteria(formInputs.impact_threshold_kw_m2),
            constants: parseConstants(),
          }
        : {
            scenario_type: "leak",
            source: {
              latitude: state.source.lat,
              longitude: state.source.lng,
              label: "Gas line segment",
            },
            asset: {
              line_pressure_kpa: formInputs.line_pressure_kpa,
              gas_temperature_c: formInputs.gas_temperature_c,
              diameter_m: formInputs.diameter_m,
              hole_diameter_m: formInputs.hole_diameter_m,
              pipe_length_m: formInputs.pipe_length_m,
              molecular_weight_kg_kmol: formInputs.molecular_weight_kg_kmol,
              heat_capacity_ratio: formInputs.heat_capacity_ratio,
              leak_duration_s: formInputs.leak_duration_s,
              stability_class: formInputs.stability_class,
            },
            criteria: leakCriteria(formInputs.impact_threshold_kg_m3),
            constants: parseConstants(),
          };

    const pipelineRouteId =
      scenarioTypeSelect.value === "leak" ? await ensurePipelineRoute() : null;
    const impactPath = pipelineRouteId
      ? `/gis/pipeline-routes/${apiId(pipelineRouteId)}/impact-zones`
      : "/gis/impact-zones";
    const result = await fetchJson(impactPath, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    renderZoneLayers(result);
    renderResultsMarkup(
      result.zones.map(
        (zone, index) => `
          <article class="result-card">
            <h3>Ring ${index + 1}: ${escapeHtml(zone.label)}</h3>
            <p class="result-meta">Radius: ${zone.radius_m.toFixed(2)} m</p>
            <p class="result-meta">Area: ${zone.area_m2.toFixed(2)} m^2</p>
            <p class="result-meta">Threshold: ${escapeHtml(zone.threshold)} ${escapeHtml(zone.unit)}</p>
            <p class="result-meta">Effect meaning: ${escapeHtml((payload.criteria[index] && payload.criteria[index].effect) || "Consequence screening ring")}</p>
          </article>
        `,
      ),
    );
  } catch (error) {
    setStatus(`Impact-zone run failed: ${error.message}`);
  }
}

function handleMapUpload(event) {
  const [file] = event.target.files || [];
  if (!file) {
    return;
  }

  if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 8388608) {
    setStatus("Choose a PNG, JPEG or WebP file up to 8 MiB.");
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    if (state.overlayLayer) {
      map.removeLayer(state.overlayLayer);
    }
    state.overlayLayer = L.imageOverlay(reader.result, map.getBounds(), {
      opacity: 0.55,
    }).addTo(map);
    setStatus("Custom map overlay loaded over the current view.");
  };
  reader.readAsDataURL(file);
}

function handleSignPhotoUpload(event) {
  const preview = document.getElementById("signPreview");
  const [file] = event.target.files || [];
  preview.hidden = true;
  preview.removeAttribute("src");
  if (!file) return;
  if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 8388608) {
    setStatus("Choose a PNG, JPEG or WebP file up to 8 MiB.");
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    if (file !== signPhotoInput.files[0]) return;
    preview.src = reader.result;
    preview.hidden = false;
  };
  reader.readAsDataURL(file);
  setStatus("Photo selected locally. Enter sign text or OCR output for classification.");
}

async function analyzeSign() {
  try {
    const payload = {
      observed_text: signObservedTextInput.value.trim(),
      site_context: "map workflow",
      topography: "urban",
      stability_class: parseInputs().stability_class || "D",
      wind_speed_m_s: parseInputs().u || 3.0,
    };
    const result = await fetchJson("/signs/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });

    if (result.scenario_template_id === "pipeline_leak") {
      scenarioTypeSelect.value = "leak";
      renderScenarioFields();
      populateModels();
    }

    renderResultsMarkup([
      `
        <article class="result-card">
          <h3>Sign analysis</h3>
          <p class="result-meta">Type: ${escapeHtml(result.sign_type)}</p>
          <p class="result-meta">Confidence: ${escapeHtml(result.confidence)}</p>
          <p class="result-meta">Asset: ${escapeHtml(result.asset_type)}</p>
          <p class="result-meta">Hazards: ${escapeHtml(result.hazard_classes.join(", "))}</p>
          <p class="result-meta">Matched terms: ${escapeHtml(result.matched_terms.join(", ") || "none")}</p>
          <p class="result-meta">Next inputs: ${escapeHtml(result.required_parameters.map((item) => item.name).join(", "))}</p>
        </article>
      `,
    ]);
    setStatus("Sign analyzed. You can now complete the seeded leak scenario inputs and run the impact circle.");
  } catch (error) {
    setStatus(`Sign analysis failed: ${error.message}`);
  }
}

saveApiBaseButton.addEventListener("click", saveApiBase);
mapUploadInput.addEventListener("change", handleMapUpload);
signPhotoInput.addEventListener("change", handleSignPhotoUpload);
analyzeSignButton.addEventListener("click", analyzeSign);
scenarioTypeSelect.addEventListener("change", () => {
  renderScenarioFields();
  populateModels();
});
modelIdSelect.addEventListener("change", renderModelDocs);
runScenarioButton.addEventListener("click", runScenario);
runImpactZonesButton.addEventListener("click", runImpactZones);
pipelineModeButton.addEventListener("click", () => {
  state.mapMode = "pipeline";
  setStatus("Pipeline drawing mode enabled. Click along the route to sketch the pipeline.");
});
sourceModeButton.addEventListener("click", () => {
  state.mapMode = "source";
  setStatus("Source placement mode enabled. Click to place the release point.");
});
receptorModeButton.addEventListener("click", () => {
  state.mapMode = "receptor";
  setStatus("Receptor placement mode enabled.");
});
resetMapButton.addEventListener("click", resetMapState);

renderScenarioFields();
hydrateScenarioModels();
setStatus("Draw a pipeline route or place a source pin, configure the asset, or analyze a sign photo to seed a leak scenario.");
