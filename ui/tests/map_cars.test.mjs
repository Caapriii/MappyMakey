// Car storage, without a browser.
//
// `parseCars` is the half that decides what any stored blob means, and it is the
// half that runs on every launch — a corrupt or hostile value must degrade to "no
// cars", never to a crash or a NaN tank.

import assert from "node:assert/strict";
import test from "node:test";

import { carSummary, parseCars, selectedCar } from "../map_cars.js";

test("a car survives a round trip through JSON", () => {
  const store = parseCars(
    JSON.stringify({
      version: 1,
      cars: [{ id: "a", name: "Bakkie", tank: 80, economy: 9.5, unit: "km/L" }],
      selected: "a",
    }),
  );
  assert.equal(store.cars.length, 1);
  assert.equal(store.selected, "a");
  assert.equal(selectedCar(store).name, "Bakkie");
  assert.equal(carSummary(selectedCar(store)), "80 L · 9.5 km/L");
});

test("rubbish reads as no cars, not as an exception", () => {
  for (const raw of ["", "{", "null", "[]", 42, { cars: "nope" }]) {
    const store = parseCars(raw);
    assert.deepEqual(store.cars, []);
    assert.equal(store.selected, null);
  }
});

test("a car with no name or no id is dropped", () => {
  const store = parseCars({
    cars: [
      { id: "a", name: "  " },
      { name: "Nameless" },
      { id: "c", name: "Kept", tank: 60, economy: 12 },
    ],
  });
  assert.deepEqual(
    store.cars.map((car) => car.name),
    ["Kept"],
  );
});

test("numbers are clamped to what the planner can use", () => {
  const store = parseCars({
    cars: [{ id: "a", name: "Huge", tank: 9000, economy: 900, unit: "L/100km" }],
  });
  assert.equal(store.cars[0].tank, 200);
  assert.equal(store.cars[0].economy, 40);
  assert.equal(store.cars[0].unit, "L/100km");

  const nonsense = parseCars({
    cars: [{ id: "b", name: "NaN", tank: "big", economy: null }],
  });
  assert.equal(nonsense.cars[0].tank, 60);
  assert.equal(nonsense.cars[0].economy, 12);
});

test("a selected id that is not in the list falls back to the first car", () => {
  const store = parseCars({
    cars: [
      { id: "a", name: "One", tank: 60, economy: 12 },
      { id: "b", name: "Two", tank: 50, economy: 10 },
    ],
    selected: "gone",
  });
  assert.equal(store.selected, "a");
  assert.equal(selectedCar(store).name, "One");
});

test("the list is bounded, so a corrupt store cannot grow forever", () => {
  const cars = Array.from({ length: 20 }, (_, index) => ({
    id: `car-${index}`,
    name: `Car ${index}`,
    tank: 60,
    economy: 12,
  }));
  assert.equal(parseCars({ cars }).cars.length, 6);
});
