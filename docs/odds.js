/* Betting math used by learn.html. Pure functions, no network, no tracking. */
(function (root) {
  'use strict';

  // American odds -> probability the price implies (includes the sportsbook's cut)
  function implied(o) {
    if (!isFinite(o) || o === 0 || Math.abs(o) < 100) return NaN;
    return o < 0 ? -o / (-o + 100) : 100 / (o + 100);
  }
  // Profit on a 1-unit stake if the bet wins
  function profitPerUnit(o) { return o < 0 ? 100 / -o : o / 100; }
  function decimal(o) { return 1 + profitPerUnit(o); }
  // Probability -> American odds
  function toAmerican(p) {
    if (!(p > 0 && p < 1)) return NaN;
    return p >= 0.5 ? -Math.round((100 * p) / (1 - p)) : Math.round((100 * (1 - p)) / p);
  }
  // Two-sided market: remove the sportsbook's margin ("vig") proportionally
  function noVig(oA, oB) {
    var a = implied(oA), b = implied(oB), t = a + b;
    return { a: a, b: b, total: t, hold: 1 - 1 / t, fairA: a / t, fairB: b / t };
  }
  // Expected profit per 1 unit staked, if your true win probability is p
  function ev(p, o) { return p * profitPerUnit(o) - (1 - p); }

  // Parlay of n identical legs
  function parlay(n, o, p) {
    var d = Math.pow(decimal(o), n);
    var hit = Math.pow(p, n);
    return { payoutMultiple: d, profit: d - 1, hitChance: hit, ev: hit * d - 1,
             breakevenChance: 1 / d };
  }

  // Binomial: probability of at least w wins in n bets if every bet wins with probability p
  function logChoose(n, k) {
    var s = 0;
    for (var i = 1; i <= k; i++) s += Math.log((n - k + i) / i);
    return s;
  }
  function atLeast(w, n, p) {
    if (w <= 0) return 1;
    if (w > n) return 0;
    var total = 0;
    for (var k = w; k <= n; k++) {
      total += Math.exp(logChoose(n, k) + k * Math.log(p) + (n - k) * Math.log(1 - p));
    }
    return Math.min(1, total);
  }

  // Seeded generator so a given set of inputs always shows the same picture
  function rng(seed) {
    var s = seed >>> 0;
    return function () {
      s = (s + 0x6D2B79F5) >>> 0;
      var t = s;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }
  // Simulate many bettors each placing n bets at odds o with true win chance p
  function simulate(n, o, p, runs, seed) {
    var r = rng(seed || 1), win = profitPerUnit(o), out = new Array(runs);
    for (var i = 0; i < runs; i++) {
      var w = 0;
      for (var j = 0; j < n; j++) if (r() < p) w++;
      out[i] = w * win - (n - w);
    }
    out.sort(function (a, b) { return a - b; });
    var q = function (x) { return out[Math.min(runs - 1, Math.floor(x * runs))]; };
    var up = 0;
    for (var k = 0; k < runs; k++) if (out[k] > 0) up++;
    return { results: out, p5: q(0.05), p25: q(0.25), p50: q(0.5), p75: q(0.75), p95: q(0.95),
             chanceUp: up / runs };
  }

  var api = { implied: implied, profitPerUnit: profitPerUnit, decimal: decimal, toAmerican: toAmerican,
              noVig: noVig, ev: ev, parlay: parlay, atLeast: atLeast, simulate: simulate };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Odds = api;
})(typeof window !== 'undefined' ? window : this);
