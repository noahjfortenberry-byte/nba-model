const O = require('../docs/odds.js');
const assert = require('assert');
const close = (a, b, t = 1e-3) => assert(Math.abs(a - b) < t, `${a} vs ${b}`);
close(O.implied(-110), 0.5238, 1e-4);          // break-even at -110 is 52.38%
close(O.implied(+150), 0.4);
close(O.implied(-200), 2 / 3, 1e-6);
assert(isNaN(O.implied(50)));                   // not a valid American price
const nv = O.noVig(-110, -110);
close(nv.fairA, 0.5, 1e-9); close(nv.hold, 0.04545, 1e-4);   // 4.5% margin on a standard line
const nv2 = O.noVig(-150, +130);
close(nv2.fairA + nv2.fairB, 1, 1e-9);
close(O.ev(0.5, -110), -0.04545, 1e-4);         // coin flip loses 4.5 cents per dollar
close(O.ev(0.5238, -110), 0, 2e-4);
close(O.ev(0.6, +100), 0.2, 1e-9);
assert.strictEqual(O.toAmerican(0.5), -100);
assert.strictEqual(O.toAmerican(0.75), -300);
assert.strictEqual(O.toAmerican(0.25), 300);
const p3 = O.parlay(3, -110, 0.5);              // 3 coin-flip legs at -110
close(p3.payoutMultiple, 6.9573, 1e-3);         // pays about +596
close(p3.ev, Math.pow(0.5 * (1 + 100 / 110), 3) - 1, 1e-9);
close(p3.ev, -0.1303, 1e-3);                    // about -13 cents per dollar
close(O.atLeast(1, 3, 0.5), 0.875, 1e-9);
close(O.atLeast(60, 100, 0.5), 0.0284, 1e-3);   // 60+ wins in 100 coin flips
close(O.atLeast(53, 100, 0.5), 0.3086, 1e-3);
assert.strictEqual(O.atLeast(0, 10, 0.5), 1);
const s = O.simulate(100, -110, 0.5, 4000, 7);
assert(s.p5 < s.p25 && s.p25 < s.p50 && s.p50 < s.p75 && s.p75 < s.p95);
assert(s.chanceUp > 0.2 && s.chanceUp < 0.45);  // a no-skill bettor is usually down after 100 bets
const s2 = O.simulate(100, -110, 0.5, 4000, 7);
assert.deepStrictEqual(s.results.slice(0, 20), s2.results.slice(0, 20));   // seeded
const s3 = O.simulate(1000, -110, 0.5, 2000, 7);
assert(s3.chanceUp < 0.15);                     // longer runs make the house edge show up
console.log('odds.js: all checks passed');
