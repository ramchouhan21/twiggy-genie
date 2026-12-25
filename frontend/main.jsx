import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";
import { FoodPhoto, Timeline } from "./FoodUI";

const apiOrigin = import.meta.env.VITE_API_ORIGIN || "";
if (
  apiOrigin &&
  (!apiOrigin.startsWith("https://") || new URL(apiOrigin).origin !== apiOrigin)
) {
  throw new Error(
    "Set VITE_API_ORIGIN to an exact HTTPS origin without trailing slash",
  );
}

const cities = ["Bengaluru", "Chennai", "Delhi", "Hyderabad", "Mumbai", "Pune"];
const allergenLabels = {
  dairy: "Milk & dairy",
  egg: "Egg",
  gluten: "Gluten",
  peanut: "Peanut",
  shellfish: "Shellfish",
  soy: "Soy",
  tree_nut: "Tree nuts",
};

function allergenLabel(value) {
  return Object.hasOwn(allergenLabels, value) ? allergenLabels[value] : value;
}

function Allergies({ saved }) {
  const [selected, setSelected] = useState(() => new Set(saved ?? []));
  const [none, setNone] = useState(saved?.length === 0);
  const unknown = [...new Set(saved ?? [])].filter((key) => !Object.hasOwn(allergenLabels, key));
  return (
    <fieldset className="allergies" aria-describedby="allergy-help">
      <legend>Food allergies</legend>
      <small id="allergy-help">Select all that apply, or choose No known allergies.</small>
      {unknown.length > 0 && (
        <p role="alert">
          Unsupported saved allergies: {unknown.join(", ")}. These cannot be
          filtered reliably. Review them before saving. Uncheck only to remove.
        </p>
      )}
      {[...Object.keys(allergenLabels), ...unknown].map((key) => (
        <label key={key}>
          <input type="checkbox" name="allergens" value={key}
            checked={selected.has(key)}
            onChange={(event) => {
              const next = new Set(selected);
              if (event.target.checked) next.add(key);
              else next.delete(key);
              setSelected(next);
              setNone(false);
            }}
          />
          {allergenLabel(key)}
        </label>
      ))}
      <label className="no-allergies">
        <input type="checkbox" name="noAllergies" checked={none}
          disabled={unknown.some((key) => selected.has(key))}
          onChange={(event) => {
            setNone(event.target.checked);
            if (event.target.checked) setSelected(new Set());
          }}
        />
        No known allergies
      </label>
    </fieldset>
  );
}

