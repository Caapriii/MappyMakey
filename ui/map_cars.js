// ---------------------------------------------------------------------------
// Cars, and why they live here and not on the server.
//
// A car is the driver's own property: its name, its tank, its thirst. The request
// that added this was explicit — this information must not leave the device — so it
// is stored in `localStorage` and nowhere else. Nothing in the payload, the plan
// request, or any API call carries a car's name; only the tank and economy that a
// plan already needed go to the server, exactly as they did before cars existed.
//
// That also means the store is per browser/WebView: two phones have two sets of
// cars, and reinstalling the app forgets them. That is the price of the guarantee.
// ---------------------------------------------------------------------------

const CARS_KEY = "mappyMakey.cars";
const CARS_VERSION = 1;
const MAX_CARS = 6;
const CAR_NAME_CHARS = 40;

// The same bounds the server enforces, repeated because this is the only copy of
// this data that exists: a value that fails here is a value nobody ever fixes.
const CAR_TANK = [10, 200];
const CAR_ECONOMY = [2, 40];

export function clampCarNumber(value, low, high, fallback) {
  // `Number(null)` is 0 and `Number("")` is 0, both of which would clamp to the
  // bottom of the range instead of meaning "not given" — so absence is checked
  // first, not coerced.
  if (value === null || value === undefined || value === "") return fallback;
  const number = Number(value);
  if (!Number.isFinite(number)) return fallback;
  return Math.max(low, Math.min(high, number));
}

// Parsing is pure and separate from storage so it can be tested in node, where
// there is no localStorage. Anything unreadable degrades to "no cars" rather than
// throwing into a render.
export function parseCars(raw) {
  let data = raw;
  if (typeof raw === "string") {
    try {
      data = JSON.parse(raw);
    } catch {
      return { version: CARS_VERSION, cars: [], selected: null };
    }
  }
  if (!data || typeof data !== "object") {
    return { version: CARS_VERSION, cars: [], selected: null };
  }
  const cars = [];
  for (const entry of Array.isArray(data.cars) ? data.cars : []) {
    if (!entry || typeof entry !== "object") continue;
    const name = String(entry.name || "").trim().slice(0, CAR_NAME_CHARS);
    const id = String(entry.id || "").trim();
    if (!name || !id) continue;
    cars.push({
      id,
      name,
      tank: Math.round(
        clampCarNumber(entry.tank, CAR_TANK[0], CAR_TANK[1], 60),
      ),
      economy: clampCarNumber(entry.economy, CAR_ECONOMY[0], CAR_ECONOMY[1], 12),
      unit: entry.unit === "L/100km" ? "L/100km" : "km/L",
    });
    if (cars.length >= MAX_CARS) break;
  }
  const selected = cars.some((car) => car.id === data.selected)
    ? data.selected
    : (cars[0] && cars[0].id) || null;
  return { version: CARS_VERSION, cars, selected };
}

function loadCars() {
  try {
    return parseCars(window.localStorage.getItem(CARS_KEY));
  } catch {
    // Private mode, a full quota, a locked WebView: no cars, no crash.
    return { version: CARS_VERSION, cars: [], selected: null };
  }
}

function saveCars(store) {
  try {
    window.localStorage.setItem(CARS_KEY, JSON.stringify(store));
    return true;
  } catch {
    return false;
  }
}

export function selectedCar(store) {
  if (!store || !store.cars) return null;
  return store.cars.find((car) => car.id === store.selected) || store.cars[0] || null;
}

// "60 L · 12 km/L" — the one line that says which car is planning the trip.
export function carSummary(car) {
  if (!car) return "";
  return `${Math.round(car.tank)} L · ${Number(car.economy).toFixed(1)} ${car.unit}`;
}

