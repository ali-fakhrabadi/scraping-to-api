// k6 load test for the read API: a mix of list, filter, search and detail requests.
//
//   docker compose -f loadtest/compose.yaml run --rm k6 run -e RATE=50 /scripts/api.js
//
// RATE requests per second (constant arrival rate) for DURATION. Results go to
// /out/summary-<rate>rps.json. Thresholds only guard errors; latency is what we measure.
import http from "k6/http";
import { check, fail } from "k6";

const BASE = __ENV.API_URL || "http://api:8000";
const RATE = Number(__ENV.RATE || 50);
const DURATION = __ENV.DURATION || "60s";

export const options = {
  scenarios: {
    mixed: {
      executor: "constant-arrival-rate",
      rate: RATE,
      timeUnit: "1s",
      duration: DURATION,
      preAllocatedVUs: Math.max(10, RATE / 2),
      maxVUs: Math.max(50, RATE * 2),
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    checks: ["rate>0.99"],
  },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

function getJson(path) {
  const res = http.get(`${BASE}${path}`);
  if (res.status !== 200) fail(`setup: ${path} answered ${res.status}`);
  return res.json();
}

export function setup() {
  const categories = getJson("/v1/categories").map((c) => c.name);
  const books = getJson("/v1/books?page_size=100").items.map((b) => b.upc);
  const tags = getJson("/v1/tags?limit=30").map((t) => t.tag);
  const authors = getJson("/v1/authors?page_size=100").items.map((a) => a.slug);
  const total = getJson("/v1/books?page_size=1").total;
  if (!categories.length || !books.length || !tags.length || !authors.length) {
    fail("setup: the database looks empty; run the crawls first");
  }
  return { categories, books, tags, authors, pages: Math.ceil(total / 20) };
}

const pick = (list) => list[Math.floor(Math.random() * list.length)];
const words = ["the", "love", "life", "night", "girl", "history", "world", "secret"];

export default function (data) {
  const r = Math.random();
  let path;
  let name;
  if (r < 0.25) {
    path = `/v1/books?page=${1 + Math.floor(Math.random() * data.pages)}&page_size=20`;
    name = "books: page";
  } else if (r < 0.45) {
    path = `/v1/books?category=${encodeURIComponent(pick(data.categories))}&min_rating=3&sort=-price`;
    name = "books: category + rating + sort";
  } else if (r < 0.55) {
    path = `/v1/books?q=${pick(words)}&in_stock=true&max_price=40`;
    name = "books: title search";
  } else if (r < 0.7) {
    path = `/v1/books/${pick(data.books)}`;
    name = "books: detail";
  } else if (r < 0.85) {
    path = `/v1/quotes?tag=${encodeURIComponent(pick(data.tags))}&page_size=10`;
    name = "quotes: by tag";
  } else if (r < 0.95) {
    path = `/v1/authors/${pick(data.authors)}`;
    name = "authors: detail";
  } else {
    path = "/v1/runs?page_size=10";
    name = "runs";
  }
  const res = http.get(`${BASE}${path}`, { tags: { name } });
  check(res, { "status 200": (x) => x.status === 200 });
}

export function handleSummary(data) {
  const keep = {
    rate: RATE,
    duration: DURATION,
    finished_at: new Date().toISOString(),
    metrics: {
      http_reqs: data.metrics.http_reqs.values,
      http_req_failed: data.metrics.http_req_failed.values,
      http_req_duration: data.metrics.http_req_duration.values,
      checks: data.metrics.checks.values,
      dropped_iterations: data.metrics.dropped_iterations
        ? data.metrics.dropped_iterations.values
        : { count: 0 },
    },
  };
  return {
    stdout: JSON.stringify(keep.metrics.http_req_duration, null, 1) + "\n",
    [`/out/summary-${RATE}rps.json`]: JSON.stringify(keep, null, 2) + "\n",
  };
}