function Profile({ user = {} }) {
  return (
    <fieldset>
      <label>
        City
        <select
          name="city"
          required
          defaultValue={
            cities.find((c) => c.toLowerCase() === user.city?.toLowerCase()) ??
            user.city ??
            "Bengaluru"
          }
        >
          {user.city &&
            !cities.some(
              (c) => c.toLowerCase() === user.city.toLowerCase(),
            ) && (
              <option value={user.city}>
                {user.city} (outside service area)
              </option>
            )}
          {cities.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
      {["address", "latitude", "longitude", "default_budget"].map(
        (k) => (
          <label key={k}>
            {k.replace("_", " ")}
            <input
              name={k}
              type={k === "default_budget" ? "number" : "text"}
              min={k === "default_budget" ? 0 : undefined}
              max={k === "default_budget" ? 1000000 : undefined}
              placeholder={
                {
                  latitude: "Optional",
                  longitude: "Optional",
                }[k]
              }
              defaultValue={
                user[k] ?? { city: "Bengaluru", default_budget: 500 }[k]
              }
              required={["city", "default_budget"].includes(k)}
            />
          </label>
        ),
      )}
      <label>
        Diet
        <select name="diet" defaultValue={user.diet}>
          {["veg", "jain", "eggetarian", "nonveg"].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
      </label>
      <Allergies saved={user.allergens} />
    </fieldset>
  );
}
function profile({
  city,
  address,
  latitude,
  longitude,
  diet,
  allergens,
  default_budget,
}) {
  return {
    city: city.trim(),
    address: address || null,
    latitude: latitude || null,
    longitude: longitude || null,
    diet,
    allergens,
    default_budget: Number(default_budget),
  };
}
function App() {
  const [token, setToken] = useState(sessionStorage.token || ""),
    [user, U] = useState(null),
    [signup, S] = useState(false);
  const [page, P] = useState("Explore"),
    [busy, B] = useState(false),
    [err, E] = useState(""),
    [cart, C] = useState(null);
  const [results, R] = useState(null),
    [swap, W] = useState(null),
    [preview, V] = useState(null),
    [extra, H] = useState(false);
  const [chat, M] = useState([]),
    [order, O] = useState(null),
    [progress, T] = useState([]);
  const latest = useRef(null),
    last = chat.at(-1);
  const out = () => {
    sessionStorage.removeItem("token");
    location.reload();
  };
  async function api(path, data, method = data ? "POST" : "GET") {
    const response = await fetch(apiOrigin + "/api/" + path, {
      method,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: "Bearer " + token } : {}),
      },
      body: JSON.stringify(data),
    });
    if (response.status === 401 && token) out();
    if (response.ok && path === "chat/stream") return response;
    if (!response.headers.get("content-type")?.includes("application/json"))
      throw Error(
        "Unable to reach the API (HTTP " +
          response.status +
          "). Check your cart before retrying.",
      );
    const body = await response.json();
    if (!response.ok)
      throw Error(
        typeof body.detail === "string"
          ? body.detail
          : body.detail?.message || body.detail?.[0]?.msg || "Request failed",
      );
    return body;
  }
  async function run(fn) {
    if (busy) return;
    B(true);
    E("");
    try {
      await fn();
    } catch (e) {
      E(e.message);
    } finally {
      B(false);
    }
  }
  const submit = (fn) => (e) => {
    e.preventDefault();
    const f = e.currentTarget;
    run(() => {
      const fields = new FormData(f);
      const data = Object.fromEntries(fields);
      if (f.elements.namedItem("noAllergies")) {
        data.allergens = fields.getAll("allergens");
        if (!data.allergens.length && !fields.has("noAllergies")) {
          f.querySelector('[name="allergens"]').focus();
          throw Error("Choose your allergies or select No known allergies.");
        }
      }
      return fn(data, f);
    });
  };
  const refresh = async () => C(await api("cart"));
  const [history, setHistory] = useState(null);
  const [browseError, setBrowseError] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [limit, setLimit] = useState(6);
  const filters = useRef(null);
  async function browse(data = {}) {
    setBrowseError("");
    setLimit(6);
    R(null);
    try {
      const query = new URLSearchParams(
        Object.entries(data).filter(([, v]) => v.trim()),
      );
      const response = await api("restaurants?" + query);
      R(response.results);
    } catch (e) {
      setBrowseError(e.message);
    }
  }
  async function loadHistory(preferred) {
    setHistoryError("");
    try {
      const rows = (await api("orders")).orders;
      setHistory(rows);
      O(rows.find((row) => row.order_id === preferred) ?? rows[0] ?? null);
    } catch (e) {
      setHistoryError(e.message);
    }
  }
  async function initialize() {
    U(await api("profile"));
    await Promise.all([refresh(), browse(), loadHistory()]);
  }
  useEffect(() => {
    if (!token) return;
    B(true);
    initialize()
      .catch((e) => E(e.message))
      .finally(() => B(false));
  }, [token]);
  const available =
    (cart?.budget_remaining ?? user?.default_budget ?? 0) +
    (swap?.line_total ?? 0);
  const matches = results?.filter(
    (r) =>
      r.is_open &&
      r.dishes.some((d) => d.price * (swap?.quantity ?? 1) <= available),
  );
  function resetFilters() {
    filters.current?.reset();
    W(null);
    P("Explore");
    document.querySelector("header")?.scrollIntoView();
    return browse();
  }
  useEffect(() => {
    latest.current?.scrollIntoView({ block: "nearest" });
  }, [chat, progress]);
  useEffect(() => {
    if (!order || ["DELIVERED", "CANCELLED"].includes(order.status)) return;
    let valid = true;
    let pending = false;
    const id = setInterval(async () => {
      if (pending) return;
      pending = true;
      try {
        const o = await api("orders/" + order.order_id + "/tracking");
        if (valid) O(o);
      } catch (e) {
        if (valid) E(e.message);
      } finally {
        pending = false;
      }
    }, 5000);
    return () => {
      valid = false;
      clearInterval(id);
    };
  }, [order]);
  function clear() {
    V(null);
    H(false);
    W(null);
  }
  async function edit(path, data, method) {
    C(await api("cart/items" + path, data, method));
    if (!path || swap)
      document.getElementById("basket")?.scrollIntoView({ block: "nearest" });
    clear();
    M((old) => old.map((m) => ({ ...m, awaiting_confirmation: false })));
  }
  async function approve() {
    const confirmation_id = preview.confirmation_id;
    if (preview.snapshot.total > 2000 && !extra) {
      H(true);
      return;
    }
    try {
      if (extra)
        await api("orders/confirm-high-value", {
          confirmation_id,
          confirm: true,
        });
      const placed = await api("orders/place", { confirmation_id });
      O(placed);
      await loadHistory(placed.order_id);
      M([]);
    } finally {
      clear();
      await refresh();
    }
  }
  async function send(message, form) {
    T([]);
    clear();
    try {
      const stream = await api("chat/stream", {
        message,
        conversation_id: last?.conversation_id,
      });
      const reader = stream.body
        .pipeThrough(new TextDecoderStream())
        .getReader();
      let buffer = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done)
          throw Error("Connection ended. Check your cart before retrying.");
        buffer += value;
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) {
          const event = JSON.parse(line);
          if (event.error) throw Error(event.error);
          if (event.tool) {
            T((old) => [...old, event.tool]);
            continue;
          }
          M((old) => [...old, { ...event, question: message }]);
          form?.reset();
          for (const t of event.trace) {
            const result = t.outcome.structured_content;
            if (result?.order_id && result.status) {
              O(result);
              await loadHistory(result.order_id);
            }
          }
          return;
        }
      }
    } finally {
      T([]);
      await refresh();
    }
  }
  const button = (title, fn, label) => (
    <button
      aria-label={label}
      type="button"
      onClick={() => run(fn)}
      disabled={busy}
    >
      {title}
    </button>
  );
  return (
    <>
      <header>
        <strong>
          twiggy<span>•</span>
        </strong>
        <small>Simulation only</small>
        {user && (
          <nav>
            {["Genie", "Explore", "Profile"].map((x) => (
              <button
                key={x}
                aria-current={page === x ? "page" : undefined}
                onClick={() => P(x)}
              >
                {x}
              </button>
            ))}
            <a className="basket" href="#basket">
              Cart ({cart?.items.reduce((n, x) => n + x.quantity, 0) ?? 0})
            </a>
          </nav>
        )}
        {user && button("Sign out", out)}
      </header>
      {err && <p role="alert">{err}</p>}
      {busy && <div role="status">Working… {progress.join(" → ")}</div>}
      {!token ? (
        <form
          className="auth"
          onSubmit={submit(async (data) => {
            const { email, password } = data;
            const r = await api("auth/" + (signup ? "signup" : "login"), {
              email,
              password,
              ...(signup ? { profile: profile(data) } : {}),
            });
            sessionStorage.token = r.access_token;
            setToken(r.access_token);
          })}
        >
          <h1>
            {signup ? "Create account" : "Welcome back"}
            <span>.</span>
          </h1>
          <label>
            Email
            <input required autoComplete="email" name="email" type="email" />
          </label>
          <label>
            Password
            <input
              required
              name="password"
              type="password"
              minLength={signup ? 12 : 1}
              autoComplete={signup ? "new-password" : "current-password"}
              placeholder={
                signup ? "At least 12 characters" : "Enter your password"
              }
            />
          </label>
          {signup && <Profile />}
          <button className="primary" disabled={busy}>
            {signup ? "Sign up" : "Log in"}
          </button>
          {button(
            signup ? "Already registered? Log in" : "Create account",
            () => S(!signup),
          )}
        </form>
      ) : !user ? (
        button("Sign out", out)
      ) : (
        <main>
          <section>
            {page === "Profile" ? (
              <form
                onSubmit={submit(async (data) => {
                  U(await api("profile", profile(data), "PATCH"));
                  clear();
                  R(null);
                  M([]);
                  await Promise.all([refresh(), browse()]);
                  P("Explore");
                })}
              >
                <h1>Your preferences</h1>
                {user.email}
                <Profile user={user} />
                <button disabled={busy}>Save profile</button>
              </form>
            ) : page === "Explore" ? (
              <>
                <h1>Explore {user.city}</h1>
                <p>
                  {user.diet} dishes within your remaining budget of &#8377;
                  {available}. Profile allergy filters apply.
                </p>
                <form ref={filters} onSubmit={submit(browse)}>
                  <input
                    name="dish_name"
                    aria-label="dish name"
                    placeholder="Search dishes, e.g. dosa"
                  />
                  <details>
                    <summary>More filters</summary>
                    <fieldset>
                      {[
                        "cuisine",
                        "max_price",
                        "min_rating",
                        "max_eta_minutes",
                        "spice_level",
                      ].map((k) => (
                        <input
                          key={k}
                          aria-label={k.replaceAll("_", " ")}
                          name={k}
                          placeholder={
                            {
                              dish_name: "Dish name",
                              cuisine: "Cuisine",
                              max_price: "Max price (INR)",
                              min_rating: "Min rating (0 to 5)",
                              max_eta_minutes: "Max delivery time (min)",
                              spice_level: "Spice level (1 to 5)",
                            }[k]
                          }
                          inputMode={
                            k === "min_rating"
                              ? "decimal"
                              : k.startsWith("max_") || k === "spice_level"
                                ? "numeric"
                                : "text"
                          }
                        />
                      ))}
                    </fieldset>
                  </details>
                  <button className="primary" disabled={busy}>
                    Find food
                  </button>{" "}
                  {button("Reset filters", resetFilters)}
                </form>
                {swap && (
                  <p>
                    Replacing {swap.dish_name}{" "}
                    {button("Stop swap", () => W(null))}
                  </p>
                )}
                {browseError ? (
                  <p role="alert">
                    Could not load dishes for {user.city}. {browseError} Check
                    your city in Profile. {button("Retry", resetFilters)}{" "}
                    {button("Edit profile", () => P("Profile"))}
                  </p>
                ) : !results ? (
                  <p>Loading dishes...</p>
                ) : !matches.length ? (
                  <p>
                    No eligible dishes in {user.city}. Check your filters, diet,
                    allergens and remaining budget. Only open restaurants are
                    shown. {button("Check profile", () => P("Profile"))}
                  </p>
                ) : null}
                {!!matches?.length && <small>Photos illustrate dish categories. Check the listed allergens.</small>}
                {matches?.slice(0, limit).map((r) => (
                  <article className="restaurant" key={r.id}>
                    <h3>
                      {r.name} · ★ {r.rating}
                    </h3>
                    {button("Full menu", async () => {
                      const m = await api("restaurants/" + r.id + "/menu");
                      if (!m.restaurant.is_open)
                        throw Error("Restaurant is closed");
                      R([{ ...m.restaurant, full: true, dishes: m.dishes }]);
                      document.querySelector("header")?.scrollIntoView();
                    })}
                    {r.dishes
                      .filter(
                        (d) => d.price * (swap?.quantity ?? 1) <= available,
                      )
                      .slice(0, r.full ? undefined : 3)
                      .map((d) => (
                        <div className="row dish" key={d.id}>
                          <FoodPhoto name={d.name} />
                          <div>
                            <b>{d.name} · ₹{d.price}</b>
                            <small>
                              {d.veg_type} · Spice {d.spice_level}/5 ·{" "}
                              {d.estimated_delivery_minutes} min ·{" "}
                              {d.allergens.map(allergenLabel).join(", ") || "No listed allergens"}
                            </small>
                          </div>
                          {button(
                            swap ? "Swap" : "Add",
                            () =>
                              swap
                                ? edit("/" + swap.id + "/swap", {
                                    replacement_dish_id: d.id,
                                  })
                                : edit("", { dish_id: d.id }),
                            (swap ? "Swap for " : "Add ") + d.name,
                          )}
                        </div>
                      ))}
                  </article>
                ))}
                {matches?.length > limit &&
                  button("More restaurants", () => setLimit(limit + 6))}
              </>
            ) : (
              <>
                <small>
                  {user.city} / {user.diet} / ₹{user.default_budget}
                </small>
                <h1>
                  What sounds good<span>?</span>
                </h1>
                {!chat.length && (
                  <p>
                    Tell Genie what you like, how much you want to spend and
                    when you need it.
                  </p>
                )}
                <div className="thread" role="log" aria-label="Genie chat">
                  {chat.map((m, i) => (
                    <article key={i}>
                      <b>You · {m.question}</b>
                      <p>{m.message}</p>
                      {m.trace.map((t, j) => (
                        <details key={j}>
                          <summary>
                            {t.tool_name.replaceAll("_", " ")} ·{" "}
                            {t.outcome.is_error ? "Blocked" : "Done"} ·{" "}
                            {t.elapsed_ms} ms
                          </summary>
                          <pre>
                            {JSON.stringify(
                              { input: t.arguments, result: t.outcome },
                              null,
                              2,
                            )}
                          </pre>
                        </details>
                      ))}
                    </article>
                  ))}
                  <div ref={latest} />
                </div>
                {last?.awaiting_confirmation && (
                  <>
                    {button("Yes, approve", () => send("yes"))}
                    {button("Discard", () => send("no"))}
                  </>
                )}
                <form
                  className="row"
                  onSubmit={submit(({ message }, f) => send(message, f))}
                >
                  <input
                    name="message"
                    aria-label="Message Genie"
                    placeholder="Ask Genie…"
                    required
                  />
                  <button className="primary" disabled={busy}>
                    Send
                  </button>
                </form>
                {chat.length > 0 && button("New chat", () => M([]))}
              </>
            )}
          </section>
          <aside id="basket" tabIndex="-1">
            <h2>Your cart</h2>
            <small>{user.address || user.city}</small>
            {!cart?.items.length && (
              <>
                <p>Choose a dish and tap Add to start your cart.</p>
                {button("Browse dishes", resetFilters)}
              </>
            )}
            {cart?.items.map((x) => (
              <article className="cart-item" key={x.id}>
                <FoodPhoto name={x.dish_name} />
                <b>
                  {x.dish_name} · ₹{x.line_total}
                </b>
                <small>
                  {x.restaurant_name} / {x.quantity} x &#8377;{x.unit_price}{" "}
                  {x.ineligibility_reasons.join(", ").replaceAll("_", " ")}
                </small>
                {button(
                  x.quantity === 1 ? "Remove" : "−",
                  () =>
                    x.quantity === 1
                      ? edit("/" + x.id, undefined, "DELETE")
                      : edit("/" + x.id, { quantity: x.quantity - 1 }, "PATCH"),
                  (x.quantity === 1 ? "Remove " : "Decrease quantity of ") +
                    x.dish_name,
                )}{" "}
                {x.quantity}{" "}
                {button(
                  "+",
                  () => edit("/" + x.id, { quantity: x.quantity + 1 }, "PATCH"),
                  "Increase quantity of " + x.dish_name,
                )}
                {x.quantity > 1 &&
                  button("Remove", () => edit("/" + x.id, undefined, "DELETE"))}
                {button("Swap", () => {
                  filters.current?.reset();
                  W(x);
                  P("Explore");
                  document.querySelector("header")?.scrollIntoView();
                  return browse();
                })}
              </article>
            ))}
            <small>
              Budget left: ₹{cart?.budget_remaining ?? user.default_budget}
            </small>
            <h3 aria-live="polite">Total ₹{cart?.subtotal ?? 0}</h3>
            {preview ? (
              <article>
                <b>Exact preview · ₹{preview.snapshot.total}</b>
                {preview.snapshot.items.map((x) => (
                  <p key={x.cart_item_id}>
                    {x.restaurant_name} · {x.quantity} × {x.dish_name} @ ₹
                    {x.unit_price} = ₹{x.line_total}
                  </p>
                ))}
                <p>
                  {preview.snapshot.profile.address ||
                    preview.snapshot.profile.city}
                </p>
                <small>
                  {preview.snapshot.estimated_delivery_minutes} min · Expires{" "}
                  {new Date(preview.expires_at).toLocaleTimeString()}
                </small>
                {button(
                  extra
                    ? "Confirm again above ₹2,000"
                    : "Approve simulated order",
                  approve,
                )}
                {button("Discard", clear)}
              </article>
            ) : (
              !!cart?.items.length &&
              button("Review order", async () => {
                H(false);
                V(await api("orders/preview", {}));
              })
            )}
            <h2>Your orders</h2>
            {historyError && (
              <p role="alert">Order history unavailable. {historyError}</p>
            )}
            {history?.length === 0 && !order && (
              <p>
                After approval, your simulated order will appear here
                automatically. No ID needed.
              </p>
            )}
            {history?.length > 0 && (
              <label>
                Track an order
                <select
                  style={{ width: "100%" }}
                  value={order?.order_id ?? ""}
                  disabled={busy}
                  onChange={(e) => {
                    const id = e.target.value;
                    run(() => loadHistory(id));
                  }}
                >
                  {history.map((o) => (
                    <option key={o.order_id} value={o.order_id}>
                      {new Date(o.timestamps.placed).toLocaleString()} / &#8377;
                      {o.total} / {o.order_id}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {order && (
              <article aria-live="polite">
                <Timeline order={order} />
                <small>Order {order.order_id}</small>
                {order.items?.map((item, i) => (
                  <p key={i}>
                    {item.quantity} x {item.dish_name} / &#8377;
                    {item.line_total}
                  </p>
                ))}
                {order.total != null && <b>Total &#8377;{order.total}</b>}
                {["PLACED", "ACCEPTED"].includes(order.status) ? (
                  <>
                    <p>You can cancel until preparation begins.</p>
                    {button("Cancel order", async () => {
                      try {
                        O(
                          await api("orders/" + order.order_id + "/cancel", {}),
                        );
                      } finally {
                        await loadHistory(order.order_id);
                      }
                    })}
                  </>
                ) : null}
              </article>
            )}
            {button("Refresh orders", () => loadHistory(order?.order_id))}
          </aside>
        </main>
      )}
    </>
  );
}
createRoot(document.getElementById("root")).render(<App />);