function newCarId() {
  // Not a security token: an id that is unique on this device is all it is for.
  return `car-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

// ---------------------------------------------------------------------------
// The car UI: the picker in the fuel disclosure, and the first-launch form.
// ---------------------------------------------------------------------------

function currentCar(instance) {
  return selectedCar(instance.cars);
}

// Pushing a car into the form is what makes the rest of the sheet work unchanged:
// `planRequest` still reads the tank and economy fields, they are simply filled
// from the car now.
function applyCar(instance, ui, car, options) {
  if (!car) return;
  const markDirty = !options || options.markDirty !== false;
  instance.economyUnit = car.unit === "L/100km" ? "L/100km" : "km/L";
  // Canonical km/L is what the plan request wants; the field shows the car's unit.
  instance.economyKmPerL = car.economy;
  if (ui.planTank) ui.planTank.value = String(Math.round(car.tank));
  if (ui.planEconomy) {
    ui.planEconomy.value = economyDisplay(car.economy, instance.economyUnit);
  }
  paintEconomyUnit(ui, instance.economyUnit);
  paintPlanRange(instance, ui);
  if (ui.carSelect) ui.carSelect.value = car.id;
  if (markDirty) instance.planDirty = true;
}

function paintCarSelect(instance, ui) {
  if (!ui.carSelect) return;
  const store = instance.cars;
  ui.carSelect.replaceChildren();
  for (const car of store.cars) {
    const option = document.createElement("option");
    option.value = car.id;
    option.textContent = `${car.name} — ${carSummary(car)}`;
    ui.carSelect.append(option);
  }
  const car = selectedCar(store);
  if (car) ui.carSelect.value = car.id;
  ui.carSelect.disabled = store.cars.length === 0;
}

function paintCarFormUnit(ui) {
  const unit =
    ui.carForm && ui.carForm.dataset.unit === "L/100km" ? "L/100km" : "km/L";
  if (ui.carUnit) ui.carUnit.textContent = unit;
  if (ui.carEconomyLabel) ui.carEconomyLabel.textContent = `Economy (${unit})`;
  if (ui.carEconomy) ui.carEconomy.step = unit === "L/100km" ? "0.1" : "0.5";
}

function openCarForm(ui, car) {
  if (!ui.carForm) return;
  ui.carForm.hidden = false;
  if (ui.carError) ui.carError.hidden = true;
  if (ui.carName) ui.carName.value = car ? car.name : "";
  if (ui.carTank) ui.carTank.value = String(car ? Math.round(car.tank) : 60);
  if (ui.carEconomy) {
    ui.carEconomy.value = String(car ? economyDisplay(car.economy, car.unit) : 12);
  }
  ui.carForm.dataset.carId = car ? car.id : "";
  ui.carForm.dataset.unit = car ? car.unit : "km/L";
  paintCarFormUnit(ui);
  if (ui.carName) ui.carName.focus();
}

function saveCarFromForm(instance, ui) {
  const name = String((ui.carName && ui.carName.value) || "").trim();
  if (!name) {
    if (ui.carError) {
      ui.carError.textContent = "Give the car a name so you can tell it apart.";
      ui.carError.hidden = false;
    }
    if (ui.carName) ui.carName.focus();
    return;
  }
  const unit =
    ui.carForm && ui.carForm.dataset.unit === "L/100km" ? "L/100km" : "km/L";
  const tank = Math.round(
    clampCarNumber(ui.carTank && ui.carTank.value, CAR_TANK[0], CAR_TANK[1], 60),
  );
  // Stored canonically in km/L, whichever unit the form was showing.
  const economy = clampCarNumber(
    economyToKmPerL(ui.carEconomy && ui.carEconomy.value, unit),
    CAR_ECONOMY[0],
    CAR_ECONOMY[1],
    12,
  );
  const id = (ui.carForm && ui.carForm.dataset.carId) || newCarId();
  const store = instance.cars || loadCars();
  const existing = store.cars.some((car) => car.id === id);
  const car = { id, name: name.slice(0, CAR_NAME_CHARS), tank, economy, unit };
  if (existing) {
    store.cars = store.cars.map((entry) => (entry.id === id ? car : entry));
  } else {
    if (store.cars.length >= MAX_CARS) {
      if (ui.carError) {
        ui.carError.textContent = `Up to ${MAX_CARS} cars.`;
        ui.carError.hidden = false;
      }
      return;
    }
    store.cars = [...store.cars, car];
  }
  store.selected = id;
  instance.cars = store;
  saveCars(store);
  if (ui.carForm) ui.carForm.hidden = true;
  paintCarSelect(instance, ui);
  applyCar(instance, ui, car);
}

// Editing the tank or economy in the disclosure edits the selected car. There is no
// second copy of these numbers to drift, and fixing a typo does not need its own
// screen.
function saveCarFromFields(instance, ui) {
  const car = currentCar(instance);
  if (!car) return;
  const tank = Math.round(
    clampCarNumber(
      ui.planTank && ui.planTank.value,
      CAR_TANK[0],
      CAR_TANK[1],
      car.tank,
    ),
  );
  const typed = ui.planEconomy
    ? economyToKmPerL(ui.planEconomy.value, instance.economyUnit)
    : instance.economyKmPerL;
  const economy = clampCarNumber(typed, CAR_ECONOMY[0], CAR_ECONOMY[1], car.economy);
  if (tank === car.tank && Math.abs(economy - car.economy) < 0.001) return;
  const store = instance.cars;
  store.cars = store.cars.map((entry) =>
    entry.id === car.id
      ? { ...entry, tank, economy, unit: instance.economyUnit }
      : entry,
  );
  instance.cars = store;
  saveCars(store);
  paintCarSelect(instance, ui);
}

function installCars(instance, ui) {
  if (!ui.carSelect || ui.carSelect.dataset.wired === "true") return;
  ui.carSelect.dataset.wired = "true";
  instance.cars = loadCars();
  paintCarSelect(instance, ui);

  const car = currentCar(instance);
  if (!car) {
    // First launch: ask once. After that it is a picker, forever.
    openCarForm(ui, null);
  } else {
    applyCar(instance, ui, car, { markDirty: false });
  }

  ui.carSelect.addEventListener("change", () => {
    const store = instance.cars;
    store.selected = ui.carSelect.value;
    instance.cars = store;
    saveCars(store);
    applyCar(instance, ui, currentCar(instance));
  });

  if (ui.carAdd) ui.carAdd.addEventListener("click", () => openCarForm(ui, null));
  if (ui.carUnit) {
    ui.carUnit.addEventListener("click", () => {
      const unit = ui.carForm.dataset.unit === "L/100km" ? "km/L" : "L/100km";
      const converted = economyToKmPerL(
        ui.carEconomy.value,
        ui.carForm.dataset.unit,
      );
      ui.carForm.dataset.unit = unit;
      paintCarFormUnit(ui);
      if (converted != null) ui.carEconomy.value = economyDisplay(converted, unit);
    });
  }
  if (ui.carForm) {
    ui.carForm.addEventListener("submit", (event) => {
      event.preventDefault();
      saveCarFromForm(instance, ui);
    });
  }
  if (ui.carCancel) {
    // Cancelling the first-launch form leaves no car, and the sheet falls back to
    // its own tank and economy — exactly what it did before cars existed.
    ui.carCancel.addEventListener("click", () => {
      ui.carForm.hidden = true;
    });
  }
}


