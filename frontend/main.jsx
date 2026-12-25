import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";

const apiOrigin = import.meta.env.VITE_API_ORIGIN || "";
if (
  apiOrigin &&
  (!apiOrigin.startsWith("https://") || new URL(apiOrigin).origin !== apiOrigin)
) {
  throw new Error(
    "Set VITE_API_ORIGIN to an exact HTTPS origin without trailing slash",
  );
}

function Profile({ user = {} }) {
  return (
    <fieldset>
      {[
        "city",
        "address",
        "latitude",
        "longitude",
        "default_budget",
        "allergens",
      ].map((k) => (
        <label key={k}>
          {k === "allergens"
            ? "Allergens (comma separated)"
            : k.replace("_", " ")}
          <input
            name={k}
            type={k === "default_budget" ? "number" : "text"}
            min={k === "default_budget" ? 0 : undefined}
            max={k === "default_budget" ? 1000000 : undefined}
            placeholder={
              {
                allergens: "e.g. peanut, dairy",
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
      ))}
      <label>
        Diet
        <select name="diet" defaultValue={user.diet}>
          {["veg", "jain", "eggetarian", "nonveg"].map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
      </label>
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
    city,
    address: address || null,
    latitude: latitude || null,
    longitude: longitude || null,
    diet,
    allergens: allergens
      .split(",")
      .map((x) => x.trim())
      .filter(Boolean),
    default_budget: Number(default_budget),
  };
}
function App() {
  const [token, setToken] = useState(sessionStorage.token || ""),
    [user, U] = useState(null),
    [signup, S] = useState(false);
  const [page, P] = useState("Genie"),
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
    run(() => fn(Object.fromEntries(new FormData(f)), f));
  };
  const refresh = async () => C(await api("cart"));
  useEffect(() => {
    if (token)
      run(async () => {
        U(await api("profile"));
        await refresh();
      });
  }, [token]);
  useEffect(() => {
    latest.current?.scrollIntoView({ block: "nearest" });
  }, [chat, progress]);
  useEffect(() => {
    if (!order || ["DELIVERED", "CANCELLED"].includes(order.status)) return;
    let valid = true;
    const id = setInterval(async () => {
      try {
        const o = await api("orders/" + order.order_id + "/tracking");
        if (valid) O(o);
      } catch (e) {
        if (valid) E(e.message);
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
      O(await api("orders/place", { confirmation_id }));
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
            if (result?.order_id && result.status) O(result);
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
                  await refresh();
                  P("Genie");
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
                <form
                  onSubmit={submit(async (data) =>
                    R(
                      (
                        await api(
                          "restaurants?" +
                            new URLSearchParams(
                              Object.entries(data).filter(([, v]) => v),
                            ),
                        )
                      ).results,
                    ),
                  )}
                >
                  <fieldset>
                    {[
                      "dish_name",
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
                  <button className="primary" disabled={busy}>
                    Find food
                  </button>
                </form>
                {swap && (
                  <p>
                    Replacing {swap.dish_name}{" "}
                    {button("Stop swap", () => W(null))}
                  </p>
                )}
                {results?.length === 0 && <p>No matches. Try fewer filters.</p>}
                {results?.map((r) => (
                  <article key={r.id}>
                    <h3>
                      {r.name} · ★ {r.rating}
                    </h3>
                    {button("Full menu", async () => {
                      const m = await api("restaurants/" + r.id + "/menu");
                      R([{ ...m.restaurant, dishes: m.dishes }]);
                    })}
                    {r.dishes.map((d) => (
                      <div className="row" key={d.id}>
                        <div>
                          {d.name} · ₹{d.price}
                          <small>
                            {d.veg_type} · Spice {d.spice_level}/5 ·{" "}
                            {d.estimated_delivery_minutes} min ·{" "}
                            {d.allergens.join(", ") || "No listed allergens"}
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
              <p>Find something in Explore or ask Genie.</p>
            )}
            {cart?.items.map((x) => (
              <article key={x.id}>
                <b>
                  {x.dish_name} · ₹{x.line_total}
                </b>
                <small>
                  {x.restaurant_name}{" "}
                  {x.ineligibility_reasons.join(", ").replaceAll("_", " ")}
                </small>
                {button(
                  "−",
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
                {button("Swap", () => {
                  W(x);
                  P("Explore");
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
            <h2>Track simulation</h2>
            {order && (
              <article>
                {order.status}
                <small>{order.order_id}</small>
                {["PLACED", "ACCEPTED"].includes(order.status) &&
                  button("Cancel order", async () =>
                    O(await api("orders/" + order.order_id + "/cancel", {})),
                  )}
              </article>
            )}
            <form
              onSubmit={submit(async ({ id }) =>
                O(await api("orders/" + encodeURIComponent(id) + "/tracking")),
              )}
            >
              <input
                aria-label="Order ID"
                name="id"
                placeholder="Order ID"
                required
              />
              <button disabled={busy}>Track</button>
            </form>
          </aside>
        </main>
      )}
    </>
  );
}
createRoot(document.getElementById("root")).render(<App />);
