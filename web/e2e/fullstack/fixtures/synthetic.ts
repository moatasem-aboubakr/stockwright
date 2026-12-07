/**
 * Small synthetic CSV files for the full-stack journey (no real data): 12 SKUs with 80 weeks of steady,
 * noisy weekly demand ending last week, a product file and an inventory snapshot. The order file also
 * carries a few broken rows, so the validation report has something to hold back.
 *
 * Demand is level with noise, so a smoothing model clearly beats the seasonal naive benchmark (last year's
 * same week) and the promotion gate promotes it. Generation is deterministic for a given "today".
 */

const SKUS = 12;
const WEEKS = 80;
const DAY_MS = 86_400_000;

/** Mulberry32: a tiny seeded generator, so every run uploads the same history relative to today. */
function generator(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4_294_967_296;
  };
}

function isoDate(ms: number): string {
  return new Date(ms).toISOString().slice(0, 10);
}

/** Monday 00:00 UTC of the week before the current one: the last complete week. */
function lastClosedMonday(now: number): number {
  const today = Math.floor(now / DAY_MS) * DAY_MS;
  const weekday = (new Date(today).getUTCDay() + 6) % 7; // Monday = 0
  return today - (weekday + 7) * DAY_MS;
}

export interface SyntheticFiles {
  orders: string;
  products: string;
  inventory: string;
  skus: string[];
  /** Data rows of the order file that the validation holds back. */
  brokenRows: number;
}

export function syntheticFiles(now = Date.now()): SyntheticFiles {
  const random = generator(20_261_207);
  const lastMonday = lastClosedMonday(now);
  const firstMonday = lastMonday - (WEEKS - 1) * 7 * DAY_MS;
  const skus = Array.from({ length: SKUS }, (_, i) => `SYN-${String(i + 1).padStart(3, "0")}`);
  const orderRows: string[] = ["order_id,sku,ordered_at,quantity,unit_price"];
  const productRows: string[] = [
    "sku,description,unit_cost,unit_price,moq,case_pack,lead_time_mean_weeks,lead_time_cv",
  ];
  const inventoryRows: string[] = ["sku,as_of,on_hand,on_order"];
  let orderNumber = 100_000;
  const level = skus.map((_, i) => 20 + 6 * i);
  skus.forEach((sku, i) => {
    const price = (4 + i * 0.75).toFixed(2);
    productRows.push(
      `${sku},Synthetic item ${i + 1},${(Number(price) * 0.6).toFixed(2)},${price},1,${i % 3 === 0 ? 6 : 1},2,0.3`,
    );
    inventoryRows.push(`${sku},${isoDate(lastMonday + 6 * DAY_MS)},${(level[i] ?? 20) * 2},0`);
  });
  for (let week = 0; week < WEEKS; week += 1) {
    const monday = firstMonday + week * 7 * DAY_MS;
    skus.forEach((sku, i) => {
      const mean = level[i] ?? 20;
      // Level demand with about 20% noise, split into two to four order lines on different days.
      const demand = Math.max(1, Math.round(mean * (0.8 + 0.4 * random())));
      const lines = 2 + Math.floor(random() * 3);
      let left = demand;
      for (let line = 0; line < lines && left > 0; line += 1) {
        const quantity = line === lines - 1 ? left : Math.max(1, Math.round(demand / lines));
        left -= quantity;
        orderNumber += 1;
        const day = monday + Math.floor(random() * 6) * DAY_MS + 10 * 3_600_000;
        orderRows.push(
          `${orderNumber},${sku},${new Date(day).toISOString().slice(0, 19)}Z,${quantity},${(4 + i * 0.75).toFixed(2)}`,
        );
      }
    });
  }
  // Broken rows: a zero price, an unreadable date, a non-numeric quantity, and an exact duplicate line.
  const duplicate = orderRows[1] ?? "";
  orderRows.push(
    `900001,SYN-001,${isoDate(lastMonday)},3,0`,
    `900002,SYN-002,not-a-date,3,4.75`,
    `900003,SYN-003,${isoDate(lastMonday)},three,5.50`,
    duplicate,
  );
  return {
    orders: orderRows.join("\n") + "\n",
    products: productRows.join("\n") + "\n",
    inventory: inventoryRows.join("\n") + "\n",
    skus,
    brokenRows: 4,
  };
}
