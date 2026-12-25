import React from "react";

// The catalogue has names but no category field. These are illustrations only.
const categories = [
  [/vada pav/i, "vada-pav", "Vada pav in soft rolls"],
  [/dabeli/i, "vada-pav", "Stuffed street-food rolls"],
  [/pav bhaji/i, "pav-bhaji", "Pav with spiced bhaji"],
  [/fish fry/i, "fish", "Fried fish steak with herbs"],
  [/crab/i, "crab", "Crab in a spiced sauce"],
  [/prawn/i, "prawn", "Prawns in curry"],
  [/fried rice/i, "fried-rice", "Golden fried rice"],
  [/grilled chicken/i, "grilled", "Grilled chicken with vegetables"],
  [/rasmalai/i, "rasmalai", "Rasmalai in saffron milk"],
  [/fruit custard/i, "fruit", "Creamy fruit bowl"],
  [/upma/i, "upma", "South Indian breakfast with chutneys"],
  [/khichdi/i, "khichdi", "Bowl of khichdi with papad"],
  [/medu vada/i, "vada", "Golden medu vada with chutney"],
  [/pani puri/i, "pani", "Crisp pani puri shells"],
  [/bhel puri/i, "bhel", "Bhel puri with crunchy sev"],
  [/chikki/i, "chikki", "Peanut and seed brittle"],
  [/jeera rice/i, "jeera", "Cumin rice on a platter"],
  [/chole/i, "chole", "Chickpea curry and puffed bread"],
  [/paratha/i, "paratha", "Paratha with butter and sides"],
  [/paneer tikka/i, "tikka", "Grilled paneer tikka with herbs"],
  [/chilli paneer/i, "chilli", "Chilli paneer with peppers"],
  [/manchurian/i, "manchurian", "Manchurian balls in sauce"],
  [/kung pao/i, "kung-pao", "Kung pao chicken"],
  [/paneer biryani|veg dum biryani|egg biryani/i, "rice", "Spiced biryani rice"],
  [/kadai paneer|paneer butter/i, "paneer", "Paneer cubes in rich gravy"],
  [/dal makhani/i, "dal", "Dal makhani with cream"],
  [/veg thali/i, "veg-thali", "Indian thali with rice and small dishes"],
  [/chicken biryani|mutton biryani/i, "biryani", "Biryani in a serving pot"],
  [/sprouts/i, "sprouts", "Fresh bean sprouts"],
  [/quinoa/i, "quinoa", "Quinoa salad with vegetables"],
  [/lemon rice/i, "lemon", "Yellow lemon rice"],
  [/butter chicken|chettinad chicken/i, "chicken", "Chicken curry with cream"],
  [/rogan josh/i, "lamb", "Lamb curry in a bowl"],
  [/dosa/i, "dosa", "Golden dosa with chutneys"],
  [/noodles/i, "noodles", "Stir-fried noodles"],
  [/roll/i, "wrap", "Stuffed wrap"],
  [/brownie/i, "cake", "Chocolate dessert squares"],
  [/gulab jamun/i, "sweet", "Gulab jamun in syrup"],
  [/idli/i, "idli", "Steamed idli with chutney"],
];
const fallback = ["thali", "Indian dishes with bread"];

export function FoodPhoto({ name }) {
  const [, file, alt] = categories.find(([pattern]) => pattern.test(name)) ?? [null, ...fallback];
  return (
    <img className="food-photo" loading="lazy" width="112" height="112"
      src={`/assets/food/${file}.jpg`} alt={`${alt} (illustrative)`}
      onError={({ currentTarget: img }) => {
        if (img.getAttribute("src") === "/assets/food/thali.jpg") return;
        img.src = "/assets/food/thali.jpg";
        img.alt = fallback[1] + " (illustrative)";
      }}
    />
  );
}

const steps = [
  ["PLACED", "Order placed"],
  ["ACCEPTED", "Accepted"],
  ["PREPARING", "Preparing & packing"],
  ["OUT_FOR_DELIVERY", "Out for delivery"],
  ["DELIVERED", "Delivered"],
];

export function Timeline({ order }) {
  const { status, timestamps, estimated_delivery_minutes: minutes } = order;
  if (!timestamps) return <b>Simulated order · {status} · Loading tracking details…</b>;
  const cancelled = status === "CANCELLED";
  const stages = cancelled
    ? [...steps.filter(([key]) => timestamps[key.toLowerCase()]), ["CANCELLED", "Cancelled"]]
    : steps;
  const remaining = Math.ceil((Date.parse(timestamps.placed) - Date.now()) / 60000 + minutes);
  return (
    <section className="tracking" aria-label="Simulated delivery timeline">
      <b>Simulated order · {status.replaceAll("_", " ")}</b>
      {!cancelled && status !== "DELIVERED" && minutes != null && Number.isFinite(remaining) && (
        <p>{remaining > 0 ? `Estimated time left: ${remaining} min` : "Estimated arrival time has passed"}</p>
      )}
      <small>Recorded times · local time</small>
      <ol>
        {stages.map(([key, label]) => {
          const stamp = timestamps[key.toLowerCase()];
          return (
            <li key={key} className={stamp ? "reached" : ""}
                aria-current={status === key ? "step" : undefined}>
              {label}
              {stamp && <time dateTime={stamp}>{new Date(stamp).toLocaleString()}</time>}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
