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
w.fetch = (path, opts) => fetch(new URL(path, url), opts);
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
  set("email", randomUUID() + "@example.com");
  set("password", randomUUID());
  set("address", "HTTP test address");
  set("default_budget", "5000");
  await click("Sign up");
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
  await click("Cancel order");
  await until(() => d.body.textContent.includes("CANCELLED"));
  console.log(
    "Compiled UI + real API: signup, search, add, quantity edit, exact preview address, simulated approval, cancellation OK",
  );
} finally {
  w.close();
}
