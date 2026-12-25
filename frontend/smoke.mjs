import axe from "axe-core";
import { JSDOM } from "jsdom";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";
const url = "http://127.0.0.1:" + Number(process.env.TWIGGY_TEST_PORT || 8000);
const dom = new JSDOM(await (await fetch(url)).text(), {
  url,
  runScripts: "outside-only",
});
const w = dom.window,
  d = w.document;
w.HTMLElement.prototype.scrollIntoView = () => {};
let tracked;
w.fetch = async (path, opts) => {
  const res = await fetch(new URL(path, url), opts);
  if (String(path).endsWith("/tracking") && res.ok) tracked = await res.clone().json();
  return res;
};
w.TextDecoderStream = TextDecoderStream;
w.eval(await (await fetch(d.querySelector("script").src)).text());
async function until(test) {
  for (let i = 0; i < 200; i++) {
    if (d.querySelector("[role=alert]"))
      throw Error(
        "UI error: " + d.querySelector("[role=alert]").textContent.slice(0, 80),
      );
    if (test() && !d.querySelector("[role=status]")) return;
    await new Promise((r) => setTimeout(r, 60));
  }
  throw Error("Timeout " + test);
}
const btn = (label) =>
  [...d.querySelectorAll("button")].find((x) => x.textContent === label);
async function click(label) {
  await until(() => btn(label) && !btn(label).disabled);
  btn(label).click();
  await new Promise((r) => setTimeout(r, 100));
  await until(() => true);
}
w.eval(axe.source);
async function checkAccessibility(stage) {
  const result = await w.axe.run(d, {
    runOnly: {
      type: "tag",
      values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"],
    },
    rules: { "color-contrast": { enabled: false } },
  });
  const failures = result.violations.map((v) => [
    v.id,
    v.nodes.map((n) => n.target),
  ]);
  console.log(stage, "DOM accessibility violations", JSON.stringify(failures));
  if (failures.length) process.exitCode = 1;
}
const set = (k, v) => (d.querySelector("[name=" + k + "]").value = v);
try {
  await until(() => btn("Create account"));
  await checkAccessibility("Login");
  await click("Create account");
  await checkAccessibility("Signup");
  const email = randomUUID() + "@example.com",
    password = randomUUID();
  set("email", email);
  set("password", password);
  set("address", "HTTP test address");

  const box = (value) => d.querySelector('input[name="allergens"][value="' + value + '"]');
  const none = d.querySelector('[name="noAllergies"]');
  assert.equal(d.querySelectorAll('[name="allergens"]').length, 7);
  box("dairy").click();
  box("soy").click();
  assert.ok(box("dairy").checked && box("soy").checked);
  none.click();
  assert.equal(d.querySelectorAll('[name="allergens"]:checked').length, 0);
  box("egg").click();
  assert.ok(!none.checked);
  none.click();
  await click("Sign up");
  await until(() => btn("Add"));
  assert.ok(btn("Browse dishes") && !d.querySelector("[name=id]"));
  const initialPhoto = btn("Add").closest(".dish").querySelector("img").src;
  await click("Add");
  await until(() => d.querySelector("aside article"));
  const photo = d.querySelector("aside .food-photo");
  assert.ok(photo.alt && photo.src.startsWith(url + "/assets/food/"));
  assert.equal(photo.src, initialPhoto);
  photo.dispatchEvent(new w.Event("error"));
  assert.ok(photo.src.endsWith("/thali.jpg"));
  const remove = d.querySelector('aside button[aria-label^="Remove "]');
  assert.ok(remove);
  remove.click();
  await until(() => btn("Browse dishes"));
  await click("Browse dishes");
  set("dish_name", "impossible123xyz");
  await click("Find food");
  assert.ok(d.body.textContent.includes("No eligible dishes"));
  await click("Reset filters");
  assert.ok(btn("Add"));
  await click("Profile");
  set("city", "Mumbai");
  await click("Save profile");
  await until(
    () => d.body.textContent.includes("Explore Mumbai") && btn("Add"),
  );
  await click("Profile");
  set("city", "Bengaluru");
  set("default_budget", "5000");
  const save = [...d.querySelectorAll("button")].find((b) =>
    /Save/.test(b.textContent),
  );
  await click(save.textContent);
  await click("Genie");
  await checkAccessibility("Chat");
  await click("Explore");
  set("dish_name", "Mysore Masala Dosa");
  await click("Find food");
  await checkAccessibility("Explore");
  await click("Add");
  await click("+");
  if (process.argv.includes("--live-chat")) {
    await click("Genie");
    set(
      "message",
      "Call preview_order now on my current cart. Do not place anything.",
    );
    await click("Send");
    await until(() => btn("Yes, approve"));
    assert.ok(d.body.textContent.includes("HTTP test address"));
    assert.ok(!d.body.textContent.includes("confirmation_id"));
    await click("Discard");
    await until(() => !btn("Yes, approve"));
    console.log("Live chat preview and decline passed");
  }
  await click("Review order");
  assert.ok(d.body.textContent.includes("HTTP test address"));
  await checkAccessibility("Preview");
  await click("Approve simulated order");
  await until(() => d.querySelector("aside select")?.value);
  const placed = d.querySelector("aside select").value;
  assert.ok(d.querySelector("aside").textContent.includes("Mysore"));
  await until(() => tracked?.order_id === placed);
  const timeline = d.querySelector(".tracking");
  assert.equal(timeline.querySelectorAll("li").length, 5);
  assert.ok(timeline.textContent.includes("Estimated time left"));
  assert.equal(timeline.querySelector("time").dateTime, tracked.timestamps.placed);
  assert.equal(timeline.querySelectorAll("time").length, Object.values(tracked.timestamps).filter(Boolean).length);
  await checkAccessibility("Tracking");
  await click("Cancel order");
  await until(() => d.body.textContent.includes("CANCELLED"));
  await until(() => d.querySelector('.tracking [aria-current="step"] time'));
  assert.ok(d.querySelector(".tracking [aria-current]").textContent.includes("Cancelled"));
  assert.ok(!d.querySelector(".tracking p"));
  console.log("Photos, fallback, tracking poll, timestamps, ETA and cancellation passed");
  const fresh = new JSDOM(await (await fetch(url)).text(), {
    url,
    runScripts: "outside-only",
  });
  try {
    const fw = fresh.window,
      fd = fw.document;
    fw.fetch = w.fetch;
    fw.HTMLElement.prototype.scrollIntoView = () => {};
    fw.eval(await (await fetch(fd.querySelector("script").src)).text());
    await until(() => fd.querySelector("[name=email]"));
    fd.querySelector("[name=email]").value = email;
    fd.querySelector("[name=password]").value = password;
    fd.querySelector("form button").click();
    await until(
      () =>
        fd.querySelector("aside select")?.value === placed &&
        fd.querySelector("aside").textContent.includes("CANCELLED") &&
        fd.querySelector('button[aria-label^="Add "]'),
    );
    console.log(
      "Default browse, remove, empty search, reset and login history OK",
    );
  } finally {
    fresh.window.close();
  }
  console.log(
    "Compiled UI + real API: signup, search, add, quantity edit, exact preview address, simulated approval, cancellation OK",
  );
} finally {
  w.close();
}
