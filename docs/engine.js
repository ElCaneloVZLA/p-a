/**
 * Offline Client-Side Poker Engine for Poker Advisor PWA (iPhone & Desktop)
 * Zero backend required: 7-card bitmask evaluator, 2,000-run Monte Carlo equity,
 * preflop JSON range lookup, and exploitative TAG postflop decision engine.
 */
(function (global) {
  "use strict";

  const RANKS = "23456789TJQKA";
  const SUITS = "shdc";
  const RANK_TO_IDX = {};
  for (let i = 0; i < RANKS.length; i++) RANK_TO_IDX[RANKS[i]] = i;
  const SUIT_TO_IDX = { s: 0, h: 1, d: 2, c: 3 };

  const VALID_POSITIONS = ["UTG", "MP", "CO", "BTN", "SB", "BB"];

  const FOUR_BET_STD_EARLY = new Set(["AA", "KK", "QQ", "AKs", "AKo"]);
  const FOUR_BET_STD_LATE = new Set(["AA", "KK", "QQ", "JJ", "AKs", "AKo", "A5s"]);
  const FOUR_BET_REC = new Set(["AA", "KK", "QQ", "AKs", "AKo"]);
  const FOUR_BET_NIT = new Set(["AA", "KK"]);
  const FOUR_BET_MANIAC = new Set(["AA", "KK", "QQ", "JJ", "TT", "AKs", "AQs", "AKo", "AQo"]);

  const CALL_3BET_STD_OOP = new Set(["JJ", "TT", "99", "AQs", "AJs", "KQs", "AQo"]);
  const CALL_3BET_STD_IP = new Set(["JJ", "TT", "99", "88", "AQs", "AJs", "ATs", "KQs", "KJs", "QJs", "JTs", "AQo"]);
  const CALL_3BET_REC = new Set(["JJ", "TT", "99", "88", "77", "AQs", "AJs", "KQs", "QJs", "JTs", "AQo"]);
  const CALL_3BET_NIT = new Set(["QQ", "JJ", "TT", "AKs", "AKo"]);
  const CALL_3BET_MANIAC = new Set(["99", "88", "77", "66", "AJs", "ATs", "A9s", "KQs", "KJs", "KTs", "QJs", "QTs", "JTs", "AJo", "ATo", "KQo"]);

  const DEFAULT_3BET_VILLAIN_RANGE = "TT+, AQs+, AKo, KQs";
  const DEFAULT_3BET_VILLAIN_RANGE_NIT = "QQ+, AKs, AKo";
  const DEFAULT_3BET_VILLAIN_RANGE_MANIAC = "77+, A8s+, ATo+, KTs+, KJo+, QJs, JTs";
  const DEFAULT_5BET_VILLAIN_RANGE = "QQ+, AKs, AKo";
  const DEFAULT_5BET_VILLAIN_RANGE_NIT = "AA, KK";
  const DEFAULT_5BET_VILLAIN_RANGE_MANIAC = "TT+, AQs+, AKo";
  const FIVE_BET_SHOVE = new Set(["AA", "KK"]);
  const FIVE_BET_CALL_STD = new Set(["QQ", "AKs"]);
  const FIVE_BET_CALL_MANIAC = new Set(["QQ", "JJ", "AKs", "AKo"]);

  const PROFILE_NAMES_ES = {
    standard: "mesa normal (GGPoker)",
    recreational: "rival pagador (no se tira)",
    nit: "rival muy cerrado (Nit)",
    maniac: "rival maníaco (hiper-agresivo)",
  };

  function normalizeProfile(raw) {
    const k = String(raw || "standard").trim().toLowerCase();
    if (k === "recreational" || k === "pagador" || k === "station" || k === "fish" || k === "recreativa") return "recreational";
    if (k === "nit" || k === "cerrado" || k === "roca" || k === "tight") return "nit";
    if (k === "maniac" || k === "maniaco" || k === "maníaco" || k === "lag" || k === "agresivo") return "maniac";
    return "standard";
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function resolveHistoryRange(handHistory, profile) {
    if (!Array.isArray(handHistory) || handHistory.length === 0) {
      return { range: null, summary: null, priorReraise: false };
    }
    const events = new Set(handHistory.map((e) => String(e).trim().toLowerCase()).filter(Boolean));
    const hasPf5Bet = events.has("pf_5bet");
    const hasPf3Bet = events.has("pf_3bet");
    const hasPfRaise = events.has("pf_raise");
    const post4Bets = ["flop_4bet", "turn_4bet", "river_4bet"].filter((k) => events.has(k));
    const postRaises = ["flop_raise", "turn_raise", "river_raise"].filter((k) => events.has(k));
    const postBig = ["flop_big_bet", "turn_big_bet", "river_big_bet"].filter((k) => events.has(k));

    if (hasPf5Bet) {
      if (profile === "nit") return { range: DEFAULT_5BET_VILLAIN_RANGE_NIT, summary: "Bote 5-Bet vs Nit (AA, KK)", priorReraise: true };
      if (profile === "maniac") return { range: DEFAULT_5BET_VILLAIN_RANGE_MANIAC, summary: "Bote 5-Bet vs Maníaco (TT+, AQs+, AK)", priorReraise: true };
      return { range: DEFAULT_5BET_VILLAIN_RANGE, summary: "Bote 5-Bet / All-in preflop (QQ+, AK)", priorReraise: true };
    }
    if (post4Bets.length > 0) {
      const rng = profile === "nit" ? "top 4%" : profile === "recreational" ? "top 5%" : profile === "maniac" ? "top 12%" : "top 7%";
      const st = events.has("turn_4bet") ? "Turn" : "Flop";
      return { range: rng, summary: `4-Bet / All-in en ${st} (${rng})`, priorReraise: true };
    }
    if ((hasPf3Bet && postRaises.length > 0) || postRaises.length >= 2) {
      const rng = profile === "nit" ? "top 6%" : profile === "recreational" ? "top 8%" : profile === "maniac" ? "top 16%" : "top 10%";
      const lbl = hasPf3Bet ? "Bote 3-Bet + resubida" : "Múltiples resubidas";
      return { range: rng, summary: `${lbl} (${rng})`, priorReraise: true };
    }
    if (postRaises.length > 0) {
      const rng = profile === "nit" ? "top 9%" : profile === "recreational" ? "top 12%" : profile === "maniac" ? "top 24%" : "top 16%";
      const st = events.has("turn_raise") ? "Turn" : "Flop";
      return { range: rng, summary: `Resubida en ${st} (${rng})`, priorReraise: true };
    }
    if (hasPf3Bet) {
      if (profile === "nit") return { range: DEFAULT_3BET_VILLAIN_RANGE_NIT, summary: "Bote 3-Bet vs Nit (QQ+, AK)", priorReraise: true };
      if (profile === "maniac") return { range: DEFAULT_3BET_VILLAIN_RANGE_MANIAC, summary: "Bote 3-Bet vs Maníaco (amplio)", priorReraise: true };
      return { range: DEFAULT_3BET_VILLAIN_RANGE, summary: "Bote 3-Bet preflop (Top 10%)", priorReraise: true };
    }
    if (postBig.length > 0) {
      const rng = profile === "nit" ? "top 14%" : profile === "recreational" ? "top 30%" : profile === "maniac" ? "top 40%" : "top 22%";
      const st = events.has("turn_big_bet") ? "Turn" : "Flop";
      return { range: rng, summary: `Apuesta fuerte en ${st} (${rng})`, priorReraise: false };
    }
    if (hasPfRaise) {
      const rng = profile === "nit" ? "top 12%" : profile === "recreational" ? "top 32%" : profile === "maniac" ? "top 44%" : "top 24%";
      return { range: rng, summary: `Rival abrió preflop (${rng})`, priorReraise: false };
    }
    return { range: null, summary: null, priorReraise: false };
  }

  const ACTION_LABELS_ES = {
    FOLD: "RETIRARSE",
    CHECK: "PASAR GRATIS",
    CALL: "IGUALAR (PAGAR)",
    RAISE: "SUBIR / APOSTAR",
  };

  const POSITION_LABELS_ES = {
    UTG: "UTG (primero en hablar)",
    MP: "MP (posición media)",
    CO: "CO (penúltimo)",
    BTN: "BTN (Botón, mejor posición)",
    SB: "SB (Ciega Pequeña)",
    BB: "BB (Ciega Grande)",
  };

  const RANK_NAMES_ES = {
    A: "As", K: "Rey", Q: "Reina", J: "Jota", T: "10",
    "9": "9", "8": "8", "7": "7", "6": "6", "5": "5", "4": "4", "3": "3", "2": "2",
  };

  const RANK_PLURAL_ES = {
    A: "Ases", K: "Reyes", Q: "Reinas", J: "Jotas", T: "10s",
    "9": "9s", "8": "8s", "7": "7s", "6": "6s", "5": "5s", "4": "4s", "3": "3s", "2": "2s",
  };

  const HAND_ORDER_169 = [
    "AA", "KK", "QQ", "AKs", "JJ", "AQs", "KQs", "AJs", "KJs", "TT",
    "AKo", "ATs", "QJs", "KTs", "QTs", "JTs", "99", "AQo", "A9s", "KQo",
    "88", "K9s", "T9s", "A8s", "Q9s", "J9s", "AJo", "A5s", "77", "A7s",
    "KJo", "A4s", "A3s", "A6s", "QJo", "66", "K8s", "T8s", "A2s", "98s",
    "J8s", "ATo", "Q8s", "K7s", "KTo", "55", "JTo", "87s", "QTo", "44",
    "33", "22", "K6s", "97s", "K5s", "76s", "T7s", "K4s", "K3s", "K2s",
    "Q7s", "86s", "65s", "J7s", "54s", "Q6s", "75s", "96s", "Q5s", "64s",
    "Q4s", "Q3s", "T9o", "T6s", "Q2s", "A9o", "53s", "85s", "J6s", "J9o",
    "K9o", "J5s", "Q9o", "43s", "74s", "J4s", "J3s", "95s", "J2s", "63s",
    "A8o", "52s", "T5s", "84s", "T4s", "T3s", "42s", "T2s", "98o", "T8o",
    "A5o", "A7o", "73s", "A4o", "32s", "94s", "93s", "J8o", "A3o", "62s",
    "92s", "K8o", "A6o", "87o", "Q8o", "83s", "A2o", "82s", "97o", "72s",
    "76o", "K7o", "65o", "T7o", "K6o", "86o", "54o", "K5o", "J7o", "75o",
    "Q7o", "K4o", "K3o", "96o", "K2o", "64o", "Q6o", "53o", "85o", "T6o",
    "Q5o", "43o", "Q4o", "Q3o", "74o", "Q2o", "J6o", "63o", "J5o", "95o",
    "52o", "J4o", "J3o", "42o", "J2o", "84o", "T5o", "T4o", "32o", "T3o",
    "73o", "T2o", "62o", "94o", "93o", "92o", "83o", "82o", "72o",
  ];

  // --- Precomputed 13-bit lookup tables (size 8192 = 2^13) ---
  const POPCOUNT = new Uint8Array(8192);
  const STRAIGHT_HIGH = new Uint8Array(8192);
  const TOP1_RANK = new Uint8Array(8192);
  const TOP2_SCORE = new Int32Array(8192);
  const TOP3_SCORE = new Int32Array(8192);
  const TOP5_SCORE = new Int32Array(8192);

  const STRAIGHT_MASKS = [
    [0b1111100000000, 12],
    [0b0111110000000, 11],
    [0b0011111000000, 10],
    [0b0001111100000, 9],
    [0b0000111110000, 8],
    [0b0000011111000, 7],
    [0b0000001111100, 6],
    [0b0000000111110, 5],
    [0b0000000011111, 4],
    [0b1000000001111, 3], // Wheel: A-2-3-4-5
  ];

  (function initLookupTables() {
    for (let mask = 0; mask < 8192; mask++) {
      let cnt = 0;
      const bits = [];
      for (let r = 12; r >= 0; r--) {
        if ((mask & (1 << r)) !== 0) {
          cnt++;
          if (bits.length < 5) bits.push(r);
        }
      }
      POPCOUNT[mask] = cnt;
      TOP1_RANK[mask] = bits.length > 0 ? bits[0] : 0;
      TOP2_SCORE[mask] = bits.length >= 2 ? (bits[0] << 4) | bits[1] : (bits[0] || 0);
      TOP3_SCORE[mask] =
        bits.length >= 3
          ? (bits[0] << 8) | (bits[1] << 4) | bits[2]
          : TOP2_SCORE[mask];
      TOP5_SCORE[mask] =
        bits.length >= 5
          ? (bits[0] << 16) | (bits[1] << 12) | (bits[2] << 8) | (bits[3] << 4) | bits[4]
          : TOP3_SCORE[mask];

      for (let i = 0; i < STRAIGHT_MASKS.length; i++) {
        if ((mask & STRAIGHT_MASKS[i][0]) === STRAIGHT_MASKS[i][0]) {
          STRAIGHT_HIGH[mask] = STRAIGHT_MASKS[i][1];
          break;
        }
      }
    }
  })();

  // Precompute all 1,326 canonical two-card combos (packed as (c1 << 6) | c2 where card = rank*4 + suit)
  const CANONICAL_COMBOS = {};
  (function initCanonicalCombos() {
    for (let c1 = 0; c1 < 52; c1++) {
      const r1 = c1 >> 2;
      const s1 = c1 & 3;
      for (let c2 = c1 + 1; c2 < 52; c2++) {
        const r2 = c2 >> 2;
        const s2 = c2 & 3;
        let key;
        if (r1 === r2) {
          key = RANKS[r1] + RANKS[r2];
        } else {
          const hi = r1 > r2 ? RANKS[r1] : RANKS[r2];
          const lo = r1 > r2 ? RANKS[r2] : RANKS[r1];
          key = hi + lo + (s1 === s2 ? "s" : "o");
        }
        if (!CANONICAL_COMBOS[key]) CANONICAL_COMBOS[key] = [];
        CANONICAL_COMBOS[key].push([c1, c2]);
      }
    }
  })();

  /**
   * Exact, allocation-free evaluator for 5, 6, or 7 cards (card int 0..51, rank = c>>2, suit = c&3).
   * Higher score = stronger hand. Category = score >> 20 (0=High Card .. 8=Straight Flush).
   */
  function evaluateCards(cards, len) {
    let s0 = 0, s1 = 0, s2 = 0, s3 = 0;
    let m1 = 0, m2 = 0, m3 = 0, m4 = 0;

    for (let i = 0; i < len; i++) {
      const c = cards[i];
      const b = 1 << (c >> 2);
      const suit = c & 3;
      if (suit === 0) s0 |= b;
      else if (suit === 1) s1 |= b;
      else if (suit === 2) s2 |= b;
      else s3 |= b;

      m4 |= m3 & b;
      m3 |= m2 & b;
      m2 |= m1 & b;
      m1 |= b;
    }

    // Flush / Straight Flush check (impossible to co-occur with Quads or Full House in <= 7 cards)
    let flushMask = 0;
    if (POPCOUNT[s0] >= 5) flushMask = s0;
    else if (POPCOUNT[s1] >= 5) flushMask = s1;
    else if (POPCOUNT[s2] >= 5) flushMask = s2;
    else if (POPCOUNT[s3] >= 5) flushMask = s3;

    if (flushMask !== 0) {
      const sf = STRAIGHT_HIGH[flushMask];
      if (sf !== 0) return (8 << 20) | sf;
      return (5 << 20) | TOP5_SCORE[flushMask];
    }

    if (m4 !== 0) {
      const qr = TOP1_RANK[m4];
      const kicker = TOP1_RANK[m1 ^ m4];
      return (7 << 20) | (qr << 4) | kicker;
    }

    if (m3 !== 0) {
      const tr = TOP1_RANK[m3];
      const remPairs = m2 ^ (1 << tr);
      if (remPairs !== 0) {
        const pr = TOP1_RANK[remPairs];
        return (6 << 20) | (tr << 4) | pr;
      }
    }

    const st = STRAIGHT_HIGH[m1];
    if (st !== 0) return (4 << 20) | st;

    if (m3 !== 0) {
      const tr = TOP1_RANK[m3];
      return (3 << 20) | (tr << 8) | TOP2_SCORE[m1 ^ (1 << tr)];
    }

    if (m2 !== 0) {
      const hiP = TOP1_RANK[m2];
      const remP = m2 ^ (1 << hiP);
      if (remP !== 0) {
        const loP = TOP1_RANK[remP];
        const kicker = TOP1_RANK[m1 ^ (1 << hiP) ^ (1 << loP)];
        return (2 << 20) | (hiP << 8) | (loP << 4) | kicker;
      }
      return (1 << 20) | (hiP << 12) | TOP3_SCORE[m1 ^ (1 << hiP)];
    }

    return TOP5_SCORE[m1];
  }

  // Fast specialized 7-card evaluator with direct scalar args for zero-overhead Monte Carlo loop
  function evaluate7(c0, c1, c2, c3, c4, c5, c6) {
    let s0 = 0, s1 = 0, s2 = 0, s3 = 0;
    let m1 = 0, m2 = 0, m3 = 0, m4 = 0;

    let b, suit;
    // Unrolled 7 cards
    b = 1 << (c0 >> 2); suit = c0 & 3;
    if (suit === 0) s0 |= b; else if (suit === 1) s1 |= b; else if (suit === 2) s2 |= b; else s3 |= b;
    m1 = b;

    b = 1 << (c1 >> 2); suit = c1 & 3;
    if (suit === 0) s0 |= b; else if (suit === 1) s1 |= b; else if (suit === 2) s2 |= b; else s3 |= b;
    m2 = m1 & b; m1 |= b;

    b = 1 << (c2 >> 2); suit = c2 & 3;
    if (suit === 0) s0 |= b; else if (suit === 1) s1 |= b; else if (suit === 2) s2 |= b; else s3 |= b;
    m3 = m2 & b; m2 |= m1 & b; m1 |= b;

    b = 1 << (c3 >> 2); suit = c3 & 3;
    if (suit === 0) s0 |= b; else if (suit === 1) s1 |= b; else if (suit === 2) s2 |= b; else s3 |= b;
    m4 = m3 & b; m3 |= m2 & b; m2 |= m1 & b; m1 |= b;

    b = 1 << (c4 >> 2); suit = c4 & 3;
    if (suit === 0) s0 |= b; else if (suit === 1) s1 |= b; else if (suit === 2) s2 |= b; else s3 |= b;
    m4 |= m3 & b; m3 |= m2 & b; m2 |= m1 & b; m1 |= b;

    b = 1 << (c5 >> 2); suit = c5 & 3;
    if (suit === 0) s0 |= b; else if (suit === 1) s1 |= b; else if (suit === 2) s2 |= b; else s3 |= b;
    m4 |= m3 & b; m3 |= m2 & b; m2 |= m1 & b; m1 |= b;

    b = 1 << (c6 >> 2); suit = c6 & 3;
    if (suit === 0) s0 |= b; else if (suit === 1) s1 |= b; else if (suit === 2) s2 |= b; else s3 |= b;
    m4 |= m3 & b; m3 |= m2 & b; m2 |= m1 & b; m1 |= b;

    let flushMask = 0;
    if (POPCOUNT[s0] >= 5) flushMask = s0;
    else if (POPCOUNT[s1] >= 5) flushMask = s1;
    else if (POPCOUNT[s2] >= 5) flushMask = s2;
    else if (POPCOUNT[s3] >= 5) flushMask = s3;

    if (flushMask !== 0) {
      const sf = STRAIGHT_HIGH[flushMask];
      if (sf !== 0) return (8 << 20) | sf;
      return (5 << 20) | TOP5_SCORE[flushMask];
    }
    if (m4 !== 0) {
      const qr = TOP1_RANK[m4];
      return (7 << 20) | (qr << 4) | TOP1_RANK[m1 ^ m4];
    }
    if (m3 !== 0) {
      const tr = TOP1_RANK[m3];
      const remPairs = m2 ^ (1 << tr);
      if (remPairs !== 0) return (6 << 20) | (tr << 4) | TOP1_RANK[remPairs];
    }
    const st = STRAIGHT_HIGH[m1];
    if (st !== 0) return (4 << 20) | st;
    if (m3 !== 0) {
      const tr = TOP1_RANK[m3];
      return (3 << 20) | (tr << 8) | TOP2_SCORE[m1 ^ (1 << tr)];
    }
    if (m2 !== 0) {
      const hiP = TOP1_RANK[m2];
      const remP = m2 ^ (1 << hiP);
      if (remP !== 0) {
        const loP = TOP1_RANK[remP];
        return (2 << 20) | (hiP << 8) | (loP << 4) | TOP1_RANK[m1 ^ (1 << hiP) ^ (1 << loP)];
      }
      return (1 << 20) | (hiP << 12) | TOP3_SCORE[m1 ^ (1 << hiP)];
    }
    return TOP5_SCORE[m1];
  }

  function normalizeCard(card) {
    let raw = String(card).trim();
    if (raw.startsWith("10") && raw.length === 3) raw = "T" + raw[2];
    if (raw.length !== 2) throw new Error("Carta inválida: " + card);
    const r = raw[0].toUpperCase();
    const s = raw[1].toLowerCase();
    if (!(r in RANK_TO_IDX) || !(s in SUIT_TO_IDX)) throw new Error("Carta inválida: " + card);
    return r + s;
  }

  function cardToInt(card) {
    const norm = normalizeCard(card);
    return (RANK_TO_IDX[norm[0]] << 2) | SUIT_TO_IDX[norm[1]];
  }

  function canonicalizeStartingHand(heroCards) {
    const c1 = normalizeCard(heroCards[0]);
    const c2 = normalizeCard(heroCards[1]);
    if (c1 === c2) throw new Error("Carta duplicada en la mano.");
    const i1 = RANK_TO_IDX[c1[0]], i2 = RANK_TO_IDX[c2[0]];
    if (i1 === i2) return c1[0] + c2[0];
    const hi = i1 > i2 ? c1[0] : c2[0];
    const lo = i1 > i2 ? c2[0] : c1[0];
    return hi + lo + (c1[1] === c2[1] ? "s" : "o");
  }

  function describeCanonicalHand(canonical) {
    if (canonical.length === 2 && canonical[0] === canonical[1]) {
      return "Pareja de " + RANK_PLURAL_ES[canonical[0]];
    }
    const r1 = RANK_NAMES_ES[canonical[0]];
    const r2 = RANK_NAMES_ES[canonical[1]];
    return canonical.endsWith("s")
      ? r1 + " y " + r2 + " del mismo palo"
      : r1 + " y " + r2 + " de distinto palo";
  }

  function expandToken(token) {
    const tok = token.trim();
    const low = tok.toLowerCase();
    if (!tok || low === "random" || low === "aleatorio" || low === "any" || low === "100%" || low === "*") {
      const all = [];
      for (const k in CANONICAL_COMBOS) all.push(...CANONICAL_COMBOS[k]);
      return all;
    }

    const pctMatch = tok.match(/^(?:top\s*)?(\d+(?:\.\d+)?)\s*%$/i);
    if (pctMatch) {
      const pct = Math.max(0.5, Math.min(100, parseFloat(pctMatch[1])));
      const target = Math.max(1, Math.round(1326 * (pct / 100)));
      const acc = [];
      for (let i = 0; i < HAND_ORDER_169.length; i++) {
        acc.push(...CANONICAL_COMBOS[HAND_ORDER_169[i]]);
        if (acc.length >= target) break;
      }
      return acc;
    }

    const compact = tok.replace(/\s+/g, "");
    if (
      compact.length === 4 &&
      compact[0].toUpperCase() in RANK_TO_IDX &&
      compact[1].toLowerCase() in SUIT_TO_IDX &&
      compact[2].toUpperCase() in RANK_TO_IDX &&
      compact[3].toLowerCase() in SUIT_TO_IDX
    ) {
      const c1 = cardToInt(compact.slice(0, 2));
      const c2 = cardToInt(compact.slice(2, 4));
      if (c1 === c2) throw new Error("Combo rival duplicado: " + token);
      return [c1 < c2 ? [c1, c2] : [c2, c1]];
    }

    if (compact.includes("-")) {
      const [left, right] = compact.split("-");
      if (left.length === 2 && right.length === 2 && left[0].toUpperCase() === left[1].toUpperCase() && right[0].toUpperCase() === right[1].toUpperCase()) {
        const i1 = RANK_TO_IDX[left[0].toUpperCase()], i2 = RANK_TO_IDX[right[0].toUpperCase()];
        const out = [];
        for (let idx = Math.min(i1, i2); idx <= Math.max(i1, i2); idx++) {
          out.push(...CANONICAL_COMBOS[RANKS[idx] + RANKS[idx]]);
        }
        return out;
      }
      if ((left.length === 2 || left.length === 3) && right.length === left.length && left[0].toUpperCase() === right[0].toUpperCase()) {
        const hiR = left[0].toUpperCase();
        const hiIdx = RANK_TO_IDX[hiR];
        const i1 = RANK_TO_IDX[left[1].toUpperCase()], i2 = RANK_TO_IDX[right[1].toUpperCase()];
        const suf = left.length === 3 ? left[2].toLowerCase() : "";
        const out = [];
        for (let idx = Math.min(i1, i2); idx <= Math.min(hiIdx - 1, Math.max(i1, i2)); idx++) {
          const r2 = RANKS[idx];
          if (suf === "s" || suf === "o") out.push(...CANONICAL_COMBOS[hiR + r2 + suf]);
          else {
            out.push(...CANONICAL_COMBOS[hiR + r2 + "s"]);
            out.push(...CANONICAL_COMBOS[hiR + r2 + "o"]);
          }
        }
        return out;
      }
    }

    if (compact.endsWith("+")) {
      const base = compact.slice(0, -1);
      if (base.length === 2 && base[0].toUpperCase() === base[1].toUpperCase()) {
        const out = [];
        for (let idx = RANK_TO_IDX[base[0].toUpperCase()]; idx < 13; idx++) {
          out.push(...CANONICAL_COMBOS[RANKS[idx] + RANKS[idx]]);
        }
        return out;
      }
      if (base.length === 2 || base.length === 3) {
        const r1 = base[0].toUpperCase(), r2 = base[1].toUpperCase();
        const i1 = RANK_TO_IDX[r1], i2 = RANK_TO_IDX[r2];
        const hiR = i1 > i2 ? r1 : r2;
        const loI = Math.min(i1, i2), hiI = Math.max(i1, i2);
        const suf = base.length === 3 ? base[2].toLowerCase() : "";
        const out = [];
        for (let idx = loI; idx < hiI; idx++) {
          const k = RANKS[idx];
          if (suf === "s" || suf === "o") out.push(...CANONICAL_COMBOS[hiR + k + suf]);
          else {
            out.push(...CANONICAL_COMBOS[hiR + k + "s"]);
            out.push(...CANONICAL_COMBOS[hiR + k + "o"]);
          }
        }
        return out;
      }
    }

    if (compact.length === 2) {
      const r1 = compact[0].toUpperCase(), r2 = compact[1].toUpperCase();
      if (r1 === r2) return [...CANONICAL_COMBOS[r1 + r2]];
      const hi = RANK_TO_IDX[r1] > RANK_TO_IDX[r2] ? r1 : r2;
      const lo = RANK_TO_IDX[r1] > RANK_TO_IDX[r2] ? r2 : r1;
      return [...CANONICAL_COMBOS[hi + lo + "s"], ...CANONICAL_COMBOS[hi + lo + "o"]];
    }

    if (compact.length === 3) {
      const r1 = compact[0].toUpperCase(), r2 = compact[1].toUpperCase(), suf = compact[2].toLowerCase();
      const hi = RANK_TO_IDX[r1] > RANK_TO_IDX[r2] ? r1 : r2;
      const lo = RANK_TO_IDX[r1] > RANK_TO_IDX[r2] ? r2 : r1;
      return [...CANONICAL_COMBOS[hi + lo + suf]];
    }

    throw new Error("Rango rival inválido: " + token);
  }

  function expandVillainRange(villainRange, deadSet) {
    if (!villainRange) return null;
    const str = String(villainRange).trim();
    const low = str.toLowerCase();
    if (!str || low === "random" || low === "aleatorio" || low === "any" || low === "100%" || low === "*") {
      return null;
    }
    const tokens = str.split(",").map((s) => s.trim()).filter(Boolean);
    const seen = new Set();
    const out = [];
    for (let i = 0; i < tokens.length; i++) {
      const pairs = expandToken(tokens[i]);
      for (let j = 0; j < pairs.length; j++) {
        const c1 = pairs[j][0], c2 = pairs[j][1];
        if (!deadSet.has(c1) && !deadSet.has(c2)) {
          const key = (c1 << 6) | c2;
          if (!seen.has(key)) {
            seen.add(key);
            out.push([c1, c2]);
          }
        }
      }
    }
    if (out.length === 0) throw new Error("El rango rival no tiene manos posibles con estas cartas.");
    return out;
  }

  // Fast Mulberry32 PRNG for optional deterministic seeding; Math.random otherwise
  function makeRng(seed) {
    if (seed == null) return Math.random;
    let a = seed >>> 0;
    return function () {
      a |= 0;
      a = (a + 0x6d2b79f5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  const STRAIGHT_MASKS_13 = [0b1000000001111];
  for (let sh = 0; sh < 9; sh++) STRAIGHT_MASKS_13.push(0b11111 << sh);

  function popcount13(x) {
    let n = 0;
    while (x) {
      x &= x - 1;
      n++;
    }
    return n;
  }

  function weightCombosForBoard(combos, bInts, boardFilter) {
    if (!combos || combos.length === 0 || bInts.length < 3 || !boardFilter) return combos;
    const airW = boardFilter.air_weight ?? 0.25;
    const drawW = boardFilter.draw_weight ?? 0.85;
    const underpairW = boardFilter.underpair_weight ?? 0.35;
    const isRiver = bInts.length === 5;

    const bRankSet = new Set();
    let bRankMask = 0;
    const bSuitCounts = [0, 0, 0, 0];
    for (let i = 0; i < bInts.length; i++) {
      const r = bInts[i] >> 2;
      const s = bInts[i] & 3;
      bRankSet.add(r);
      bRankMask |= 1 << r;
      bSuitCounts[s]++;
    }
    const sortedUniq = Array.from(bRankSet).sort((a, b) => b - a);
    const bSecond = sortedUniq.length > 1 ? sortedUniq[1] : sortedUniq[0];

    const weighted = [];
    for (let i = 0; i < combos.length; i++) {
      const pair = combos[i];
      const c1 = pair[0], c2 = pair[1];
      const r1 = c1 >> 2, s1 = c1 & 3;
      const r2 = c2 >> 2, s2 = c2 & 3;
      const fullMask = bRankMask | (1 << r1) | (1 << r2);

      const hitsBoard = bRankSet.has(r1) || bRankSet.has(r2);
      const strongPp = r1 === r2 && r1 >= bSecond;
      const madeFlush = (s1 === s2 && bSuitCounts[s1] >= 3) || bSuitCounts[s1] >= 4 || bSuitCounts[s2] >= 4;
      let madeStraight = false;
      for (let m = 0; m < STRAIGHT_MASKS_13.length; m++) {
        const sm = STRAIGHT_MASKS_13[m];
        if ((fullMask & sm) === sm && (bRankMask & sm) !== sm) {
          madeStraight = true;
          break;
        }
      }

      let w;
      if (hitsBoard || strongPp || madeFlush || madeStraight) {
        w = 1.0;
      } else if (r1 === r2) {
        w = underpairW;
      } else if (!isRiver) {
        const flushDraw =
          (s1 === s2 && bSuitCounts[s1] === 2) ||
          (bSuitCounts[s1] === 3 && r1 >= 8) ||
          (bSuitCounts[s2] === 3 && r2 >= 8);
        if (flushDraw) {
          w = drawW;
        } else {
          let completers = 0;
          for (let m = 0; m < STRAIGHT_MASKS_13.length; m++) {
            const sm = STRAIGHT_MASKS_13[m];
            const missing = sm & ~fullMask;
            if (missing && (missing & (missing - 1)) === 0) {
              if ((bRankMask & sm) !== (sm & ~missing)) completers |= missing;
            }
          }
          const compCnt = popcount13(completers);
          if (compCnt >= 2) w = drawW * 0.9;
          else if (compCnt === 1) w = Math.max(airW * 1.5, 0.32);
          else if (r1 === 12 || r2 === 12) w = Math.min(0.5, airW * 1.35);
          else w = airW;
        }
      } else {
        w = airW;
      }

      const copies = Math.max(1, Math.round(w * 10));
      for (let k = 0; k < copies; k++) weighted.push(pair);
    }
    return weighted.length ? weighted : combos;
  }

  function calculateEquityDetailed(heroCards, boardCards = [], numOpponents = 1, villainRange = null, iterations = 2000, seed = null, boardFilter = null) {
    const t0 = performance.now();
    if (heroCards.length !== 2) throw new Error("Se requieren 2 cartas de mano.");
    if (![0, 3, 4, 5].includes(boardCards.length)) throw new Error("Las cartas de mesa deben ser 0, 3, 4 o 5.");

    const h0 = cardToInt(heroCards[0]);
    const h1 = cardToInt(heroCards[1]);
    const bInts = boardCards.map(cardToInt);
    const dead = new Set([h0, h1, ...bInts]);
    if (dead.size !== 2 + bInts.length) throw new Error("Cartas duplicadas detectadas.");

    const rem = new Int32Array(52 - dead.size);
    let remLen = 0;
    for (let c = 0; c < 52; c++) {
      if (!dead.has(c)) rem[remLen++] = c;
    }

    const boardLen = bInts.length;
    const boardNeeded = 5 - boardLen;
    let validCombos = expandVillainRange(villainRange, dead);
    if (validCombos !== null && boardFilter !== null && boardLen >= 3) {
      validCombos = weightCombosForBoard(validCombos, bInts, boardFilter);
    }
    const rand = makeRng(seed);

    const fixedHeroScore = boardNeeded === 0 ? evaluate7(bInts[0], bInts[1], bInts[2], bInts[3], bInts[4], h0, h1) : -1;

    let wins = 0;
    let ties = 0;
    let totalShare = 0;

    if (validCombos === null) {
      const drawCount = boardNeeded + 2 * numOpponents;
      const deck = new Int32Array(rem);

      for (let iter = 0; iter < iterations; iter++) {
        // Partial Fisher-Yates shuffle of first drawCount slots (O(drawCount), zero allocations!)
        for (let k = 0; k < drawCount; k++) {
          const j = k + ((rand() * (remLen - k)) | 0);
          const tmp = deck[k];
          deck[k] = deck[j];
          deck[j] = tmp;
        }

        const b0 = boardLen > 0 ? bInts[0] : deck[0];
        const b1 = boardLen > 1 ? bInts[1] : deck[1 - boardLen];
        const b2 = boardLen > 2 ? bInts[2] : deck[2 - boardLen];
        const b3 = boardLen > 3 ? bInts[3] : deck[3 - boardLen];
        const b4 = boardLen > 4 ? bInts[4] : deck[4 - boardLen];

        const heroScore = fixedHeroScore !== -1 ? fixedHeroScore : evaluate7(b0, b1, b2, b3, b4, h0, h1);

        let lost = false;
        let tieVillains = 0;
        let off = boardNeeded;
        for (let opp = 0; opp < numOpponents; opp++) {
          const vScore = evaluate7(b0, b1, b2, b3, b4, deck[off], deck[off + 1]);
          off += 2;
          if (vScore > heroScore) {
            lost = true;
            break;
          }
          if (vScore === heroScore) tieVillains++;
        }

        if (!lost) {
          if (tieVillains === 0) {
            wins++;
            totalShare += 1.0;
          } else {
            ties++;
            totalShare += 1.0 / (tieVillains + 1);
          }
        }
      }
    } else {
      const extraOpps = numOpponents - 1;
      const extraDraw = boardNeeded + 2 * extraOpps;
      const comboLen = validCombos.length;
      const deck = new Int32Array(rem);

      for (let iter = 0; iter < iterations; iter++) {
        const pair = validCombos[(rand() * comboLen) | 0];
        const v1c0 = pair[0], v1c1 = pair[1];

        if (extraDraw === 0) {
          const v1Score = evaluate7(bInts[0], bInts[1], bInts[2], bInts[3], bInts[4], v1c0, v1c1);
          if (fixedHeroScore > v1Score) {
            wins++;
            totalShare += 1.0;
          } else if (fixedHeroScore === v1Score) {
            ties++;
            totalShare += 0.5;
          }
          continue;
        }

        // Sample extraDraw cards avoiding v1c0 and v1c1
        let picked = 0;
        let availEnd = remLen;
        while (picked < extraDraw) {
          const j = picked + ((rand() * (availEnd - picked)) | 0);
          const card = deck[j];
          if (card === v1c0 || card === v1c1) {
            availEnd--;
            deck[j] = deck[availEnd];
            deck[availEnd] = card;
          } else {
            deck[j] = deck[picked];
            deck[picked] = card;
            picked++;
          }
        }

        const b0 = boardLen > 0 ? bInts[0] : deck[0];
        const b1 = boardLen > 1 ? bInts[1] : deck[1 - boardLen];
        const b2 = boardLen > 2 ? bInts[2] : deck[2 - boardLen];
        const b3 = boardLen > 3 ? bInts[3] : deck[3 - boardLen];
        const b4 = boardLen > 4 ? bInts[4] : deck[4 - boardLen];

        const heroScore = fixedHeroScore !== -1 ? fixedHeroScore : evaluate7(b0, b1, b2, b3, b4, h0, h1);
        const v1Score = evaluate7(b0, b1, b2, b3, b4, v1c0, v1c1);
        if (v1Score > heroScore) continue;

        let lost = false;
        let tieVillains = v1Score === heroScore ? 1 : 0;
        let off = boardNeeded;
        for (let opp = 0; opp < extraOpps; opp++) {
          const vScore = evaluate7(b0, b1, b2, b3, b4, deck[off], deck[off + 1]);
          off += 2;
          if (vScore > heroScore) {
            lost = true;
            break;
          }
          if (vScore === heroScore) tieVillains++;
        }

        if (!lost) {
          if (tieVillains === 0) {
            wins++;
            totalShare += 1.0;
          } else {
            ties++;
            totalShare += 1.0 / (tieVillains + 1);
          }
        }
      }
    }

    const elapsedMs = performance.now() - t0;
    return {
      equity: totalShare / iterations,
      win_rate: wins / iterations,
      tie_rate: ties / iterations,
      iterations,
      elapsed_ms: elapsedMs,
    };
  }

  function calculatePotOdds(pot, betToCall) {
    if (betToCall <= 0) return 0.0;
    const total = pot + betToCall;
    return total > 0 ? betToCall / total : 0.0;
  }

  function countStraightOuts(heroNorm, boardNorm) {
    if (boardNorm.length !== 3 && boardNorm.length !== 4) return 0;
    let boardMask = 0;
    for (const c of boardNorm) boardMask |= 1 << RANK_TO_IDX[c[0]];
    let fullMask = boardMask;
    for (const c of heroNorm) fullMask |= 1 << RANK_TO_IDX[c[0]];

    if (STRAIGHT_HIGH[fullMask] !== 0) return 0;

    const visible = new Set([...heroNorm, ...boardNorm]);
    let outs = 0;
    for (let rIdx = 0; rIdx < 13; rIdx++) {
      const bit = 1 << rIdx;
      if (STRAIGHT_HIGH[fullMask | bit] !== 0 && STRAIGHT_HIGH[boardMask | bit] === 0) {
        for (let s = 0; s < 4; s++) {
          if (!visible.has(RANKS[rIdx] + SUITS[s])) outs++;
        }
      }
    }
    return outs;
  }

  function analyzePostflopHand(heroCards, boardCards) {
    const heroNorm = heroCards.map(normalizeCard);
    const boardNorm = boardCards.map(normalizeCard);
    const allInts = [...heroNorm, ...boardNorm].map(cardToInt);
    const score = evaluateCards(allInts, allInts.length);
    const cat = score >> 20; // 0=High Card .. 8=Straight Flush
    // Map to treys-equivalent rank_class (9=High Card .. 1=Straight Flush)
    const rankClass = 9 - cat;
    const handStrength = Math.min(1, Math.max(0.05, (cat + 0.5) / 9.0));

    let flushDraw = false;
    if ((boardNorm.length === 3 || boardNorm.length === 4) && rankClass > 4) {
      for (let s = 0; s < 4; s++) {
        const suitChar = SUITS[s];
        const heroS = heroNorm.filter((c) => c[1] === suitChar).length;
        const boardS = boardNorm.filter((c) => c[1] === suitChar).length;
        if (heroS >= 1 && heroS + boardS === 4) {
          flushDraw = true;
          break;
        }
      }
    }

    const straightOuts = rankClass > 5 ? countStraightOuts(heroNorm, boardNorm) : 0;
    let drawOuts = straightOuts;
    if (flushDraw && straightOuts > 0) drawOuts = 9 + Math.max(1, Math.round(straightOuts * 0.75));
    else if (flushDraw) drawOuts = 9;

    const hasStrongDraw = (boardNorm.length === 3 || boardNorm.length === 4) && drawOuts >= 8;

    const heroR = heroNorm.map((c) => RANK_TO_IDX[c[0]]);
    const boardR = boardNorm.map((c) => RANK_TO_IDX[c[0]]).sort((a, b) => b - a);

    let baseCat;
    let isTopOrOverpair = false;
    if (rankClass <= 7) isTopOrOverpair = true;
    if (rankClass === 1) baseCat = "Escalera de color";
    else if (rankClass === 2) baseCat = "Póker (4 cartas iguales)";
    else if (rankClass === 3) baseCat = "Full House (trío + pareja)";
    else if (rankClass === 4) baseCat = "Color completo (5 del mismo palo)";
    else if (rankClass === 5) baseCat = "Escalera completa";
    else if (rankClass === 6) baseCat = "Trío / Set";
    else if (rankClass === 7) baseCat = "Doble pareja";
    else if (rankClass === 8) {
      if (heroR[0] === heroR[1] && heroR[0] > boardR[0]) {
        baseCat = "Pareja superior a la mesa (Overpair)";
        isTopOrOverpair = true;
      } else if (boardR[0] === heroR[0] || boardR[0] === heroR[1]) {
        baseCat = "Pareja máxima (Top Pair)";
        isTopOrOverpair = true;
      } else if (boardR.length > 1 && (boardR[1] === heroR[0] || boardR[1] === heroR[1])) baseCat = "Segunda pareja";
      else if (heroR[0] === heroR[1]) baseCat = "Pareja en mano (media/baja)";
      else if (boardR.includes(heroR[0]) || boardR.includes(heroR[1])) baseCat = "Pareja baja";
      else baseCat = "Solo pareja común en mesa";
    } else {
      baseCat = "Carta alta (sin pareja)";
    }

    let categoryEs = baseCat;
    if (rankClass === 9) {
      if (flushDraw && straightOuts >= 4) categoryEs = `Proyecto combinado color + escalera (${drawOuts} outs)`;
      else if (flushDraw) categoryEs = "Proyecto de color (9 outs / cartas útiles)";
      else if (straightOuts >= 6) categoryEs = `Proyecto de escalera abierta (${straightOuts} outs)`;
      else if (straightOuts >= 3) categoryEs = `Proyecto de escalera interna (${straightOuts} outs)`;
    } else if (hasStrongDraw && rankClass >= 8) {
      categoryEs = `${baseCat} + proyecto (${drawOuts} outs)`;
    }

    return {
      score,
      rank_class: rankClass,
      hand_strength: handStrength,
      category_es: categoryEs,
      flush_draw: flushDraw,
      straight_outs: straightOuts,
      draw_outs: drawOuts,
      has_strong_draw: hasStrongDraw,
      is_top_or_overpair: isTopOrOverpair,
    };
  }

  function fmtNum(val) {
    return Math.abs(val - Math.round(val)) >= 0.05 ? val.toFixed(1) : String(Math.round(val));
  }

  function rangePct(handList) {
    let combos = 0;
    for (const h of handList) {
      combos += h.length === 2 ? 6 : h.endsWith("s") ? 4 : 12;
    }
    return (combos / 1326) * 100;
  }

  // --- 3-Layer GTO + Bayesian Opponent Modeling + Calibrated Exploit (TAG v14) ---
  const SUIT_SYM = { s: "♠", h: "♥", d: "♦", c: "♣" };
  const BAYES_SPECS = {
    vpip: { key: "vpip", short_es: "VPIP", b: 0.26, pStar: 0.25, m: 25, kappa: 0.55, cap: 0.10, minN: 20, zThr: 1.35 },
    pfr: { key: "pfr", short_es: "PFR", b: 0.18, pStar: 0.19, m: 25, kappa: 0.50, cap: 0.08, minN: 20, zThr: 1.35 },
    fold_to_3bet: { key: "fold_to_3bet", short_es: "Fold 3-Bet", b: 0.54, pStar: 0.55, m: 18, kappa: 0.60, cap: 0.12, minN: 6, zThr: 1.25 },
    fold_to_flop_cbet: { key: "fold_to_flop_cbet", short_es: "Fold Flop", b: 0.45, pStar: 0.40, m: 18, kappa: 0.70, cap: 0.14, minN: 8, zThr: 1.25 },
    fold_to_turn_bet: { key: "fold_to_turn_bet", short_es: "Fold Turn", b: 0.44, pStar: 0.40, m: 16, kappa: 0.70, cap: 0.14, minN: 6, zThr: 1.25 },
    fold_to_river_bet: { key: "fold_to_river_bet", short_es: "Fold River", b: 0.45, pStar: 0.42, m: 16, kappa: 0.75, cap: 0.15, minN: 6, zThr: 1.25 },
    postflop_agg: { key: "postflop_agg", short_es: "Agr. T/R", b: 0.33, pStar: 0.34, m: 20, kappa: 0.65, cap: 0.12, minN: 10, zThr: 1.25 },
    wtsd: { key: "wtsd", short_es: "WTSD", b: 0.29, pStar: 0.28, m: 20, kappa: 0.65, cap: 0.12, minN: 12, zThr: 1.25 },
  };

  function computeBayesianEstimate(spec, k, n, pStarOverride = null) {
    const kc = Math.max(0, Math.round(Number(k) || 0));
    const nc = Math.max(kc, Math.round(Number(n) || 0));
    const pStar = pStarOverride == null ? spec.pStar : Number(pStarOverride);
    const denom = nc + spec.m;
    const pHat = (kc + spec.m * spec.b) / denom;
    const std = Math.sqrt(Math.max(1e-9, (pHat * (1 - pHat)) / (denom + 1)));
    const zScore = (pHat - pStar) / std;
    const rawShift = spec.kappa * (pHat - pStar);
    const capped = Math.max(-spec.cap, Math.min(spec.cap, rawShift));
    const damp = nc > 0 ? nc / (nc + 15) : 0;
    const delta = capped * damp;
    const armed = nc >= spec.minN && Math.abs(zScore) >= spec.zThr;
    const direction = !armed ? "neutral" : pHat > pStar ? "over" : "under";
    return {
      key: spec.key,
      short_es: spec.short_es,
      k: kc,
      n: nc,
      p_star: Math.round(pStar * 10000) / 10000,
      p_hat: Math.round(pHat * 10000) / 10000,
      std: Math.round(std * 10000) / 10000,
      z_score: Math.round(zScore * 100) / 100,
      delta: Math.round(delta * 10000) / 10000,
      armed,
      direction,
    };
  }

  function buildBayesianPoolProfile(rawCounts) {
    const counts = rawCounts || {};
    const metrics = {};
    let armedCount = 0;
    let totalObs = 0;
    for (const key of Object.keys(BAYES_SPECS)) {
      const pair = counts[key] || {};
      const est = computeBayesianEstimate(BAYES_SPECS[key], pair.k || 0, pair.n || 0);
      metrics[key] = est;
      totalObs += est.n;
      if (est.armed) armedCount++;
    }
    return { metrics, armed_count: armedCount, total_observations: totalObs };
  }

  function classifyIndividualPlayer(stats) {
    const n = Math.max(0, Math.round(Number(stats.hands) || 0));
    const vpipK = Math.max(0, Math.round(Number(stats.vpip_k) || 0));
    const pfrK = Math.max(0, Math.round(Number(stats.pfr_k) || 0));
    const limpK = Math.max(0, Math.round(Number(stats.limp_k) || 0));
    const ffK = Math.max(0, Math.round(Number(stats.fold_flop_k) || 0));
    const ffN = Math.max(0, Math.round(Number(stats.fold_flop_n) || 0));
    const paK = Math.max(0, Math.round(Number(stats.post_agg_k) || 0));
    const paN = Math.max(0, Math.round(Number(stats.post_agg_n) || 0));
    if (n < 8) {
      return {
        profile: "standard",
        label_es: "Sin datos suficientes",
        postflop_tag: null,
        confidence: 0.5,
        vpip_pct: n ? Math.round((vpipK / n) * 1000) / 10 : 0,
        pfr_pct: n ? Math.round((pfrK / n) * 1000) / 10 : 0,
        limp_pct: n ? Math.round((limpK / n) * 1000) / 10 : 0,
        cue_es: "Muestra menor a 8 manos: trátalo como Normal hasta verlo jugar.",
      };
    }
    const m = 8;
    const vpipHat = (vpipK + m * 0.25) / (n + m);
    const pfrHat = (pfrK + m * 0.17) / (n + m);
    const limpRate = limpK / n;
    const rawVpip = vpipK / n;
    const rawPfr = pfrK / n;
    const aggRatio = pfrHat / Math.max(vpipHat, 0.01);
    const postAggHat = paN > 0 ? (paK + 4 * 0.33) / (paN + 4) : 0.33;
    let postflopTag = null;
    if (ffN >= 4) {
      const ffr = ffK / ffN;
      if (ffr < 0.45) postflopTag = "No se tira en Flop";
      else if (ffr > 0.65) postflopTag = "Se tira fácil en Flop";
    }
    const confidence = n >= 25 ? 1.0 : n >= 15 ? 0.75 : 0.5;
    let profile = "standard", labelEs = "Normal (Regular)", cueEs = `Juego equilibrado (${Math.round(rawVpip * 100)}/${Math.round(rawPfr * 100)}): estrategia estándar.`;
    if ((rawVpip <= 0.15 && n >= 10) || vpipHat <= 0.165) {
      profile = "nit";
      labelEs = "Cerrado (Nit)";
      cueEs = `Entra solo en ${Math.round(rawVpip * 100)}% de manos: róbale ciegas y respeta sus subidas.`;
    } else if ((rawVpip >= 0.36 && rawPfr >= 0.24) || (vpipHat >= 0.34 && aggRatio >= 0.58) || (rawVpip >= 0.34 && paN >= 4 && postAggHat >= 0.48)) {
      profile = "maniac";
      labelEs = "Maníaco (Hiper-Agresivo)";
      cueEs = `Entra en ${Math.round(rawVpip * 100)}% y sube ${Math.round(rawPfr * 100)}%: págale más ligero y deja que se ahorque.`;
    } else if ((rawVpip >= 0.32 && (rawVpip - rawPfr) >= 0.12) || limpRate >= 0.16 || (vpipHat >= 0.30 && aggRatio < 0.48)) {
      profile = "recreational";
      labelEs = "Pagador (Calling Station)";
      cueEs = `Entra en ${Math.round(rawVpip * 100)}% pero solo sube ${Math.round(rawPfr * 100)}% (limp ${Math.round(limpRate * 100)}%): cero faroles, cobra más grande.`;
    }
    return {
      profile,
      label_es: labelEs,
      postflop_tag: postflopTag,
      confidence,
      vpip_pct: Math.round(rawVpip * 1000) / 10,
      pfr_pct: Math.round(rawPfr * 1000) / 10,
      limp_pct: Math.round(limpRate * 1000) / 10,
      cue_es: cueEs,
    };
  }

  function buildRivalRadar(rivalEvents) {
    const agg = new Map();
    for (const ev of (rivalEvents || [])) {
      const rid = String(ev.rival_id || "").trim();
      if (!rid || rid === "Hero") continue;
      let row = agg.get(rid);
      if (!row) {
        row = { rival_id: rid, hands: 0, vpip_k: 0, pfr_k: 0, limp_k: 0, fold_flop_k: 0, fold_flop_n: 0, post_agg_k: 0, post_agg_n: 0, contested_net_usd: 0 };
        agg.set(rid, row);
      }
      row.hands += Number(ev.hands || 1);
      row.vpip_k += Number(ev.vpip || 0);
      row.pfr_k += Number(ev.pfr || 0);
      row.limp_k += Number(ev.limp || 0);
      row.fold_flop_k += Number(ev.fold_flop_k || 0);
      row.fold_flop_n += Number(ev.fold_flop_n || 0);
      row.post_agg_k += Number(ev.post_agg_k || 0);
      row.post_agg_n += Number(ev.post_agg_n || 0);
      row.contested_net_usd += Number(ev.contested_net_usd || 0);
    }
    const byProfile = {
      nit: { label_es: "Cerrados (Nit)", rivals: 0, hands: 0, hero_net_usd: 0 },
      recreational: { label_es: "Pagadores", rivals: 0, hands: 0, hero_net_usd: 0 },
      maniac: { label_es: "Maníacos", rivals: 0, hands: 0, hero_net_usd: 0 },
      standard: { label_es: "Normales", rivals: 0, hands: 0, hero_net_usd: 0 },
    };
    const rivals = [];
    for (const row of agg.values()) {
      if (row.hands < 8) continue;
      const cls = classifyIndividualPlayer(row);
      const netVal = Math.round(row.contested_net_usd * 100) / 100;
      byProfile[cls.profile].rivals++;
      byProfile[cls.profile].hands += row.hands;
      byProfile[cls.profile].hero_net_usd = Math.round((byProfile[cls.profile].hero_net_usd + netVal) * 100) / 100;
      const shortId = row.rival_id.length > 4 ? row.rival_id.slice(-4) : row.rival_id;
      rivals.push({
        rival_tag: `Rival …${shortId}`,
        hands: row.hands,
        profile: cls.profile,
        label_es: cls.label_es,
        postflop_tag: cls.postflop_tag,
        confidence: cls.confidence,
        vpip_pct: cls.vpip_pct,
        pfr_pct: cls.pfr_pct,
        limp_pct: cls.limp_pct,
        cue_es: cls.cue_es,
        hero_net_vs_usd: netVal,
      });
    }
    rivals.sort((a, b) => (b.hands - a.hands) || (Math.abs(b.hero_net_vs_usd) - Math.abs(a.hero_net_vs_usd)));
    return { total_rivals_tracked: agg.size, classified_count: rivals.length, by_profile: byProfile, rivals: rivals.slice(0, 20) };
  }

  function analyzeBlockers(heroCards, boardCards, rankClass) {
    if (!boardCards || boardCards.length < 3) {
      return { nut_flush_blocker: false, straight_blocker: false, top_value_blocker: false, unblocks_missed_draws: false, bluff_bonus: 0, call_bonus: 0, tags: [], summary_es: null };
    }
    const heroNorm = heroCards.map(normalizeCard);
    const boardNorm = boardCards.map(normalizeCard);
    const heroR = heroNorm.map((c) => RANK_TO_IDX[c[0]]);
    const boardR = boardNorm.map((c) => RANK_TO_IDX[c[0]]);
    const boardRSet = new Set(boardR);
    const topBoardR = Math.max(...boardR);
    const suitCnt = { s: 0, h: 0, d: 0, c: 0 };
    const suitRanks = { s: new Set(), h: new Set(), d: new Set(), c: new Set() };
    for (const c of boardNorm) {
      suitCnt[c[1]]++;
      suitRanks[c[1]].add(RANK_TO_IDX[c[0]]);
    }
    let nutFlush = false, straightBlk = false, topValBlk = false, unblockMiss = false;
    let bluffBonus = 0, callBonus = 0;
    const tags = [];

    for (const s of ["s", "h", "d", "c"]) {
      if (suitCnt[s] >= 3 && rankClass > 4) {
        let hiAvail = 12;
        for (let r = 12; r >= 0; r--) {
          if (!suitRanks[s].has(r)) { hiAvail = r; break; }
        }
        for (const c of heroNorm) {
          if (c[1] === s && RANK_TO_IDX[c[0]] === hiAvail) {
            nutFlush = true;
            bluffBonus += boardNorm.length === 5 ? 0.055 : 0.035;
            callBonus += 0.025;
            tags.push(`Bloqueas color máximo (${c[0]}${SUIT_SYM[s]})`);
            break;
          }
        }
      }
    }
    if (boardNorm.length >= 4 && rankClass > 5) {
      const wins = [[12, 0, 1, 2, 3]];
      for (let st = 0; st < 9; st++) wins.push([st, st + 1, st + 2, st + 3, st + 4]);
      let bestHits = 0;
      const comp = new Set();
      for (const w of wins) {
        const pres = w.filter((r) => boardRSet.has(r));
        if (pres.length >= 3) {
          const miss = w.filter((r) => !boardRSet.has(r));
          if (pres.length > bestHits) {
            bestHits = pres.length;
            comp.clear();
            miss.forEach((m) => comp.add(m));
          } else if (pres.length === bestHits) {
            miss.forEach((m) => comp.add(m));
          }
        }
      }
      if (bestHits >= 3 && heroR.some((r) => comp.has(r))) {
        straightBlk = true;
        bluffBonus += bestHits >= 4 ? 0.035 : 0.02;
        callBonus += 0.015;
        const rk = RANKS[heroR.find((r) => comp.has(r))];
        tags.push(`Bloqueas escalera (${rk})`);
      }
    }
    if (heroR.includes(topBoardR) && rankClass >= 8) {
      topValBlk = true;
      callBonus += 0.015;
      tags.push(`Bloqueas trío/dobles de ${RANKS[topBoardR]}`);
    }
    if (boardNorm.length === 5 && rankClass === 8) {
      const bricked = ["s", "h", "d", "c"].filter((s) => suitCnt[s] === 2);
      if (bricked.length > 0 && !heroNorm.some((c) => bricked.includes(c[1]))) {
        unblockMiss = true;
        callBonus += 0.015;
        tags.push("No bloqueas faroles fallidos");
      }
    }
    return {
      nut_flush_blocker: nutFlush,
      straight_blocker: straightBlk,
      top_value_blocker: topValBlk,
      unblocks_missed_draws: unblockMiss,
      bluff_bonus: Math.round(bluffBonus * 10000) / 10000,
      call_bonus: Math.round(callBonus * 10000) / 10000,
      tags,
      summary_es: tags.length ? tags.join(" · ") : null,
    };
  }

  function computeThreeLayerDecision(p) {
    const basePot = Math.max(p.pot, p.bigBlind);
    const blockers = analyzeBlockers(p.heroCards, p.boardCards, p.rankClass);
    const betS = p.betToCall > 0
      ? p.betToCall / Math.max(p.pot - p.betToCall, p.bigBlind)
      : (p.baseSize && basePot > 0 ? p.baseSize / basePot : (p.street !== "PREFLOP" ? 0.66 : 2.5));
    const alpha = betS / (1 + betS);
    const mdf = 1 - alpha;

    let gtoAction = p.baseAction, gtoSize = p.baseSize, gtoLabel = p.baseSizeLabel;
    let gtoReason = `Equilibrio: α=${Math.round(alpha * 100)}%, MDF=${Math.round(mdf * 100)}%.`;
    if (p.street !== "PREFLOP") {
      if (p.betToCall === 0) {
        const gs = p.street === "FLOP" ? 0.66 : p.street === "TURN" ? 0.70 : 0.75;
        if (p.equity >= 0.66 && !p.isUnpairedAir) {
          gtoAction = "RAISE";
          gtoSize = Math.round(basePot * gs * 100) / 100;
          gtoLabel = `${gtoSize.toFixed(1)} (${Math.round(gs * 100)}% bote)`;
          gtoReason = `Valor GTO (${(p.equity * 100).toFixed(0)}% eq): apuesta ${Math.round(gs * 100)}% (MDF=${Math.round(100 / (1 + gs))}%).`;
        } else if ((p.equity >= 0.56 && p.isTopOrOverpair) || (p.hasStrongDraw && p.equity >= 0.36)) {
          gtoAction = "RAISE";
          gtoSize = Math.round(basePot * 0.50 * 100) / 100;
          gtoLabel = `${gtoSize.toFixed(1)} (50% bote)`;
          gtoReason = "Equilibrio GTO: apuesta 50% (α=33%, MDF=67%).";
        } else if (p.street === "RIVER" && p.isUnpairedAir && blockers.nut_flush_blocker) {
          gtoAction = "RAISE";
          gtoSize = Math.round(basePot * 0.75 * 100) / 100;
          gtoLabel = `${gtoSize.toFixed(1)} (75% farol GTO)`;
          gtoReason = `Farol GTO con bloqueador (${blockers.summary_es}).`;
        } else {
          gtoAction = "CHECK"; gtoSize = null; gtoLabel = null;
          gtoReason = "Control GTO (Check): preserva rango medio/débil.";
        }
      } else {
        const gtoEff = p.equity + blockers.call_bonus;
        if (p.raiseLevel >= 2 && p.rankClass >= 8 && p.potOdds >= 0.33) {
          gtoAction = "FOLD"; gtoSize = null; gtoLabel = null;
          gtoReason = `GTO ante 4-Bet: defiende solo Doble+ (MDF=${Math.round(mdf * 100)}%).`;
        } else if (p.isUnpairedAir && !p.hasStrongDraw && p.equity < p.potOdds + 0.05) {
          gtoAction = "FOLD"; gtoSize = null; gtoLabel = null;
          gtoReason = `GTO: sin pareja ni proyecto bajo MDF=${Math.round(mdf * 100)}%.`;
        } else if (gtoEff < p.potOdds) {
          gtoAction = "FOLD"; gtoSize = null; gtoLabel = null;
          gtoReason = `GTO: ${(p.equity * 100).toFixed(0)}% < ${(p.potOdds * 100).toFixed(0)}% (MDF=${Math.round(mdf * 100)}%).`;
        } else if (p.equity >= 0.72 && p.rankClass <= 7) {
          gtoAction = "RAISE";
          gtoSize = Math.round(Math.max(p.betToCall * 2.6, (p.pot + p.betToCall) * 0.65) * 100) / 100;
          gtoLabel = `${gtoSize.toFixed(1)} (valor GTO)`;
          gtoReason = `GTO: top del rango (${(p.equity * 100).toFixed(0)}% eq) sube por valor.`;
        } else {
          gtoAction = "CALL"; gtoSize = null; gtoLabel = null;
          gtoReason = `Defensa GTO hacia MDF=${Math.round(mdf * 100)}%${blockers.summary_es ? " · " + blockers.summary_es : ""}.`;
        }
      }
    }

    const poolMetrics = (p.bayesianPool && p.bayesianPool.metrics) || {};
    const relKey = p.street === "PREFLOP"
      ? (p.betToCall > 0 ? "fold_to_3bet" : "vpip")
      : (p.betToCall === 0
        ? ({ FLOP: "fold_to_flop_cbet", TURN: "fold_to_turn_bet", RIVER: "fold_to_river_bet" }[p.street] || "fold_to_flop_cbet")
        : (p.street === "TURN" || p.street === "RIVER" ? "postflop_agg" : "vpip"));
    const pStarCtx = (p.street !== "PREFLOP" && p.betToCall === 0) ? alpha : null;
    const rawM = poolMetrics[relKey] || { k: 0, n: 0 };
    const activeMetric = computeBayesianEstimate(BAYES_SPECS[relKey], rawM.k || 0, rawM.n || 0, pStarCtx);

    let expAction = p.baseAction, expSize = p.baseSize, expLabel = p.baseSizeLabel;
    const dVal = activeMetric.delta;
    const zVal = activeMetric.z_score;
    const armed = activeMetric.armed;
    let expReason = "";

    if (armed && p.street !== "PREFLOP") {
      if (p.betToCall === 0) {
        if (dVal >= 0.03 && expAction === "CHECK" && ((p.hasStrongDraw && p.equity >= 0.28) || (blockers.bluff_bonus >= 0.03 && p.equity >= 0.22) || (p.equity >= 0.44 && !p.isUnpairedAir) || (dVal >= 0.035 && (p.street === "FLOP" || p.street === "TURN") && p.equity >= 0.38))) {
          const es = (p.street === "FLOP" && p.isUnpairedAir) ? 0.45 : (p.street !== "RIVER" ? 0.55 : 0.66);
          expAction = "RAISE";
          expSize = Math.round(basePot * es * 100) / 100;
          expLabel = `${expSize.toFixed(1)} (${Math.round(es * 100)}% exploit)`;
          expReason = `Exploit Fit-or-Fold (Δ+${(dVal * 100).toFixed(1)}%, z=${zVal >= 0 ? "+" : ""}${zVal}): pool foldea ${Math.round(activeMetric.p_hat * 100)}% vs α=${Math.round(alpha * 100)}% → apuesta rentable.`;
        } else if (dVal <= -0.03) {
          if (expAction === "RAISE" && p.isUnpairedAir && p.drawOuts < 12) {
            expAction = "CHECK"; expSize = null; expLabel = null;
            expReason = `Exploit Bayes (Δ${(dVal * 100).toFixed(1)}%): pool solo foldea ${Math.round(activeMetric.p_hat * 100)}% → cancela farol.`;
          } else if (expAction === "RAISE" && !p.isUnpairedAir && p.equity >= 0.62) {
            const bs = Math.min(1.0, betS + Math.min(0.15, Math.abs(dVal)));
            expSize = Math.round(basePot * bs * 100) / 100;
            expLabel = `${expSize.toFixed(1)} (${Math.round(bs * 100)}% valor ampliado)`;
            expReason = `Exploit Bayes (Δ${(dVal * 100).toFixed(1)}%): pool pagador → cobra más grande por valor.`;
          }
        }
      } else if (relKey === "postflop_agg" && dVal <= -0.025) {
        const reqEq = p.potOdds + Math.min(0.08, Math.abs(dVal));
        if (expAction === "CALL" && p.rankClass >= 8 && !p.hasStrongDraw && p.equity < reqEq) {
          expAction = "FOLD"; expSize = null; expLabel = null;
          expReason = `Exploit Bayes (Δ${(dVal * 100).toFixed(1)}%, z=${zVal}): pool pasivo en ${p.street} (${Math.round(activeMetric.p_hat * 100)}% agr.) → foldea bluff-catcher.`;
        }
      } else if (relKey === "postflop_agg" && dVal >= 0.025) {
        const relEq = Math.max(0.18, p.potOdds - Math.min(0.06, dVal) - blockers.call_bonus);
        if (expAction === "FOLD" && p.rankClass === 8 && !p.isUnpairedAir && p.equity >= relEq && p.raiseLevel === 0) {
          expAction = "CALL"; expSize = null; expLabel = null;
          expReason = `Exploit Bayes (Δ+${(dVal * 100).toFixed(1)}%): pool sobre-farolea en ${p.street} → defiende hacia MDF.`;
        }
      }
    }
    if (!expReason) {
      expReason = armed
        ? `Bayes activo (${activeMetric.short_es} ${Math.round(activeMetric.p_hat * 100)}%, z=${zVal >= 0 ? "+" : ""}${zVal}, Δ=${dVal >= 0 ? "+" : ""}${(dVal * 100).toFixed(1)}%): refuerza ${expAction}.`
        : `Sin desvío fuerte (n=${activeMetric.n}, z=${zVal >= 0 ? "+" : ""}${zVal}): sigue línea GTO.`;
    }
    return {
      layer1_gto: { action: gtoAction, size: gtoSize, size_label: gtoLabel, bet_s: Math.round(betS * 1000) / 1000, alpha: Math.round(alpha * 10000) / 10000, mdf: Math.round(mdf * 10000) / 10000, blockers, reason_es: gtoReason },
      layer2_bayes: activeMetric,
      layer3_exploit: { action: expAction, size: expSize, size_label: expLabel, delta: Math.round(dVal * 10000) / 10000, armed, diverges_from_gto: expAction !== gtoAction, reason_es: expReason },
    };
  }

  // --- Exact Outs Explainer & Real-Time Verdict Coherence Auditor (TAG v19) ---
  const SUIT_PLURAL_ES = { s: "picas", h: "corazones", d: "diamantes", c: "tréboles" };
  const RANK_PLURAL_OUTS_ES = {
    "2": "los 2", "3": "los 3", "4": "los 4", "5": "los 5", "6": "los 6",
    "7": "los 7", "8": "los 8", "9": "los 9", T: "los 10",
    J: "las J", Q: "las Q", K: "las K", A: "los Ases",
  };
  function fmtCardPrettyEs(c) {
    const r = c[0] === "T" ? "10" : c[0];
    return `${r}${SUIT_SYM[c[1]] || c[1]}`;
  }
  function explainExactOuts(heroCards, boardCards) {
    if (!heroCards || heroCards.length !== 2 || !boardCards || (boardCards.length !== 3 && boardCards.length !== 4)) {
      return null;
    }
    const hero = heroCards.map(normalizeCard);
    const board = boardCards.map(normalizeCard);
    const visible = new Set([...hero, ...board]);
    const remCards = [];
    for (let ri = 0; ri < 13; ri++) {
      for (let si = 0; si < 4; si++) {
        const c = RANKS[ri] + SUITS[si];
        if (!visible.has(c)) remCards.push(c);
      }
    }
    const remCount = remCards.length;
    if (remCount <= 0) return null;

    const SUIT_LIST = ["s", "h", "d", "c"];
    const suitBoard = { s: 0, h: 0, d: 0, c: 0 };
    const suitHero = { s: 0, h: 0, d: 0, c: 0 };
    for (const c of board) suitBoard[c[1]]++;
    for (const c of hero) suitHero[c[1]]++;
    const alreadyFlush = SUIT_LIST.some((s) => suitBoard[s] + suitHero[s] >= 5);

    let boardMask = 0;
    for (const c of board) boardMask |= 1 << RANK_TO_IDX[c[0]];
    let fullMask = boardMask;
    for (const c of hero) fullMask |= 1 << RANK_TO_IDX[c[0]];
    const alreadyStraight = STRAIGHT_HIGH[fullMask] !== 0;

    let flushSuit = null;
    let flushCards = [];
    if (!alreadyFlush) {
      for (const s of SUIT_LIST) {
        if (suitHero[s] >= 1 && suitHero[s] + suitBoard[s] === 4) {
          flushSuit = s;
          flushCards = remCards.filter((c) => c[1] === s);
          break;
        }
      }
    }

    const straightCards = [];
    const straightRanks = [];
    const dirtyCards = [];
    if (!alreadyStraight) {
      for (let ri = 0; ri < 13; ri++) {
        const bit = 1 << ri;
        if (STRAIGHT_HIGH[fullMask | bit] !== 0 && STRAIGHT_HIGH[boardMask | bit] === 0) {
          straightRanks.push(RANKS[ri]);
          for (const s of SUITS) {
            const cand = RANKS[ri] + s;
            if (!visible.has(cand)) {
              straightCards.push(cand);
              if (suitBoard[s] >= 2 && s !== flushSuit && suitHero[s] < 2) {
                dirtyCards.push(cand);
              }
            }
          }
        }
      }
    }

    const uniqueOuts = [...new Set([...flushCards, ...straightCards])];
    const totalOuts = uniqueOuts.length;
    if (totalOuts === 0) return null;

    const nextPct = Math.round((totalOuts / remCount) * 1000) / 10;
    let byRiverPct = nextPct;
    if (board.length === 3) {
      const missBoth = ((remCount - totalOuts) / remCount) * ((remCount - 1 - totalOuts) / (remCount - 1));
      byRiverPct = Math.round((1 - missBoth) * 1000) / 10;
    }

    const parts = [];
    if (flushSuit && flushCards.length) {
      parts.push(`${flushCards.length} ${SUIT_PLURAL_ES[flushSuit]} (${SUIT_SYM[flushSuit]}) completan tu color`);
    }
    if (straightCards.length && straightRanks.length) {
      const rw = straightRanks.map((rk) => RANK_PLURAL_OUTS_ES[rk]).join(" y ");
      parts.push(`${straightCards.length} cartas completan tu escalera (${rw})`);
    }
    const probTxt = board.length === 3
      ? `~${Math.round(nextPct)}% en la próxima carta, ~${Math.round(byRiverPct)}% al River`
      : `~${Math.round(byRiverPct)}% en el River`;
    let summary = parts.join(" + ") + ` (${probTxt})`;
    if (dirtyCards.length > 0 && dirtyCards.length <= 4) {
      summary += `. Ojo: ${dirtyCards.map(fmtCardPrettyEs).join(", ")} también abren peligro de color rival`;
    }
    summary += ".";

    return {
      total_outs: totalOuts,
      flush_suit: flushSuit,
      flush_outs: flushCards.length,
      straight_outs: straightCards.length,
      straight_ranks: straightRanks,
      dirty_cards: dirtyCards.map(fmtCardPrettyEs),
      cards_pretty: uniqueOuts.map(fmtCardPrettyEs),
      next_card_pct: nextPct,
      by_river_pct: byRiverPct,
      summary_es: summary,
    };
  }

  function auditVerdict(v) {
    const issues = [];
    const stackChips = Math.max(0, v.stack_bb * v.big_blind);
    if (v.street !== "PREFLOP" && v.bet_to_call <= 0 && v.action === "FOLD") {
      issues.push("Contradicción: recomienda FOLD cuando pasar (CHECK) es gratis ($0).");
    }
    if (v.bet_to_call > 1e-6 && v.action === "CHECK") {
      issues.push("Contradicción: recomienda CHECK ante una apuesta real.");
    }
    if (v.bet_to_call > 0 && v.bet_to_call >= stackChips - 1e-6 && v.action === "RAISE") {
      issues.push("Contradicción: recomienda RAISE sin fichas detrás (ya estás All-in).");
    }
    if (v.suggested_size != null && v.suggested_size > stackChips + 0.05) {
      issues.push("Tamaño sugerido excede tu stack efectivo.");
    }
    if (v.action === "RAISE" && (v.suggested_size == null || v.suggested_size <= 0)) {
      issues.push("Falta monto en acción RAISE.");
    }
    const expPo = v.bet_to_call > 0 && v.pot + v.bet_to_call > 0 ? v.bet_to_call / (v.pot + v.bet_to_call) : 0;
    if (Math.abs(v.pot_odds - expPo) > 1e-3) {
      issues.push("Pot odds inconsistentes.");
    }
    if (v.equity < 0 || v.equity > 1) {
      issues.push("Equity fuera de rango.");
    }
    return { ok: issues.length === 0, checks_passed: 7 - issues.length, total_checks: 7, issues };
  }

  const RANK_SHORT_ES_SUB = {
    A: "As", K: "Rey", Q: "Reina", J: "J", T: "10",
    "9": "9", "8": "8", "7": "7", "6": "6", "5": "5", "4": "4", "3": "3", "2": "2",
  };

  function maxWindowFillJs(rankMask) {
    let best = 0, rich = 0;
    for (let i = 0; i < STRAIGHT_MASKS.length; i++) {
      const c = POPCOUNT[rankMask & STRAIGHT_MASKS[i][0]];
      if (c > best) best = c;
      if (c >= 3) rich++;
    }
    return [best, rich];
  }

  function analyzeBoardTexture(boardCards) {
    const norm = (boardCards || []).map(normalizeCard);
    const n = norm.length;
    if (n < 3) {
      return {
        wetness: 0, label_es: "Preflop", is_monotone: false, is_four_flush: false,
        is_two_tone: false, flush_suit: null, two_tone_suits: [], is_paired: false,
        four_to_straight: false, connected_draws: false, scare_arrival: null,
        scare_completed_flush: false, scare_completed_straight: false,
        scare_paired: false, scare_overcard: false,
      };
    }
    const suitCounts = { s: 0, h: 0, d: 0, c: 0 };
    const rankCounts = {};
    let rankMask = 0;
    for (const c of norm) {
      const ri = RANK_TO_IDX[c[0]];
      suitCounts[c[1]]++;
      rankCounts[ri] = (rankCounts[ri] || 0) + 1;
      rankMask |= 1 << ri;
    }
    let flushSuit = "s", maxSuit = 0;
    for (const s of ["s", "h", "d", "c"]) {
      if (suitCounts[s] > maxSuit) { maxSuit = suitCounts[s]; flushSuit = s; }
    }
    const twoToneSuits = ["s", "h", "d", "c"].filter((s) => suitCounts[s] === 2);
    const isFourFlush = maxSuit >= 4;
    const isMonotone = maxSuit >= 3;
    const isTwoTone = maxSuit === 2;
    const isPaired = Object.values(rankCounts).some((cnt) => cnt >= 2);
    const [maxWin, richWin] = maxWindowFillJs(rankMask);
    const fourToStraight = maxWin >= 4;
    const connectedDraws = maxWin >= 3;

    let wet = 0;
    if (isFourFlush) wet += 0.68;
    else if (isMonotone) wet += 0.52;
    else if (twoToneSuits.length >= 2) wet += 0.34;
    else if (isTwoTone) wet += 0.25;

    if (fourToStraight) wet += 0.48;
    else if (connectedDraws) wet += 0.26 + (richWin >= 2 ? 0.07 : 0);
    else if (maxWin === 2 && n === 3) {
      const sr = Object.keys(rankCounts).map(Number).sort((a, b) => a - b);
      let minGap = 99;
      for (let i = 0; i < sr.length - 1; i++) minGap = Math.min(minGap, sr[i + 1] - sr[i]);
      if (minGap <= 2) wet += 0.10;
    }
    const broadways = Object.keys(rankCounts).map(Number).filter((r) => r >= 8).length;
    if (broadways >= 2) wet += 0.08;
    if (isPaired && !isMonotone && !fourToStraight) wet -= 0.06;

    const wetness = Math.round(Math.max(0, Math.min(1, wet)) * 1000) / 1000;
    const labelEs = wetness >= 0.62 ? "Mesa muy peligrosa (color/escalera activa)"
      : wetness >= 0.34 ? "Mesa con proyectos abiertos" : "Mesa seca";

    let scareArrival = null, scareFlush = false, scareStraight = false, scarePaired = false, scareOver = false;
    if (n === 4 || n === 5) {
      const prev = norm.slice(0, -1), last = norm[n - 1];
      const lastR = RANK_TO_IDX[last[0]], lastS = last[1];
      const prevSuitCnt = prev.filter((c) => c[1] === lastS).length;
      let prevMask = 0;
      const prevRanks = [];
      for (const c of prev) {
        const ri = RANK_TO_IDX[c[0]];
        prevMask |= 1 << ri;
        prevRanks.push(ri);
      }
      const [prevWin] = maxWindowFillJs(prevMask);
      if (prevSuitCnt === 2 || prevSuitCnt === 3) {
        scareFlush = true;
        scareArrival = `Cayó 3ra/4ta carta de ${SUIT_SYM[lastS]} (posible color completado)`;
      } else if (prevWin < 4 && maxWin >= 4) {
        scareStraight = true;
        scareArrival = `El ${RANK_SHORT_ES_SUB[last[0]]} dejó 4 cartas de escalera en mesa`;
      } else if (prevRanks.includes(lastR)) {
        scarePaired = true;
        scareArrival = `Se dobló el ${RANK_SHORT_ES_SUB[last[0]]} en la mesa`;
      } else if (lastR >= 11 && lastR > Math.max(...prevRanks)) {
        scareOver = true;
        scareArrival = `Cayó carta alta (${RANK_SHORT_ES_SUB[last[0]]}) por encima del Flop`;
      }
    }
    return {
      wetness, label_es: labelEs, is_monotone: isMonotone, is_four_flush: isFourFlush,
      is_two_tone: isTwoTone, flush_suit: maxSuit >= 2 ? flushSuit : null,
      two_tone_suits: twoToneSuits, is_paired: isPaired,
      four_to_straight: fourToStraight, connected_draws: connectedDraws,
      scare_arrival: scareArrival, scare_completed_flush: scareFlush,
      scare_completed_straight: scareStraight, scare_paired: scarePaired, scare_overcard: scareOver,
    };
  }

  function computeRemainingStackBbJs({ startingStackBb, pot, betToCall, bigBlind, street, numOpponents, remainingStackBb, autoDeduct }) {
    const startBb = Math.max(0.5, Number(startingStackBb || 100));
    if (remainingStackBb != null && Number(remainingStackBb) > 0) {
      return Math.round(Math.max(0.5, Math.min(startBb, Number(remainingStackBb))) * 100) / 100;
    }
    if (!autoDeduct || street === "PREFLOP") return Math.round(startBb * 100) / 100;
    const bb = Math.max(0.01, Number(bigBlind || 1));
    const potBeforeBb = Math.max(0, (Number(pot || 0) - Math.max(0, Number(betToCall || 0))) / bb);
    const players = Math.max(2, Number(numOpponents || 1) + 1);
    const dead = players === 2 ? 0.5 : 0;
    const priorHeroBb = Math.max(0, (potBeforeBb - dead) / players);
    return Math.round(Math.max(1.0, startBb - priorHeroBb) * 100) / 100;
  }

  function buildNextStreetPlanJs({ heroCards, boardCards, action, rankClass, isUnpairedAir, hasStrongDraw, drawOuts, equity, outsDetail }) {
    const nBoard = (boardCards || []).length;
    if ((nBoard !== 3 && nBoard !== 4) || action === "FOLD") return null;
    const nextEs = nBoard === 3 ? "Turn" : "River";
    const heroNorm = heroCards.map(normalizeCard);
    const boardNorm = boardCards.map(normalizeCard);
    const heroRanks = heroNorm.map((c) => RANK_TO_IDX[c[0]]);
    const boardRanks = boardNorm.map((c) => RANK_TO_IDX[c[0]]);
    const maxBoardR = Math.max(...boardRanks);

    if ((isUnpairedAir && drawOuts >= 4) || (hasStrongDraw && rankClass >= 8 && equity < 0.54)) {
      const hitParts = [];
      if (outsDetail) {
        if (outsDetail.flush_suit && SUIT_SYM[outsDetail.flush_suit]) hitParts.push(SUIT_SYM[outsDetail.flush_suit]);
        if (Array.isArray(outsDetail.straight_ranks) && outsDetail.straight_ranks.length) {
          hitParts.push(outsDetail.straight_ranks.slice(0, 3).join("/"));
        }
      }
      if (!hitParts.length) {
        hitParts.push([...new Set(heroNorm.map((c) => RANK_SHORT_ES_SUB[c[0]]))].join("/"));
      }
      return {
        next_street: nextEs.toUpperCase(),
        tone: "draw",
        summary_es: `Plan en ${nextEs}: si pega ${hitParts.join(" o ")} → cobra fuerte; si falla y apuestan → frena`,
      };
    }

    const dangerParts = [];
    const suitCounts = { s: 0, h: 0, d: 0, c: 0 };
    for (const c of boardNorm) suitCounts[c[1]]++;
    for (const s of ["s", "h", "d", "c"]) {
      if ((suitCounts[s] === 2 || suitCounts[s] === 3) && rankClass > 4) {
        const heroHi = heroNorm.some((c) => c[1] === s && RANK_TO_IDX[c[0]] >= 10);
        const heroCnt = heroNorm.filter((c) => c[1] === s).length;
        if (!(suitCounts[s] === 2 && heroCnt >= 2) && !(suitCounts[s] === 3 && heroHi)) {
          dangerParts.push(SUIT_SYM[s]);
        }
      }
    }
    if (rankClass === 8) {
      const heroMaxR = Math.max(...heroRanks);
      const overs = [];
      if (maxBoardR < 12 && !heroRanks.includes(12) && heroMaxR < 12) overs.push("As");
      if (maxBoardR < 11 && !heroRanks.includes(11) && heroMaxR < 11) overs.push("Rey");
      if (overs.length) dangerParts.push(overs.join("/"));
    }
    if (rankClass >= 6 && dangerParts.length < 2) {
      let bMask = 0;
      for (const r of boardRanks) bMask |= 1 << r;
      const [prevWin] = maxWindowFillJs(bMask);
      if (prevWin < 4) {
        const scRanks = [];
        for (let ri = 12; ri >= 0; ri--) {
          if ((bMask & (1 << ri)) !== 0) continue;
          if (maxWindowFillJs(bMask | (1 << ri))[0] >= 4 && !heroRanks.includes(ri)) {
            scRanks.push(RANK_SHORT_ES_SUB[RANKS[ri]]);
          }
        }
        if (scRanks.length) dangerParts.push(scRanks.slice(0, 2).join("/"));
      }
    }
    if ((rankClass === 4 || rankClass === 5) && new Set(boardRanks).size === boardRanks.length) {
      return {
        next_street: nextEs.toUpperCase(),
        tone: "safe",
        summary_es: `Plan en ${nextEs}: sigue cobrando fuerte; solo frena si se dobla la mesa y te resuben`,
      };
    }
    if (dangerParts.length) {
      const tail = equity >= 0.62 ? "vuelve a cobrar" : "controla el bote";
      return {
        next_street: nextEs.toUpperCase(),
        tone: "caution",
        summary_es: `Plan en ${nextEs}: si cae ${dangerParts.slice(0, 2).join(" o ")} → frena; en carta baja limpia → ${tail}`,
      };
    }
    if (equity >= 0.72) {
      return {
        next_street: nextEs.toUpperCase(),
        tone: "safe",
        summary_es: `Plan en ${nextEs}: casi ninguna carta te asusta → prepara apuesta grande por valor`,
      };
    }
    return {
      next_street: nextEs.toUpperCase(),
      tone: "caution",
      summary_es: `Plan en ${nextEs}: si mejora tu mano cobra; si el rival mete presión fuerte → frena`,
    };
  }

  function solveTurnDepthLimitedLightJs({ heroCards, boardCards, pot, betToCall, effectiveStack, equity, rankClass, isUnpairedAir, drawOuts, profile, conf, texture }) {
    const heroNorm = heroCards.map(normalizeCard);
    const boardNorm = boardCards.map(normalizeCard);
    const P = Math.max(0.01, Number(pot));
    const eff = Math.max(0.01, Number(effectiveStack));
    const blockers = analyzeBlockers(heroNorm, boardNorm, rankClass);
    const bluffBon = Number(blockers.bluff_bonus || 0);
    const wetness = Number(texture.wetness || 0);
    const scareRate = Math.min(0.48, wetness * 0.45 + (rankClass >= 8 ? 0.12 : 0.04));

    if (betToCall <= 0) {
      const protLoss = (!isUnpairedAir && equity >= 0.52) ? P * (0.16 * scareRate + 0.10 * wetness) * Math.min(1, equity) : 0;
      const checkEv = equity * P - protLoss;
      const cands = [
        ["33% bote", Math.round(Math.min(eff, P * 0.33) * 100) / 100],
        ["66% bote", Math.round(Math.min(eff, P * 0.66) * 100) / 100],
      ];
      if (profile === "recreational") {
        cands.push(["100% bote", Math.round(Math.min(eff, P * 1.00) * 100) / 100]);
        if (eff > P * 1.12 && eff <= P * 2.2) cands.push(["All-in", Math.round(eff * 100) / 100]);
        else if (eff > P * 2.2) cands.push(["130% bote", Math.round(Math.min(eff, P * 1.30) * 100) / 100]);
      } else if (!(profile === "nit" && conf >= 0.70 && equity < 0.80)) {
        const capF = profile === "maniac" ? 0.80 : 0.75;
        cands.push([profile === "maniac" ? "80% bote" : "75% bote", Math.round(Math.min(eff, P * capF) * 100) / 100]);
        if (eff <= P * 1.25) cands.push(["All-in", Math.round(eff * 100) / 100]);
      }
      const seen = new Set();
      const rows = [];
      for (const [lbl, bUsd] of cands) {
        if (bUsd <= 0 || seen.has(bUsd)) continue;
        seen.add(bUsd);
        const sRatio = bUsd / P;
        const gtoFold = sRatio / (1 + sRatio);
        let foldP = gtoFold;
        if (profile === "recreational") foldP = gtoFold * (1 - 0.45 * conf);
        else if (profile === "nit") foldP = Math.min(0.84, gtoFold * (1 + 0.32 * conf));
        else if (profile === "maniac") foldP = gtoFold * (1 - 0.30 * conf);
        foldP = Math.max(0.04, Math.min(0.88, foldP + bluffBon * 0.85));

        let narrowing = 0.08 + 0.07 * Math.min(1.5, sRatio);
        if (profile === "recreational") narrowing *= (1 - 0.42 * conf);
        else if (profile === "nit") narrowing *= (1 + 0.45 * conf);
        const eqCalled = Math.max(0.03, Math.min(0.98, equity - narrowing * (1 - equity * 0.65)));
        const denial = !isUnpairedAir ? 0.04 * Math.min(1.2, sRatio) * (scareRate + wetness * 0.5) : 0;
        const realizedEq = Math.min(0.98, eqCalled + denial);
        let riverExt = 0;
        if (equity >= 0.74 && !isUnpairedAir && eff > bUsd) {
          const extR = profile === "recreational" ? 0.24 : profile === "nit" ? 0.10 : 0.16;
          riverExt = Math.min(eff - bUsd, (P + 2 * bUsd) * 0.55) * extR * (equity - 0.55);
        }
        const calledEv = realizedEq * (P + 2 * bUsd) - bUsd + riverExt;
        const betEv = foldP * P + (1 - foldP) * calledEv;
        rows.push({
          label: Math.abs(bUsd - eff) <= 0.02 ? "All-in" : lbl,
          bet_size_usd: bUsd,
          bet_frac_pot: Math.round(sRatio * 100) / 100,
          bet_ev_usd: Math.round(betEv * 100) / 100,
          check_ev_usd: Math.round(checkEv * 100) / 100,
          ev_gain_usd: Math.round((betEv - checkEv) * 100) / 100,
        });
      }
      rows.sort((a, b) => b.bet_ev_usd - a.bet_ev_usd);
      return { engine: "turn_light_v1", best_size: rows[0] || null, size_comparison: rows, blockers };
    }
    return { engine: "turn_light_v1", size_comparison: null, blockers };
  }

  function solveRiverLightSubgameJs({ heroCards, boardCards, pot, betToCall, effectiveStack, heroIsIp, villainRange, profile, conf }) {
    let vRng = "top 30%";
    if (profile === "recreational" && betToCall <= 0 && conf >= 0.70) vRng = "top 56%";
    else if (villainRange && String(villainRange).trim()) vRng = villainRange;
    else if (profile === "nit" && betToCall <= 0 && conf >= 0.70) vRng = "top 20%";
    const hRng = heroIsIp ? "top 28%" : "top 30%";
    const lock = (profile === "nit" || profile === "recreational" || profile === "maniac") ? profile : "none";
    const heroNorm = heroCards.map(normalizeCard);
    const boardNorm = boardCards.map(normalizeCard);

    if (betToCall <= 0) {
      const P = Math.max(0.01, Number(pot));
      const eff = Math.max(0.01, Number(effectiveStack));
      const spot = heroIsIp ? "ip_after_check" : "root_oop";
      const cands = [
        ["33% bote", Math.round(Math.min(eff, P * 0.33) * 100) / 100],
        ["66% bote", Math.round(Math.min(eff, P * 0.66) * 100) / 100],
      ];
      if (profile === "recreational") {
        cands.push(["100% bote", Math.round(Math.min(eff, P * 1.00) * 100) / 100]);
        if (eff > P * 1.12) {
          cands.push(eff <= P * 1.85 ? ["All-in", Math.round(eff * 100) / 100] : ["135% bote", Math.round(Math.min(eff, P * 1.35) * 100) / 100]);
        }
      } else if (profile === "maniac") {
        cands.push(["80% bote", Math.round(Math.min(eff, P * 0.80) * 100) / 100]);
        if (eff <= P * 1.25) cands.push(["All-in", Math.round(eff * 100) / 100]);
      } else {
        cands.push(["75% bote", Math.round(Math.min(eff, P * 0.75) * 100) / 100]);
        if (eff <= P * 1.20 && profile !== "nit") cands.push(["All-in", Math.round(eff * 100) / 100]);
      }
      const seen = new Set();
      const rows = [];
      let primary = null;
      for (const [lbl, cb] of cands) {
        if (cb <= 0 || seen.has(cb)) continue;
        seen.add(cb);
        const sub = solveRiverCfr({
          hero_cards: heroNorm, board_cards: boardNorm, pot: P, bet_size: cb, effective_stack: eff,
          hero_is_ip: heroIsIp, spot, oop_range: heroIsIp ? vRng : hRng, ip_range: heroIsIp ? hRng : vRng,
          iterations: 50, max_combos: 42, villain_lock: lock, lock_trust: lock !== "none" ? conf : 0, compare_sizes: false,
        });
        if (!primary) primary = sub;
        const chkA = sub.actions.find((a) => a.action === "CHECK");
        const betA = sub.actions.find((a) => a.action.startsWith("BET"));
        const chkEv = chkA ? chkA.ev_usd : 0;
        const betEv = betA ? betA.ev_usd : chkEv;
        rows.push({
          label: Math.abs(cb - eff) <= 0.02 ? "All-in" : lbl,
          bet_size_usd: cb,
          bet_frac_pot: Math.round((cb / P) * 100) / 100,
          bet_freq: betA ? betA.freq : 0,
          bet_ev_usd: betEv,
          check_ev_usd: chkEv,
          ev_gain_usd: Math.round((betEv - chkEv) * 100) / 100,
        });
      }
      rows.sort((a, b) => (b.bet_ev_usd - a.bet_ev_usd) || (b.bet_freq - a.bet_freq));
      return { engine: "river_cfr_light_v1", best_size: rows[0] || null, size_comparison: rows, blockers: primary ? primary.blockers : {} };
    }

    const B = Math.max(0.01, Number(betToCall));
    const potBefore = Math.max(0.01, Number(pot) - B);
    const res = solveRiverCfr({
      hero_cards: heroNorm, board_cards: boardNorm, pot: potBefore, bet_size: B, effective_stack: Math.max(B, Number(effectiveStack) + B),
      hero_is_ip: heroIsIp, spot: "facing_bet", oop_range: heroIsIp ? vRng : hRng, ip_range: heroIsIp ? hRng : vRng,
      iterations: 60, max_combos: 46, villain_lock: lock, lock_trust: lock !== "none" ? conf : 0, compare_sizes: false,
    });
    const callA = res.actions.find((a) => a.action.startsWith("CALL"));
    const raiseA = res.actions.find((a) => a.action.includes("RAISE"));
    return {
      engine: "river_cfr_light_v1",
      call_freq: callA ? callA.freq : 0,
      call_ev_usd: callA ? callA.ev_usd : 0,
      raise_freq: raiseA ? raiseA.freq : 0,
      raise_ev_usd: raiseA ? raiseA.ev_usd : null,
      size_comparison: null,
      blockers: res.blockers,
    };
  }

  function createAdvisor(rangesData) {
    const sets = {};
    const pcts = {};
    for (const tSize of Object.keys(rangesData.ranges)) {
      sets[tSize] = {};
      pcts[tSize] = {};
      for (const prof of Object.keys(rangesData.ranges[tSize])) {
        sets[tSize][prof] = {};
        pcts[tSize][prof] = {};
        for (const pos of Object.keys(rangesData.ranges[tSize][prof])) {
          sets[tSize][prof][pos] = {};
          pcts[tSize][prof][pos] = {};
          for (const act of Object.keys(rangesData.ranges[tSize][prof][pos])) {
            const list = rangesData.ranges[tSize][prof][pos][act];
            sets[tSize][prof][pos][act] = new Set(list);
            pcts[tSize][prof][pos][act] = rangePct(list);
          }
        }
      }
    }

    function advise(opts) {
      const t0 = performance.now();
      const heroCards = opts.hero_cards;
      const boardCards = opts.board_cards || [];
      const pos = (opts.position || "BTN").toUpperCase();
      const pot = Math.max(0, Number(opts.pot ?? 1.5));
      const betToCall = Math.max(0, Number(opts.bet_to_call ?? 0));
      const profile = normalizeProfile(opts.table_profile);
      const conf = profile === "standard" ? 1.0 : Math.max(0.25, Math.min(1.0, Number(opts.read_confidence ?? 1.0)));
      const lowConf = profile !== "standard" && conf < 0.70;
      const tSize = opts.table_size === "9-max" ? "9-max" : "6-max";
      const numOpponents = Math.max(1, Math.min(8, Number(opts.num_opponents || 1)));
      const villainRange = opts.villain_range || null;
      const bigBlind = Math.max(0.01, Number(opts.big_blind || 1.0));
      const preflopScenario = (opts.preflop_scenario || "auto").toLowerCase();
      const raiseLevel = Math.max(Number(opts.raise_level || 0), opts.facing_raise ? 1 : 0);
      const facingRaise = raiseLevel >= 1;
      const facing4Bet = raiseLevel >= 2;
      const handHistory = opts.hand_history || null;
      const impliedOdds = opts.implied_odds ?? null;
      const bayesianPool = opts.bayesian_pool || null;
      const stackBb = Math.max(0.5, Number(opts.stack_bb ?? 100));
      const openRaiseTo = opts.open_raise_to ?? null;
      const limpers = opts.limpers ?? null;
      const iterations = opts.iterations || 2000;
      const seed = opts.seed ?? null;
      const useSubgameSolver = opts.use_subgame_solver !== false;

      const potOdds = calculatePotOdds(pot, betToCall);
      const canonical = canonicalizeStartingHand(heroCards);
      const canonicalEs = describeCanonicalHand(canonical);
      const posEs = POSITION_LABELS_ES[pos] || pos;

      const streetMap = { 0: "PREFLOP", 3: "FLOP", 4: "TURN", 5: "RIVER" };
      const street = streetMap[boardCards.length];
      const effStackBb = computeRemainingStackBbJs({
        startingStackBb: stackBb,
        pot,
        betToCall,
        bigBlind,
        street,
        numOpponents,
        remainingStackBb: opts.remaining_stack_bb ?? null,
        autoDeduct: Boolean(opts.auto_stack_deduct),
      });
      const stackChips = effStackBb * bigBlind;
      const texture = street !== "PREFLOP" ? analyzeBoardTexture(boardCards) : null;

      const histInfo = street !== "PREFLOP" ? resolveHistoryRange(handHistory, profile) : { range: null, summary: null, priorReraise: false };

      let effectiveVillainRange = villainRange;
      let boardFilter = null;
      if (!effectiveVillainRange) {
        if (street === "PREFLOP" && (preflopScenario === "vs_5bet" || preflopScenario === "5bet")) {
          effectiveVillainRange = (profile === "nit" && conf >= 0.70) ? DEFAULT_5BET_VILLAIN_RANGE_NIT
            : (profile === "maniac" && conf >= 0.70) ? DEFAULT_5BET_VILLAIN_RANGE_MANIAC
            : DEFAULT_5BET_VILLAIN_RANGE;
        } else if (street === "PREFLOP" && (preflopScenario === "vs_3bet" || preflopScenario === "3bet")) {
          effectiveVillainRange = (profile === "nit" && conf >= 0.70) ? DEFAULT_3BET_VILLAIN_RANGE_NIT
            : (profile === "maniac" && conf >= 0.70) ? DEFAULT_3BET_VILLAIN_RANGE_MANIAC
            : DEFAULT_3BET_VILLAIN_RANGE;
        } else if (street !== "PREFLOP" && facing4Bet && betToCall > 0) {
          const targetPct = profile === "nit" ? 4 : profile === "recreational" ? 5 : profile === "maniac" ? 14 : 7;
          const airT = profile === "nit" ? 0.03 : profile === "maniac" ? 0.18 : 0.08;
          effectiveVillainRange = `top ${Math.round(lerp(7, targetPct, conf))}%`;
          boardFilter = { air_weight: lerp(0.08, airT, conf), draw_weight: 0.65, underpair_weight: 0.15 };
        } else if (street !== "PREFLOP" && facingRaise && betToCall > 0) {
          const basePct = histInfo.priorReraise ? 10 : 18;
          const stdAir = street === "FLOP" ? 0.12 : 0.08;
          let targetPct = basePct, airT = stdAir;
          if (profile === "nit") { targetPct = histInfo.priorReraise ? 6 : 9; airT = 0.04; }
          else if (profile === "recreational") { targetPct = histInfo.priorReraise ? 8 : 12; airT = 0.08; }
          else if (profile === "maniac") { targetPct = histInfo.priorReraise ? 18 : 28; airT = street === "FLOP" ? 0.28 : 0.22; }
          effectiveVillainRange = `top ${Math.round(lerp(basePct, targetPct, conf))}%`;
          boardFilter = {
            air_weight: lerp(stdAir, airT, conf),
            draw_weight: street !== "RIVER" ? 0.75 : 0.15,
            underpair_weight: street === "FLOP" ? 0.25 : 0.10,
          };
        } else if (street !== "PREFLOP" && histInfo.range) {
          effectiveVillainRange = histInfo.range;
          if (betToCall > 0) {
            const stdAir = street === "FLOP" ? 0.22 : street === "TURN" ? 0.16 : 0.12;
            const airT = profile === "nit" ? stdAir * 0.35 : profile === "maniac" ? Math.min(0.45, stdAir * 1.8) : stdAir;
            boardFilter = {
              air_weight: lerp(stdAir, airT, conf),
              draw_weight: street !== "RIVER" ? 0.85 : 0.18,
              underpair_weight: street === "FLOP" ? 0.40 : street === "TURN" ? 0.22 : 0.10,
            };
          }
        } else if (street !== "PREFLOP" && betToCall > 0) {
          const potBeforeBet = Math.max(pot - betToCall, bigBlind);
          const betRatio = betToCall / potBeforeBet;
          const isBig = betRatio >= 0.65;
          const stdPct = (street === "RIVER" && isBig) ? 24 : isBig ? 30 : 38;
          const stdAir = street === "FLOP" ? (isBig ? 0.24 : 0.32) : street === "TURN" ? (isBig ? 0.16 : 0.22) : (isBig ? 0.13 : 0.18);
          let targetPct = stdPct, targetAir = stdAir;
          if (profile === "recreational") {
            targetPct = isBig ? 40 : 50;
            targetAir = street === "FLOP" ? 0.24 : street === "TURN" ? 0.16 : 0.10;
          } else if (profile === "nit") {
            targetPct = isBig ? 11 : 16;
            targetAir = street === "FLOP" ? 0.08 : street === "TURN" ? 0.05 : 0.04;
          } else if (profile === "maniac") {
            targetPct = isBig ? 48 : 58;
            targetAir = street === "FLOP" ? 0.44 : street === "TURN" ? 0.38 : 0.34;
          }
          effectiveVillainRange = `top ${Math.round(lerp(stdPct, targetPct, conf))}%`;
          boardFilter = {
            air_weight: lerp(stdAir, targetAir, conf),
            draw_weight: street !== "RIVER" ? 0.85 : (profile === "maniac" ? 0.28 : 0.18),
            underpair_weight: street === "FLOP" ? 0.45 : street === "TURN" ? 0.25 : 0.10,
          };
        } else if (street !== "PREFLOP" && betToCall === 0 && profile === "nit" && conf >= 0.70) {
          effectiveVillainRange = "top 18%";
        } else if (street !== "PREFLOP" && betToCall === 0 && profile === "maniac" && conf >= 0.70) {
          effectiveVillainRange = "top 50%";
        }
      }

      const eqRes = calculateEquityDetailed(heroCards, boardCards, numOpponents, effectiveVillainRange, iterations, seed, boardFilter);
      const equity = eqRes.equity;
      const evCall = equity * (pot + betToCall) - betToCall;

      let action, suggestedSize = null, suggestedLabel = null, handCat, handStrength, impliedBonus = 0;
      let line1, line2;

      let pfIsRfi = false;
      let pfIsVs3Bet = false;
      let pfIsVs5Bet = false;

      if (street === "PREFLOP") {
        const posRanges = sets[tSize][profile][pos];
        const posPcts = pcts[tSize][profile][pos];
        const stdRanges = sets[tSize].standard[pos];
        const profMeta = rangesData.metadata.profiles[profile];
        const profName = PROFILE_NAMES_ES[profile] || "mesa normal";
        handStrength = equity;

        const isVs5Bet = preflopScenario === "vs_5bet" || preflopScenario === "5bet";
        const isVs3Bet = !isVs5Bet && (preflopScenario === "vs_3bet" || preflopScenario === "3bet");
        const isRfi =
          !isVs5Bet &&
          !isVs3Bet &&
          (preflopScenario === "rfi" ||
            (preflopScenario === "auto" && (betToCall <= 0 || (betToCall <= bigBlind && pot <= 3.5 * bigBlind))));
        pfIsRfi = isRfi;
        pfIsVs3Bet = isVs3Bet;
        pfIsVs5Bet = isVs5Bet;

        if (isVs5Bet) {
          if (FIVE_BET_SHOVE.has(canonical)) {
            action = "RAISE";
            suggestedSize = Math.round(Math.max(betToCall * 2, pot + betToCall) * 100) / 100;
            suggestedLabel = "All-in (máximo valor)";
            handCat = `Monstruo ante 5-Bet / All-in: ${canonicalEs}`;
            line1 = `Preflop ante 5-Bet / All-in: ${canonical} (${canonicalEs}) tiene ${(equity * 100).toFixed(1)}% incluso frente a rango monstruo (QQ+, AK).`;
            line2 = `Ve All-in por valor máximo (mínimo exigido: ${(potOdds * 100).toFixed(1)}%).`;
          } else if (
            (FIVE_BET_CALL_STD.has(canonical) && profile === "standard" && equity >= potOdds - 0.02) ||
            (FIVE_BET_CALL_MANIAC.has(canonical) && profile === "maniac" && !lowConf && equity >= potOdds - 0.04) ||
            (profile !== "nit" && equity >= potOdds + 0.02)
          ) {
            action = "CALL";
            handCat = `Pagar 5-Bet / All-in por precio: ${canonicalEs}`;
            line1 = `Preflop ante 5-Bet / All-in: ${canonical} (${canonicalEs}) tiene ${(equity * 100).toFixed(1)}% frente a rango extremo y el bote pide ${(potOdds * 100).toFixed(1)}%.`;
            line2 = `Por el precio que ya ofrece el bote, iguala (CALL) el All-in.`;
          } else {
            action = "FOLD";
            handCat = `Retirada disciplinada ante 5-Bet / All-in (${canonicalEs})`;
            line1 = `Preflop ante 5-Bet / All-in: ${canonical} (${canonicalEs}) solo tiene ${(equity * 100).toFixed(1)}% (pide ${(potOdds * 100).toFixed(1)}%).`;
            line2 = `Contra una 5-Bet / All-in estas manos van muy dominadas: haz FOLD y protege tus fichas.`;
          }
        } else if (isVs3Bet) {
          const isIp = pos === "CO" || pos === "BTN";
          let fourBetSet, call3BetSet;
          if (profile === "nit" && !lowConf) {
            fourBetSet = FOUR_BET_NIT;
            call3BetSet = CALL_3BET_NIT;
          } else if (profile === "maniac" && !lowConf) {
            fourBetSet = FOUR_BET_MANIAC;
            call3BetSet = CALL_3BET_MANIAC;
          } else if (profile === "recreational") {
            fourBetSet = FOUR_BET_REC;
            call3BetSet = CALL_3BET_REC;
          } else {
            fourBetSet = (pos === "CO" || pos === "BTN" || pos === "SB") ? FOUR_BET_STD_LATE : FOUR_BET_STD_EARLY;
            call3BetSet = isIp ? CALL_3BET_STD_IP : CALL_3BET_STD_OOP;
          }
          const fbMult = isIp ? 2.4 : 2.7;
          const fbSize = Math.round(Math.min(stackChips, Math.max(betToCall, bigBlind * 8) * fbMult) * 100) / 100;
          const isShortTrap = stackBb <= 24 && betToCall >= 0.22 * stackChips;

          if (fourBetSet.has(canonical)) {
            action = "RAISE";
            if (stackBb <= 28) {
              suggestedSize = Math.round(stackChips * 100) / 100;
              suggestedLabel = `All-in (${Math.round(stackBb)} BB — valor)`;
              line2 = `Con stack corto (${Math.round(stackBb)} BB), mete All-in por valor máximo.`;
            } else {
              suggestedSize = fbSize;
              suggestedLabel = `${fmtNum(fbSize)} (4-Bet ${fbMult.toFixed(1)}x su 3-Bet)`;
              line2 = `Vuelve a subir (4-Bet) a ${fbMult.toFixed(1)}x su 3-Bet para jugar por el bote grande por valor.`;
            }
            handCat = `4-Bet por valor (resubir su 3-Bet): ${canonicalEs}`;
            line1 = `Preflop ante 3-Bet desde ${posEs}: ${canonical} (${canonicalEs}) tiene ${(equity * 100).toFixed(1)}% frente a rango fuerte de resubida en ${profName}.`;
          } else if (isShortTrap && !isIp && !["JJ", "TT", "AQs"].includes(canonical)) {
            action = "FOLD";
            handCat = `Trampa de stack corto (${Math.round(stackBb)} BB) ante 4-Bet/3-Bet`;
            line1 = `Con stack corto (${Math.round(stackBb)} BB), pagar con ${canonical} compromete >45% de tu caja contra rango fuerte (QQ+, AK).`;
            line2 = `Evita pagar media caja fuera de posición con manos dominables: haz FOLD disciplinado.`;
          } else if (call3BetSet.has(canonical) && !(potOdds > 0.45 && equity < potOdds)) {
            action = "CALL";
            handCat = `Defensa vs 3-Bet (pagar): ${canonicalEs}`;
            line1 = `Preflop ante 3-Bet desde ${posEs}: ${canonical} (${canonicalEs}) tiene ${(equity * 100).toFixed(1)}% frente a rango de 3-Bet (pide ${(potOdds * 100).toFixed(1)}%).`;
            line2 = `Iguala (CALL) la resubida para ver el flop con buena jugabilidad sin sobrecomprometer el bote.`;
          } else {
            action = "FOLD";
            handCat = `Fuera de defensa ante 3-Bet (${canonicalEs})`;
            line1 = `Preflop ante 3-Bet desde ${posEs}: ${canonical} (${canonicalEs}) solo tiene ${(equity * 100).toFixed(1)}% frente al rango fuerte que te resubió.`;
            line2 = `Pagar una resubida con mano dominada pierde fichas a largo plazo: retírate (FOLD).`;
          }
        } else if (isRfi) {
          const rfiSet = (lowConf && profile === "nit") ? stdRanges.rfi : posRanges.rfi;
          const rfiPct = (lowConf && profile === "nit") ? pcts[tSize].standard[pos].rfi : posPcts.rfi;
          const baseMult = stackBb <= 25 ? Math.min(profMeta.open_size_bb[pos], 2.2) : profMeta.open_size_bb[pos];
          const extraLimpers =
            limpers != null
              ? Math.max(0, Math.min(4, Math.floor(limpers)))
              : betToCall === 0 && pos !== "BB" && pot <= 3.5 * bigBlind
                ? 0
                : Math.max(0, Math.min(4, Math.floor(Math.max(0, pot - 1.5 * bigBlind) / bigBlind)));
          const openSize = Math.round(Math.min(stackChips, (baseMult + extraLimpers) * bigBlind) * 100) / 100;

          if (rfiSet.has(canonical)) {
            action = "RAISE";
            suggestedSize = openSize;
            const sizeBb = openSize / bigBlind;
            suggestedLabel = `${fmtNum(openSize)} (${sizeBb.toFixed(1)} BB)`;
            handCat = `Mano de apertura (RFI): ${canonicalEs} — top ${rfiPct.toFixed(1)}% en ${pos}`;
            line1 = `Preflop desde ${posEs}: ${canonical} (${canonicalEs}) entra en rango de apertura (${rfiPct.toFixed(1)}% en ${profName}) con ${(equity * 100).toFixed(1)}% de probabilidad de ganar.`;
            line2 = `Sube (RAISE) a ${sizeBb.toFixed(1)} BB para tomar la iniciativa y sacar valor.`;
          } else if (pos === "BB" && betToCall === 0) {
            action = "CHECK";
            handCat = `Opción gratis en Ciega Grande: ${canonicalEs}`;
            line1 = `Preflop desde ${posEs}: ${canonical} (${(equity * 100).toFixed(1)}% de probabilidad) queda fuera del rango de subida por valor (${rfiPct.toFixed(1)}%).`;
            line2 = `No hay apuesta que pagar (0% requerido): pasa gratis (CHECK) para ver el flop.`;
          } else {
            action = "FOLD";
            handCat = `Fuera de rango de apertura (${canonicalEs} en ${pos})`;
            line1 = `Preflop desde ${posEs}: ${canonical} (${canonicalEs}, ${(equity * 100).toFixed(1)}% prob.) queda fuera del rango selectivo (${rfiPct.toFixed(1)}% en ${profName}).`;
            line2 = `Entrar desde ${pos} con esta mano te deja dominado: retírate (FOLD) y espera mejor ocasión.`;
          }
        } else {
          let threeBetSet = posRanges.three_bet;
          let callSet = posRanges.call;
          if (lowConf) {
            if (profile === "maniac") {
              threeBetSet = new Set([...stdRanges.three_bet, ...[...posRanges.three_bet].filter((h) => stdRanges.call.has(h))]);
              callSet = new Set([...stdRanges.call, ...[...posRanges.three_bet].filter((h) => !threeBetSet.has(h))]);
            } else if (profile === "nit") {
              const keepSafe = new Set(["QQ", "JJ", "TT", "AQs", "AJs", "KQs", "AQo"]);
              callSet = new Set([...posRanges.call, ...[...stdRanges.call].filter((h) => keepSafe.has(h))]);
            }
          }
          const tbPct = posPcts.three_bet;
          const callPct = posPcts.call;
          const isIp = pos === "CO" || pos === "BTN";
          const tbMult = isIp ? profMeta.three_bet_mult_ip : profMeta.three_bet_mult_oop;
          let villainOpen;
          if (openRaiseTo != null && openRaiseTo > 0) {
            villainOpen = Math.max(Number(openRaiseTo), 2 * bigBlind);
          } else if (pos === "BB" && betToCall <= 1.5 * bigBlind) {
            villainOpen = Math.max(2 * bigBlind, betToCall + bigBlind);
          } else if (pos === "SB" && betToCall <= 1.75 * bigBlind) {
            villainOpen = Math.max(2 * bigBlind, betToCall + 0.5 * bigBlind);
          } else {
            villainOpen = Math.max(betToCall, 2 * bigBlind);
          }
          const squeezeExtra = Math.max(0, Math.min(3, Math.round((pot - 1.5 * bigBlind - villainOpen) / Math.max(villainOpen, bigBlind))));
          const tbSize = Math.round(Math.min(stackChips, villainOpen * tbMult + squeezeExtra * villainOpen) * 100) / 100;
          const isOversizedOpen = villainOpen >= 4.5 * bigBlind;
          const tightCallSet = isIp ? CALL_3BET_STD_IP : CALL_3BET_STD_OOP;
          const oversizedCallOk =
            tightCallSet.has(canonical) ||
            (callSet.has(canonical) && equity >= potOdds + 0.04 && stackBb >= (villainOpen / bigBlind) * 15);
          const shortJam = new Set(["AA", "KK", "QQ", "JJ", "TT", "AKs", "AKo", "AQs"]);
          const shortFlat = new Set(["KQs", "AJs", "ATs", "KJs", "QJs", "JTs", "99", "88", "77", "AQo"]);

          if (stackBb <= 18 && shortJam.has(canonical)) {
            action = "RAISE";
            suggestedSize = Math.round(stackChips * 100) / 100;
            suggestedLabel = `All-in (${Math.round(stackBb)} BB — Push por valor)`;
            handCat = `All-in Directo con stack corto (${Math.round(stackBb)} BB): ${canonicalEs}`;
            line1 = `Con solo ${Math.round(stackBb)} BB en ${posEs}, ${canonical} (${(equity * 100).toFixed(1)}%) NO debe hacer 3-Bet corto ni solo pagar.`;
            line2 = `Mete All-in directo: cobras el bote muerto si foldean o vas por delante sin quedar atrapado en el flop.`;
          } else if (stackBb <= 20 && shortFlat.has(canonical) && threeBetSet.has(canonical)) {
            action = "CALL";
            handCat = `Pago disciplinado con stack corto (${Math.round(stackBb)} BB): ${canonicalEs}`;
            line1 = `Con ${Math.round(stackBb)} BB, hacer 3-Bet con ${canonical} compromete ~30% de tu caja y te atrapa ante 4-Bet.`;
            line2 = `Iguala barato (CALL) para ver el flop con buena jugabilidad sin arriesgar toda tu caja preflop.`;
          } else if (threeBetSet.has(canonical)) {
            action = "RAISE";
            suggestedSize = tbSize;
            suggestedLabel = `${fmtNum(tbSize)} (${tbMult.toFixed(1)}x la subida rival)`;
            handCat = `Mano de resubida (3-Bet): ${canonicalEs} — top ${tbPct.toFixed(1)}% en ${pos}`;
            line1 = `Preflop desde ${posEs}: ${canonical} (${canonicalEs}) entra en rango de 3-Bet (${tbPct.toFixed(1)}% en ${profName}) con ${(equity * 100).toFixed(1)}% de probabilidad.`;
            line2 = `Resube (3-Bet) a ${tbMult.toFixed(1)}x la apuesta rival para castigar y aislar con ventaja.`;
          } else if (callSet.has(canonical) && !(potOdds > 0.44 && equity < potOdds) && (!isOversizedOpen || oversizedCallOk)) {
            action = "CALL";
            handCat = `Mano para pagar (CALL): ${canonicalEs} — rango ${callPct.toFixed(1)}%`;
            line1 = `Preflop desde ${posEs}: ${canonical} (${canonicalEs}) entra en rango de pago (${callPct.toFixed(1)}% en ${profName}) con ${(equity * 100).toFixed(1)}% de probabilidad.`;
            line2 = `Iguala (CALL) para ver el flop con buena jugabilidad y potencial de mejora.`;
          } else {
            action = "FOLD";
            handCat = `Fuera de rango frente a subida (${canonicalEs})`;
            line1 = `Preflop desde ${posEs}: ${canonical} (${(equity * 100).toFixed(1)}% prob.) no entra en 3-Bet (${tbPct.toFixed(1)}%) ni en pagar (${callPct.toFixed(1)}%) en ${profName}.`;
            line2 = `Pagar contra una subida compromete fichas sin ventaja (exige ${(potOdds * 100).toFixed(1)}%): retírate (FOLD).`;
          }
        }
      } else {
        const analysis = analyzePostflopHand(heroCards, boardCards);
        handCat = analysis.category_es;
        handStrength = analysis.hand_strength;
        const profName = PROFILE_NAMES_ES[profile] || "mesa normal";
        const basePot = Math.max(pot, bigBlind);

        if (betToCall <= 0 || street === "RIVER" || impliedOdds === false || facing4Bet) impliedBonus = 0;
        else if (impliedOdds === true) impliedBonus = profile === "recreational" ? 0.05 : 0.025;
        else if (analysis.has_strong_draw && betToCall <= 0.75 * Math.max(pot, 0.01)) {
          const mwDisc = numOpponents >= 3 ? 0.65 : numOpponents >= 2 ? 0.85 : 1.0;
          impliedBonus = (profile === "recreational" ? 0.045 : 0.02) * mwDisc;
        }

        let realization = 1.0;
        if (betToCall > 0) {
          if (street === "FLOP" || street === "TURN") {
            if (numOpponents >= 3) {
              if (analysis.rank_class >= 8 && !analysis.has_strong_draw && !analysis.is_top_or_overpair) {
                realization = street === "FLOP" ? 0.76 : 0.80;
              } else if (analysis.rank_class >= 8 && !analysis.has_strong_draw) {
                realization = street === "FLOP" ? 0.86 : 0.90;
              } else {
                realization = 0.95;
              }
            } else if (numOpponents >= 2) {
              if (analysis.rank_class >= 8 && !analysis.has_strong_draw && !analysis.is_top_or_overpair) {
                realization = street === "FLOP" ? 0.83 : 0.88;
              } else if (analysis.rank_class >= 8 && !analysis.has_strong_draw) {
                realization = street === "FLOP" ? 0.86 : 0.90;
              } else {
                realization = 0.96;
              }
            } else if (["SB", "BB", "UTG", "MP"].includes(pos) && analysis.rank_class >= 8 && !analysis.has_strong_draw && !analysis.is_top_or_overpair) {
              realization = 0.92;
            }
          } else if (street === "RIVER" && numOpponents >= 2 && analysis.rank_class >= 8 && !analysis.is_top_or_overpair) {
            realization = numOpponents >= 3 ? 0.86 : 0.92;
          }
          if (texture && (texture.scare_completed_flush || texture.scare_completed_straight) && analysis.rank_class >= 8 && !analysis.has_strong_draw && !analysis.is_top_or_overpair) {
            realization *= 0.94;
          }
          if (texture && analysis.rank_class >= 8 && !analysis.has_strong_draw && (texture.is_four_flush || (texture.is_monotone && texture.four_to_straight))) {
            realization *= (profile === "nit" || profile === "recreational") ? 0.85 : 0.92;
          }
        }
        let profileCallShift = 0.0;
        if (betToCall > 0) {
          if (profile === "nit") {
            const basePen = (street === "TURN" || street === "RIVER" || facingRaise) ? 0.08 : 0.05;
            profileCallShift = -basePen * conf;
          } else if (profile === "maniac") {
            if (analysis.rank_class <= 8 || (analysis.rank_class === 9 && numOpponents === 1)) {
              const baseBon = ((street === "TURN" || street === "RIVER") && !facing4Bet) ? 0.06 : 0.04;
              profileCallShift = baseBon * conf;
            }
          }
        }
        const effectiveEq = equity * realization + impliedBonus + profileCallShift;
        const edgePct = (equity - potOdds) * 100;

        const heroNormRanks = heroCards.map((c) => c[0].toUpperCase());
        const boardNormRanks = new Set(boardCards.map((c) => c[0].toUpperCase()));
        const heroRankIndices = heroNormRanks.map((r) => RANK_TO_IDX[r]);
        const hasAceHigh = heroRankIndices.includes(12);
        const heroHasOwnPair =
          heroNormRanks[0] === heroNormRanks[1] ||
          boardNormRanks.has(heroNormRanks[0]) ||
          boardNormRanks.has(heroNormRanks[1]);
        const isUnpairedAir = analysis.rank_class === 9 || (analysis.rank_class === 8 && !heroHasOwnPair);

        if (betToCall === 0) {
          if (profile === "recreational") {
            if (equity >= 0.65 && (!isUnpairedAir || analysis.draw_outs >= 12)) {
              action = "RAISE";
              suggestedSize = Math.round(basePot * 0.8 * 100) / 100;
              suggestedLabel = `${fmtNum(suggestedSize)} (80% del bote)`;
              line1 = `${street}: Tu mano (${handCat}) tiene ${(equity * 100).toFixed(1)}% de probabilidad de ganar contra ${numOpponents} rival(es).`;
              line2 = `Contra ${profName}, apuesta fuerte por valor (80% del bote) porque pagan con manos peores.`;
            } else if (equity >= 0.54 && ((analysis.rank_class <= 8 && !isUnpairedAir) || analysis.draw_outs >= 12)) {
              action = "RAISE";
              suggestedSize = Math.round(basePot * 0.65 * 100) / 100;
              suggestedLabel = `${fmtNum(suggestedSize)} (65% del bote)`;
              line1 = `${street}: Tu mano (${handCat}) alcanza ${(equity * 100).toFixed(1)}% de probabilidad de ganar sin apuesta previa.`;
              line2 = `Saca valor contra jugadores pagadores apostando 65% del bote.`;
            } else {
              action = "CHECK";
              line1 = `${street}: Tu mano (${handCat}) tiene ${(equity * 100).toFixed(1)}% de probabilidad de ganar.`;
              line2 = `Contra ${profName} los faroles no funcionan: pasa gratis (CHECK) y controla el bote.`;
            }
          } else if (profile === "nit") {
            const nitStabEq = lerp(0.54, 0.36, conf);
            if (equity >= 0.68 && !isUnpairedAir) {
              action = "RAISE";
              suggestedSize = Math.round(basePot * 0.60 * 100) / 100;
              suggestedLabel = `${fmtNum(suggestedSize)} (60% del bote)`;
              line1 = `${street}: Tu mano (${handCat}) domina con ${(equity * 100).toFixed(1)}% frente a ${profName}.`;
              line2 = `Apuesta 60% del bote para cobrar valor sin espantar a un rival muy cerrado.`;
            } else if ((equity >= 0.50 && !isUnpairedAir) || ((street === "FLOP" || street === "TURN") && numOpponents === 1 && (analysis.draw_outs >= 4 || equity >= nitStabEq))) {
              action = "RAISE";
              suggestedSize = Math.round(basePot * 0.45 * 100) / 100;
              suggestedLabel = `${fmtNum(suggestedSize)} (45% del bote — presión a Nit)`;
              line1 = `${street}: Nadie apostó contra ${profName} (${handCat}, ${(equity * 100).toFixed(1)}%).`;
              line2 = `Un jugador muy cerrado se tira demasiado cuando falla la mesa: apuesta 45% para llevarte el bote barato.`;
            } else {
              action = "CHECK";
              line1 = `${street}: Tu mano (${handCat}) tiene ${(equity * 100).toFixed(1)}% de probabilidad.`;
              line2 = `Pasa gratis (CHECK) y ahorra fichas sin forzar el bote contra ${profName}.`;
            }
          } else if (profile === "maniac") {
            if (equity >= 0.66 && !isUnpairedAir) {
              action = "RAISE";
              suggestedSize = Math.round(basePot * 0.78 * 100) / 100;
              suggestedLabel = `${fmtNum(suggestedSize)} (78% del bote — valor)`;
              line1 = `${street}: Tu mano (${handCat}) domina con ${(equity * 100).toFixed(1)}% contra ${profName}.`;
              line2 = `Apuesta fuerte 78%: un maníaco paga y resube con mucho menos.`;
            } else if (analysis.has_strong_draw && equity >= 0.45 && numOpponents === 1) {
              action = "RAISE";
              suggestedSize = Math.round(basePot * 0.55 * 100) / 100;
              suggestedLabel = `${fmtNum(suggestedSize)} (55% del bote)`;
              line1 = `${street}: Proyecto fuerte (${handCat}, ${(equity * 100).toFixed(1)}%) contra ${profName}.`;
              line2 = `Construye bote apostando 55% con alta probabilidad de mejorar.`;
            } else {
              action = "CHECK";
              line1 = `${street}: Tu mano (${handCat}) tiene ${(equity * 100).toFixed(1)}% frente a ${profName}.`;
              line2 = `Pasa gratis (CHECK) para controlar el bote y dejar que el maníaco farolee solo.`;
            }
          } else {
            if (equity >= 0.68 && !isUnpairedAir) {
              action = "RAISE";
              suggestedSize = Math.round(basePot * 0.7 * 100) / 100;
              suggestedLabel = `${fmtNum(suggestedSize)} (70% del bote)`;
              line1 = `${street}: Tu mano (${handCat}) domina con ${(equity * 100).toFixed(1)}% de probabilidad de ganar.`;
              line2 = `Construye bote por valor apostando 70% del bote.`;
            } else if (
              (equity >= 0.54 && analysis.is_top_or_overpair) ||
              (equity >= 0.62 && !isUnpairedAir) ||
              (analysis.has_strong_draw && equity >= 0.36 && numOpponents <= 2)
            ) {
              action = "RAISE";
              suggestedSize = Math.round(basePot * 0.55 * 100) / 100;
              suggestedLabel = `${fmtNum(suggestedSize)} (55% del bote)`;
              const motive = isUnpairedAir ? "semi-farol con proyecto" : "valor y protección";
              line1 = `${street}: Tu mano (${handCat}) suma ${(equity * 100).toFixed(1)}% de probabilidad en ${profName}.`;
              line2 = `Presiona por ${motive} apostando 55% del bote.`;
            } else {
              action = "CHECK";
              line1 = `${street}: Tu mano (${handCat}) tiene ${(equity * 100).toFixed(1)}% de probabilidad de ganar.`;
              line2 = `Sin apuesta rival (0%), controla el tamaño del bote pasando gratis (CHECK).`;
            }
          }
        } else {
          const singlePair4b = facing4Bet && analysis.rank_class >= 8 && potOdds >= (profile === "recreational" ? 0.25 : 0.35);
          const pureAirFold =
            isUnpairedAir &&
            !(profile === "maniac" && conf >= 0.70 && hasAceHigh && potOdds <= 0.30 && numOpponents === 1) &&
            (((street === "TURN" || street === "RIVER") && !analysis.has_strong_draw && !hasAceHigh && potOdds >= 0.16) ||
              ((street === "TURN" || street === "RIVER") && !analysis.has_strong_draw && hasAceHigh && potOdds >= 0.28 && equity < potOdds + 0.12) ||
              (street === "FLOP" && analysis.draw_outs < 4 && !hasAceHigh && numOpponents >= 2 && potOdds >= 0.16) ||
              (street === "FLOP" && analysis.draw_outs < 4 && !hasAceHigh && potOdds >= 0.22) ||
              (street === "FLOP" && analysis.draw_outs < 4 && hasAceHigh && potOdds >= 0.28 && equity < potOdds + 0.12));
          const nitAggFold =
            profile === "nit" &&
            conf >= 0.70 &&
            analysis.rank_class >= 8 &&
            !analysis.has_strong_draw &&
            ((facingRaise && potOdds >= 0.22 && equity < potOdds + 0.14) ||
              ((street === "TURN" || street === "RIVER") && potOdds >= 0.30 && !analysis.is_top_or_overpair && equity < potOdds + 0.10));

          if (effectiveEq < potOdds || singlePair4b || pureAirFold || nitAggFold) {
            action = "FOLD";
            const ctx = facing4Bet ? "Ante 4-Bet / All-in rival (rango monstruo)" : facingRaise ? "Ante resubida rival (rango fuerte)" : street;
            if (singlePair4b) {
              line1 = `${ctx}: Un 4-Bet / All-in en ${street} representa Doble pareja, Trío/Set o mejor (${handCat} suele ir dominada, pide ${(potOdds * 100).toFixed(1)}%).`;
              line2 = `Con una sola pareja ante fuerza extrema en ${street}, haz FOLD disciplinado y protege tu stack.`;
            } else if (nitAggFold) {
              line1 = `${ctx} contra ${profName}: Un jugador muy cerrado casi nunca apuesta/resube fuerte de farol en ${street}.`;
              line2 = `Pagarle manos monstruosas a un Nit es la fuga más cara del póker: haz FOLD disciplinado.`;
            } else if (pureAirFold) {
              line1 = `${ctx}: Solo llevas ${handCat} sin pareja ni proyecto frente a una apuesta real (pide ${(potOdds * 100).toFixed(1)}%).`;
              line2 = `Un rival que apuesta en ${street} rara vez tiene menos que pareja o proyecto: haz FOLD disciplinado.`;
            } else {
              line1 = `${ctx}: Tu probabilidad (${(equity * 100).toFixed(1)}%) no compensa el mínimo del bote (${(potOdds * 100).toFixed(1)}%, margen ${edgePct.toFixed(1)}%, ${handCat}).`;
              line2 = facing4Bet
                ? `Contra fuerza extrema en ${street}, igualar arriesga demasiado (EV ${evCall >= 0 ? "+" : ""}${evCall.toFixed(2)}): haz FOLD.`
                : `Igualar pierde fichas a largo plazo (EV ${evCall >= 0 ? "+" : ""}${evCall.toFixed(2)}): retírate (FOLD).`;
            }
          } else {
          let raiseRec, raiseStd;
          if (facing4Bet) {
            raiseRec = profile === "recreational" && equity >= 0.75 && analysis.rank_class <= 6;
            raiseStd = (profile === "standard" || profile === "nit" || profile === "maniac") && equity >= 0.72 && analysis.rank_class <= 6;
          } else if (facingRaise || histInfo.priorReraise) {
            raiseRec = profile === "recreational" && equity >= 0.74 && analysis.rank_class <= 7;
            raiseStd =
              (profile === "standard" && ((equity >= 0.72 && analysis.rank_class <= 7) || (street === "FLOP" && analysis.draw_outs >= 12 && equity >= 0.5))) ||
              (profile === "nit" && equity >= 0.78 && analysis.rank_class <= 6) ||
              (profile === "maniac" && equity >= 0.74 && analysis.rank_class <= 7);
          } else {
            raiseRec = profile === "recreational" && equity >= 0.72 && analysis.rank_class <= 8;
            raiseStd =
              (profile === "standard" && (equity >= 0.7 || (street === "FLOP" && analysis.draw_outs >= 12 && equity >= 0.45 && betToCall <= 0.6 * Math.max(pot, 0.01)))) ||
              (profile === "nit" && equity >= 0.76 && analysis.rank_class <= 7) ||
              (profile === "maniac" && equity >= 0.78 && analysis.rank_class <= 7);
          }

          if (raiseRec || raiseStd) {
            if (facing4Bet) {
              suggestedSize = Math.round(Math.max(betToCall * 2.2, (pot + betToCall) * 0.8) * 100) / 100;
              action = "RAISE";
              suggestedLabel = "All-in (valor máximo)";
              line1 = `Ante 4-Bet / All-in rival: Tu ${handCat} domina con ${(equity * 100).toFixed(1)}% incluso frente al rango más fuerte (pide ${(potOdds * 100).toFixed(1)}%).`;
              line2 = `Ve All-in por valor máximo (EV de igualar: ${evCall >= 0 ? "+" : ""}${evCall.toFixed(2)}).`;
            } else {
              const mult = facingRaise ? (raiseRec ? 2.6 : 2.5) : raiseRec ? 3.2 : 2.8;
              suggestedSize = Math.round(Math.max(betToCall * mult, (pot + betToCall) * (raiseRec ? 0.75 : 0.65)) * 100) / 100;
              action = "RAISE";
              suggestedLabel = facingRaise
                ? `${fmtNum(suggestedSize)} (${(suggestedSize / betToCall).toFixed(1)}x resubida)`
                : `${fmtNum(suggestedSize)} (${(suggestedSize / betToCall).toFixed(1)}x apuesta rival)`;
              const ctx = facingRaise ? "Ante resubida rival" : street;
              line1 = `${ctx}: Tu probabilidad (${(equity * 100).toFixed(1)}%) supera ampliamente el ${(potOdds * 100).toFixed(1)}% exigido (${handCat}).`;
              line2 = raiseRec
                ? `Aprovecha que paga de más subiendo a ${(suggestedSize / betToCall).toFixed(1)}x su apuesta por máximo valor.`
                : `Juega agresivo resubiendo a ${(suggestedSize / betToCall).toFixed(1)}x su apuesta (EV base de pagar: ${evCall >= 0 ? "+" : ""}${evCall.toFixed(2)}).`;
            }
          } else {
            action = "CALL";
            const impNote = impliedBonus > 0 && equity < potOdds ? ` (+${(impliedBonus * 100).toFixed(1)}% implícitas)` : "";
            const ctx = facing4Bet ? "Ante 4-Bet / All-in rival" : facingRaise ? "Ante resubida rival (rango fuerte)" : street;
            line1 = `${ctx}: Tu probabilidad (${(equity * 100).toFixed(1)}%${impNote}) cubre el ${(potOdds * 100).toFixed(1)}% del bote (${handCat}).`;
            line2 = facingRaise
              ? `Iguala (CALL) la resubida para controlar el bote sin inflarlo de más.`
              : `Iguala (CALL) para ver la siguiente carta con expectativa positiva.`;
          }
          }
        }
      }

      const postInfo = street !== "PREFLOP" ? analyzePostflopHand(heroCards, boardCards) : null;
      const hRanks = heroCards.map((c) => normalizeCard(c)[0]);
      const bRankSet = new Set(boardCards.map((c) => normalizeCard(c)[0]));
      const hOwnPair = hRanks[0] === hRanks[1] || bRankSet.has(hRanks[0]) || bRankSet.has(hRanks[1]);
      const isAirForTL = postInfo ? (postInfo.rank_class === 9 || (postInfo.rank_class === 8 && !hOwnPair)) : false;
      const basePotPost = Math.max(pot, bigBlind);

      if (street !== "PREFLOP" && betToCall <= 0 && postInfo) {
        if (numOpponents >= 3 && action === "RAISE") {
          if ((isAirForTL && postInfo.draw_outs < 12) || (!isAirForTL && !postInfo.is_top_or_overpair && equity < 0.44 && postInfo.draw_outs < 12)) {
            action = "CHECK"; suggestedSize = null; suggestedLabel = null;
            line2 = `Con ${numOpponents} rivales activos los faroles y parejas flojas pierden dinero: pasa gratis (CHECK).`;
          }
        } else if (numOpponents === 2 && action === "RAISE") {
          if ((isAirForTL && postInfo.draw_outs < 9) || (!isAirForTL && !postInfo.is_top_or_overpair && equity < 0.48 && postInfo.draw_outs < 9)) {
            action = "CHECK"; suggestedSize = null; suggestedLabel = null;
            line2 = "En bote de 3 jugadores evita presionar sin pareja fuerte ni proyecto sólido: pasa gratis (CHECK).";
          }
        }
        if (
          action === "RAISE" &&
          (street === "TURN" || street === "RIVER") &&
          texture && (texture.scare_completed_flush || texture.scare_completed_straight) &&
          postInfo.rank_class === 8 && !postInfo.is_top_or_overpair && !postInfo.has_strong_draw &&
          equity < 0.56
        ) {
          action = "CHECK"; suggestedSize = null; suggestedLabel = null;
          line2 = `${texture.scare_arrival || "Se completó proyecto en mesa"}: con pareja media pasa gratis (CHECK).`;
        }
        if (
          action === "RAISE" && suggestedSize != null && !isAirForTL &&
          postInfo.is_top_or_overpair &&
          postInfo.rank_class >= 6 && postInfo.rank_class <= 8 &&
          texture && texture.wetness >= 0.48 &&
          !texture.is_monotone && !texture.four_to_straight &&
          profile !== "maniac" && profile !== "nit" &&
          (street === "FLOP" || numOpponents >= 2)
        ) {
          const curF = suggestedSize / basePotPost;
          const boost = (texture.wetness >= 0.58 ? 0.12 : 0.08) + (numOpponents >= 2 ? 0.04 : 0);
          const capF = profile === "recreational" ? (numOpponents >= 2 ? 0.95 : 0.80) : 0.75;
          const targetF = Math.min(capF, curF + boost);
          if (targetF > curF + 0.03) {
            suggestedSize = Math.round(basePotPost * targetF * 100) / 100;
            const pLbl = Math.round(targetF * 100);
            suggestedLabel = `${fmtNum(suggestedSize)} (${pLbl}% del bote — protección)`;
            line2 = `${texture.label_es}: apuesta fuerte (${pLbl}% del bote) para cobrar caro a los proyectos.`;
          }
        }
      }

      const threeLayer = computeThreeLayerDecision({
        street,
        pot,
        betToCall,
        bigBlind,
        equity,
        potOdds,
        rankClass: postInfo ? postInfo.rank_class : 9,
        isUnpairedAir: isAirForTL,
        hasStrongDraw: postInfo ? postInfo.has_strong_draw : false,
        drawOuts: postInfo ? postInfo.draw_outs : 0,
        isTopOrOverpair: postInfo ? postInfo.is_top_or_overpair : false,
        raiseLevel,
        heroCards,
        boardCards,
        baseAction: action,
        baseSize: suggestedSize,
        baseSizeLabel: suggestedLabel,
        profile,
        bayesianPool,
      });

      if (bayesianPool && threeLayer.layer3_exploit.armed) {
        const l3 = threeLayer.layer3_exploit;
        const allowL3 = !(numOpponents >= 2 && betToCall <= 0 && l3.action === "RAISE" && isAirForTL && postInfo && postInfo.draw_outs < 9);
        if (allowL3 && (l3.action !== action || (l3.size != null && l3.size !== suggestedSize))) {
          action = l3.action;
          suggestedSize = l3.size;
          suggestedLabel = l3.size_label;
          line2 = l3.reason_es;
        }
      }

      let subgameInfo = null;
      const heroIsIp = pos === "BTN" || pos === "CO";
      if (useSubgameSolver && numOpponents === 1 && street === "TURN" && postInfo && texture) {
        subgameInfo = solveTurnDepthLimitedLightJs({
          heroCards, boardCards, pot: basePotPost, betToCall, effectiveStack: stackChips,
          equity, rankClass: postInfo.rank_class, isUnpairedAir: isAirForTL,
          drawOuts: postInfo.draw_outs, profile, conf, texture,
        });
        if (betToCall <= 0 && subgameInfo.best_size) {
          const bt = subgameInfo.best_size;
          const bBon = Number((subgameInfo.blockers || {}).bluff_bonus || 0);
          if (action === "RAISE" && !isAirForTL && bt.ev_gain_usd > 0.02 * basePotPost) {
            suggestedSize = bt.bet_size_usd;
            suggestedLabel = bt.label === "All-in" ? `All-in (${fmtNum(suggestedSize)} — máximo EV)` : `${fmtNum(suggestedSize)} (${Math.round(bt.bet_frac_pot * 100)}% del bote — máximo EV)`;
            line2 = `Sub-solver Turn: apostar ${fmtNum(suggestedSize)} (${bt.label}) maximiza ganancia (+$${bt.ev_gain_usd.toFixed(2)}).`;
          } else if (
            action === "CHECK" && (profile === "standard" || profile === "nit") && isAirForTL &&
            ((postInfo.draw_outs >= 4 && bBon >= 0.02) || (profile === "nit" && conf >= 0.70 && bBon >= 0.035)) &&
            bt.ev_gain_usd >= 0.07 * basePotPost
          ) {
            action = "RAISE";
            suggestedSize = bt.bet_size_usd;
            suggestedLabel = `${fmtNum(suggestedSize)} (${Math.round(bt.bet_frac_pot * 100)}% bote — presión bloqueador)`;
            line2 = `Bloqueas manos fuertes del rival: presión rentable en Turn (+$${bt.ev_gain_usd.toFixed(2)}).`;
          }
        }
      } else if (useSubgameSolver && numOpponents === 1 && street === "RIVER" && postInfo) {
        subgameInfo = solveRiverLightSubgameJs({
          heroCards, boardCards, pot: betToCall > 0 ? pot : basePotPost, betToCall,
          effectiveStack: stackChips, heroIsIp, villainRange: typeof effectiveVillainRange === "string" ? effectiveVillainRange : null,
          profile, conf,
        });
        const blkObj = subgameInfo.blockers || {};
        const bBon = Number(blkObj.bluff_bonus || 0);
        const cBon = Number(blkObj.call_bonus || 0);
        if (betToCall <= 0 && subgameInfo.best_size) {
          let br = subgameInfo.best_size;
          if (
            profile === "recreational" && action === "RAISE" && !isAirForTL && equity >= 0.65 &&
            texture && !texture.is_four_flush && !texture.four_to_straight
          ) {
            const fatRows = (subgameInfo.size_comparison || []).filter((r) => r.bet_frac_pot >= 0.65 && r.ev_gain_usd > 0.01 * basePotPost && r.bet_freq >= 0.25);
            if (fatRows.length) br = fatRows[0];
          }
          if (action === "RAISE" && !isAirForTL) {
            if (br.ev_gain_usd < -0.05 * basePotPost && equity < 0.58 && profile !== "recreational") {
              action = "CHECK"; suggestedSize = null; suggestedLabel = null;
              line2 = "Solver River CFR+: apuesta media poco rentable cuando te pagan; pasa gratis (CHECK).";
            } else if (
              br.ev_gain_usd > 0.01 * basePotPost && br.bet_freq >= 0.30 &&
              !(profile === "recreational" && equity >= 0.65 && br.bet_frac_pot < 0.65 && texture && !texture.is_four_flush && !texture.four_to_straight)
            ) {
              suggestedSize = br.bet_size_usd;
              suggestedLabel = br.label === "All-in" ? `All-in (${fmtNum(suggestedSize)} — máximo EV)` : `${fmtNum(suggestedSize)} (${Math.round(br.bet_frac_pot * 100)}% del bote — máximo EV)`;
              line2 = `Solver River CFR+: tamaño óptimo ${fmtNum(suggestedSize)} (${br.label}, +$${br.ev_gain_usd.toFixed(2)} vs pasar).`;
            }
          } else if (
            action === "CHECK" && isAirForTL && (profile === "standard" || profile === "nit") && equity < 0.38 &&
            (bBon >= 0.035 || (profile === "nit" && conf >= 0.70 && bBon >= 0.02)) &&
            br.ev_gain_usd >= 0.05 * basePotPost && br.bet_freq >= 0.40
          ) {
            action = "RAISE";
            suggestedSize = br.bet_size_usd;
            suggestedLabel = br.label === "All-in" ? `All-in (${fmtNum(suggestedSize)} — farol bloqueador)` : `${fmtNum(suggestedSize)} (${Math.round(br.bet_frac_pot * 100)}% bote — farol bloqueador)`;
            line2 = `${blkObj.summary_es || "Bloqueas jugada máxima"}: farol rentable en River (+$${br.ev_gain_usd.toFixed(2)}).`;
          }
        } else if (betToCall > 0 && !facing4Bet) {
          const cFreq = Number(subgameInfo.call_freq || 0);
          const cEv = Number(subgameInfo.call_ev_usd || 0);
          if (
            action === "FOLD" && !isAirForTL && (profile === "standard" || profile === "maniac") &&
            equity >= potOdds - 0.045 && cBon >= 0.025 && cFreq >= 0.55 && cEv > 0.03 * basePotPost
          ) {
            action = "CALL"; suggestedSize = null; suggestedLabel = null;
            line2 = `Solver River CFR+: tus cartas bloquean su valor y pagar gana +$${cEv.toFixed(2)}.`;
          } else if (
            action === "CALL" && (profile === "nit" || profile === "recreational") && conf >= 0.70 &&
            postInfo.rank_class >= 8 && texture && (texture.is_monotone || texture.four_to_straight) &&
            cFreq <= 0.18 && cEv < -0.05 * Math.max(bigBlind, pot - betToCall)
          ) {
            action = "FOLD"; suggestedSize = null; suggestedLabel = null;
            line2 = `Solver River CFR+: en mesa peligrosa este rival rara vez farolea fuerte (EV $${cEv.toFixed(2)}); haz FOLD.`;
          }
        }
      }

      const spr = Math.round((stackChips / Math.max(pot, bigBlind)) * 100) / 100;
      if (
        street !== "PREFLOP" &&
        effStackBb <= 25 &&
        spr <= 2.2 &&
        betToCall > 0 &&
        action === "CALL" &&
        postInfo &&
        ((postInfo.draw_outs >= 12 && (street === "FLOP" || street === "TURN")) || (postInfo.is_top_or_overpair && equity >= 0.58))
      ) {
        action = "RAISE";
        suggestedSize = Math.round(stackChips * 100) / 100;
        suggestedLabel = `All-in (SPR ${spr.toFixed(1)} — compromete caja)`;
        line2 = `Con SPR bajo (${spr.toFixed(1)}, ${Math.round(effStackBb)} BB restantes) y ${Math.round(equity * 100)}% de equity, ve All-in.`;
      }
      if (betToCall > 0 && betToCall >= stackChips - 1e-6 && action === "RAISE") {
        action = "CALL";
        suggestedSize = null;
        suggestedLabel = "All-in (igualar resto de tu caja)";
      }
      if (action === "RAISE" && suggestedSize != null && suggestedSize >= stackChips * 0.86) {
        suggestedSize = Math.round(stackChips * 100) / 100;
        suggestedLabel = `All-in (${fmtNum(suggestedSize)} — ${Math.round(effStackBb)} BB)`;
      }
      if (street !== "PREFLOP" && betToCall <= 0 && action === "FOLD") {
        action = "CHECK";
        suggestedSize = null;
        suggestedLabel = null;
      }

      const outsDetail = street !== "PREFLOP" ? explainExactOuts(heroCards, boardCards) : null;
      const nextPlan = street !== "PREFLOP" && postInfo ? buildNextStreetPlanJs({
        heroCards, boardCards, action, rankClass: postInfo.rank_class,
        isUnpairedAir: isAirForTL, hasStrongDraw: postInfo.has_strong_draw,
        drawOuts: postInfo.draw_outs, equity, outsDetail,
      }) : null;
      if (profile !== "standard" && conf < 0.99) {
        line2 = `${line2} (Confianza ${Math.round(conf * 100)}%: ajuste moderado).`;
      }
      const explanation = `${line1}\n${line2}`;
      const audit = auditVerdict({
        street,
        action,
        suggested_size: suggestedSize,
        pot,
        bet_to_call: betToCall,
        equity,
        pot_odds: potOdds,
        stack_bb: effStackBb,
        big_blind: bigBlind,
      });

      const buttonOrder = buildButtonOrder({
        street,
        action,
        suggestedSize,
        suggestedLabel,
        pot,
        betToCall,
        bigBlind,
        isRfi: pfIsRfi,
        isVs3Bet: pfIsVs3Bet,
      });
      const planB =
        street === "PREFLOP"
          ? buildPreflopPlanB({
              action,
              suggestedLabel,
              canonical,
              pos,
              profile,
              lowConf,
              stackBb,
              isRfi: pfIsRfi,
              isVs3Bet: pfIsVs3Bet,
              isVs5Bet: pfIsVs5Bet,
            })
          : buildPostflopPlanB({
              street,
              action,
              suggestedLabel,
              analysis: postInfo,
              isUnpairedAir: isAirForTL,
              equity,
              profile,
              conf,
              raiseLevel,
            });

      return {
        action,
        action_es: ACTION_LABELS_ES[action],
        suggested_size: suggestedSize,
        suggested_size_label: suggestedLabel,
        explanation,
        street,
        canonical_hand: canonical,
        canonical_hand_es: canonicalEs,
        hand_category: handCat,
        hand_strength: handStrength,
        equity,
        win_rate: eqRes.win_rate,
        tie_rate: eqRes.tie_rate,
        pot_odds: potOdds,
        implied_odds_bonus: impliedBonus,
        ev_call: evCall,
        position: pos,
        position_es: posEs,
        table_profile: profile,
        table_size: tSize,
        num_opponents: numOpponents,
        memory_summary: histInfo.summary,
        three_layer: threeLayer,
        stack_bb: Math.round(stackBb * 10) / 10,
        spr,
        outs_detail: outsDetail,
        audit,
        read_confidence: Math.round(conf * 100) / 100,
        button_order: buttonOrder,
        plan_b: planB,
        remaining_stack_bb: Math.round(effStackBb * 10) / 10,
        board_texture: texture,
        next_street_plan: nextPlan,
        subgame_solver: subgameInfo,
        elapsed_ms: Math.round((performance.now() - t0) * 10) / 10,
      };
    }

    return { advise };
  }

  // --- Client-Side Offline GGPoker / PokerCraft .txt Analyzer & Contrast Engine ---
  const _HAND_HEADER_RE = /^Poker Hand #([^:]+):\s+Hold'em No Limit\s+\(\$([\d.]+)\/\$([\d.]+)(?:\(\$([\d.]+)\))?\)\s*-\s*(.+)$/;
  const _TABLE_RE = /^Table '([^']+)'\s+(\d+)-max\s+Seat #(\d+) is the button/;
  const _SEAT_RE = /^Seat (\d+):\s+(.+?)\s+\(\$([\d.]+) in chips\)/;
  const _DEALT_HERO_RE = /^Dealt to Hero \[(\S+)\s+(\S+)\]/;
  const _POST_RE = /^(.+?): posts (?:the )?(ante|missed blind|small blind|big blind|straddle|small & big blinds) \$([\d.]+)/;
  const _ACTION_RE = /^(.+?): (folds|checks|calls|bets|raises)(?: \$([\d.]+))?(?: to \$([\d.]+))?/;
  const _UNCALLED_RE = /^Uncalled bet \(\$([\d.]+)\) returned to (.+)$/;
  const _COLLECTED_RE = /^(.+?) collected \$([\d.]+) from (?:[\w-]+ )*pot/;
  const _CASHOUT_PAY_RE = /^(.+?): Pays Cashout Risk \(\$([\d.]+)\)/;
  const _CASHOUT_RCV_RE = /^(.+?): Receives Cashout \(\$([\d.]+)\)/;
  const _TIMEBANK_RCV_RE = /^Seat \d+:\s+(.+?)(?:\s+\([^)]*\))?\s+received \(\$([\d.]+)\) from time bank card/;
  const _TIMEBANK_BUY_RE = /^Seat \d+:\s+(.+?)(?:\s+\([^)]*\))?\s+bought time bank card \(\$([\d.]+)\)/;
  const _SUMMARY_POT_RE = /^Total pot \$([\d.]+)\s*\|\s*Rake \$([\d.]+)(?:\s*\|\s*Jackpot \$([\d.]+))?/;

  function normCardText(raw) {
    let s = String(raw || "").trim();
    if (s.startsWith("10") && s.length === 3) s = "T" + s[2];
    if (s.length !== 2) return null;
    const r = s[0].toUpperCase();
    const su = s[1].toLowerCase();
    if (RANK_TO_IDX[r] === undefined || SUIT_TO_IDX[su] === undefined) return null;
    return r + su;
  }

  function splitRawHands(rawTexts) {
    const blocks = [];
    const list = Array.isArray(rawTexts) ? rawTexts : [String(rawTexts || "")];
    for (const raw of list) {
      const cleaned = String(raw || "").replace(/^\uFEFF/, "");
      const parts = cleaned.split(/\r?\n\s*\r?\n+/);
      for (const part of parts) {
        const st = part.trim();
        if (st.startsWith("Poker Hand #")) blocks.push(st);
      }
    }
    return blocks;
  }

  function assignPositions(seatsSorted, btnSeat) {
    if (!seatsSorted.length) return {};
    const nums = seatsSorted.map((x) => x[0]);
    let btnIdx = nums.indexOf(btnSeat);
    if (btnIdx === -1) {
      btnIdx = nums.length - 1;
      for (let i = nums.length - 1; i >= 0; i--) {
        if (nums[i] <= btnSeat) { btnIdx = i; break; }
      }
    }
    const ordered = seatsSorted.slice(btnIdx).concat(seatsSorted.slice(0, btnIdx));
    const n = ordered.length;
    let labels;
    if (n === 2) labels = ["BTN", "BB"];
    else if (n === 3) labels = ["BTN", "SB", "BB"];
    else if (n === 4) labels = ["BTN", "SB", "BB", "CO"];
    else if (n === 5) labels = ["BTN", "SB", "BB", "UTG", "CO"];
    else if (n === 6) labels = ["BTN", "SB", "BB", "UTG", "MP", "CO"];
    else if (n === 7) labels = ["BTN", "SB", "BB", "UTG", "UTG", "MP", "CO"];
    else if (n === 8) labels = ["BTN", "SB", "BB", "UTG", "UTG", "MP", "MP", "CO"];
    else {
      labels = ["BTN", "SB", "BB"];
      for (let k = 0; k < Math.max(1, n - 6); k++) labels.push("UTG");
      labels.push("MP", "MP", "CO");
      labels = labels.slice(0, n);
    }
    const map = {};
    for (let i = 0; i < ordered.length; i++) map[ordered[i][1]] = labels[i];
    return map;
  }

  function extractPoolStats(blocks) {
    let heroHands = 0, heroVpip = 0, heroPfr = 0, hero3bOpp = 0, hero3b = 0;
    let rivalHands = 0, rivalVpip = 0, rivalPfr = 0;
    for (const block of blocks) {
      const lines = block.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
      const players = [];
      let inPf = false;
      const vpipSet = new Set();
      const pfrSet = new Set();
      let raisesSeen = 0;
      let heroSawOpen = false;
      let heroDid3b = false;

      for (const ln of lines) {
        const sm = _SEAT_RE.exec(ln);
        if (sm) { players.push(sm[2]); continue; }
        if (ln.startsWith("*** HOLE CARDS ***")) { inPf = true; continue; }
        if (ln.startsWith("*** ") && inPf) break;
        if (!inPf) continue;
        const am = _ACTION_RE.exec(ln);
        if (!am) continue;
        const pl = am[1], verb = am[2];
        if (pl === "Hero" && raisesSeen === 1 && !heroSawOpen) {
          heroSawOpen = true;
          if (verb === "raises") heroDid3b = true;
        }
        if (verb === "calls" || verb === "raises" || verb === "bets") vpipSet.add(pl);
        if (verb === "raises") { pfrSet.add(pl); raisesSeen++; }
      }
      for (const p of players) {
        if (p === "Hero") {
          heroHands++;
          if (vpipSet.has(p)) heroVpip++;
          if (pfrSet.has(p)) heroPfr++;
        } else {
          rivalHands++;
          if (vpipSet.has(p)) rivalVpip++;
          if (pfrSet.has(p)) rivalPfr++;
        }
      }
      if (heroSawOpen) {
        hero3bOpp++;
        if (heroDid3b) hero3b++;
      }
    }
    const rVpipPct = rivalHands ? (rivalVpip / rivalHands) * 100 : 0;
    const rPfrPct = rivalHands ? (rivalPfr / rivalHands) * 100 : 0;
    const hVpipPct = heroHands ? (heroVpip / heroHands) * 100 : 0;
    const hPfrPct = heroHands ? (heroPfr / heroHands) * 100 : 0;
    const h3bPct = hero3bOpp ? (hero3b / hero3bOpp) * 100 : 0;
    const detected =
      ((rVpipPct >= 36 && (rVpipPct - rPfrPct) >= 12) || (rVpipPct >= 30 && (rVpipPct - rPfrPct) >= 16))
        ? "recreational"
        : "standard";
    return {
      hero_hands: heroHands,
      hero_vpip_pct: Math.round(hVpipPct * 10) / 10,
      hero_pfr_pct: Math.round(hPfrPct * 10) / 10,
      hero_3bet_pct: Math.round(h3bPct * 10) / 10,
      rival_samples: rivalHands,
      rival_vpip_pct: Math.round(rVpipPct * 10) / 10,
      rival_pfr_pct: Math.round(rPfrPct * 10) / 10,
      detected_profile: detected,
      detected_profile_label:
        detected === "recreational"
          ? "Recreativa / Pagadora (Calling Station)"
          : "Estándar (Regular / TAG)",
    };
  }

  function evaluateDeviationJs(p) {
    if (p.heroAction === p.recAction) {
      if (p.heroAction === "RAISE" && p.heroAmount != null && p.recSize != null && p.recSize > 0) {
        const ratio = p.heroAmount / p.recSize;
        if (p.street !== "PREFLOP" && p.betToCall === 0 && p.pot > 0 && p.heroAmount <= 0.18 * p.pot) {
          const pct = Math.round((p.heroAmount / p.pot) * 100);
          return ["sizing", 2.5, `Mini-apuesta muy pequeña (${pct}% del bote): regala precio barato; mejor ~$${p.recSize.toFixed(2)}.`];
        }
        if (ratio < 0.55) {
          return ["sizing", 2.0, `Subida demasiado corta ($${p.heroAmount.toFixed(2)} vs sugerido $${p.recSize.toFixed(2)}).`];
        }
        if (ratio > 2.2 && p.heroAmount > p.bb * 6) {
          return ["sizing", 1.5, `Apuesta muy grande ($${p.heroAmount.toFixed(2)} vs sugerido $${p.recSize.toFixed(2)}).`];
        }
      }
      return ["ok", 0, "Coincide con la estrategia recomendada."];
    }
    if (p.street === "PREFLOP" && p.heroAction === "CHECK" && p.betToCall === 0 && p.recAction === "FOLD") {
      return ["ok", 0, "Opción gratis en ciega publicada: pasar es correcto."];
    }
    if (p.heroAction === "CALL" && p.recAction === "FOLD") {
      if (p.street === "PREFLOP") {
        if (p.pfScen === "rfi") {
          return ["leak", 3.2, `Entraste pagando la ciega ($${p.betToCall.toFixed(2)}) con mano floja: mejor subir o retirarse.`];
        }
        return ["leak", 3.5 + (p.betToCall / Math.max(p.bb, 0.01)) * 0.4, `Pago preflop fuera de rango ($${p.betToCall.toFixed(2)}).`];
      }
      const lossBb = Math.abs(Math.min(0, p.evCall)) / Math.max(p.bb, 0.01);
      return ["leak", 4.0 + lossBb, `Pago perdedor (${Math.round(p.equity * 100)}% prob. vs ${Math.round(p.potOdds * 100)}% mínimo).`];
    }
    if (p.heroAction === "RAISE" && p.recAction === "FOLD") {
      const amt = p.heroAmount || p.betToCall;
      return ["leak", 4.5 + (amt / Math.max(p.bb, 0.01)) * 0.35, `Subida con mano fuera de rango (${Math.round(p.equity * 100)}% prob.): convenía retirarse.`];
    }
    if (p.heroAction === "FOLD" && (p.recAction === "RAISE" || p.recAction === "CALL")) {
      const edge = Math.max(0, p.equity - p.potOdds) * 100;
      const sev = p.recAction === "RAISE" ? 3.2 : 2.6;
      const st = (edge >= 10 || (p.street === "PREFLOP" && p.recAction === "RAISE")) ? "leak" : "minor";
      return [st, sev + edge * 0.05, `Te retiraste con mano buena: daba para ${p.recAction} (${Math.round(p.equity * 100)}% vs ${Math.round(p.potOdds * 100)}% mínimo).`];
    }
    if (p.heroAction === "CHECK" && p.recAction === "RAISE") {
      return ["minor", 1.8 + Math.max(0, p.equity - 0.55) * 4.0, `Valor perdido: pasaste con ${Math.round(p.equity * 100)}% de ganar; convenía apostar ~$${(p.recSize || 0).toFixed(2)}.`];
    }
    if (p.heroAction === "RAISE" && p.recAction === "CHECK") {
      return ["minor", 2.2, `Apuesta innecesaria (${Math.round(p.equity * 100)}% prob.): mejor pasar para controlar el bote.`];
    }
    if (p.heroAction === "CALL" && p.recAction === "RAISE") {
      return ["minor", 1.8, `Juego pasivo: solo igualaste con ${Math.round(p.equity * 100)}% de ganar; convenía subir a ~$${(p.recSize || 0).toFixed(2)}.`];
    }
    if (p.heroAction === "RAISE" && p.recAction === "CALL") {
      return ["minor", 2.0, `Resubida arriesgada (${Math.round(p.equity * 100)}% prob.): mejor solo igualar.`];
    }
    return ["minor", 1.5, `Jugaste ${p.heroAction} frente a la recomendación ${p.recAction}.`];
  }

  function buildMobilePatternCards(decisions, poolStats) {
    const cards = [];
    const plural = (n) => (n === 1 ? "1 vez" : `${n} veces`);
    const badCallsPf = decisions.filter((d) => d.status === "leak" && d.street === "PREFLOP" && d.hero_action === "CALL");
    const badCallsPost = decisions.filter((d) => d.status === "leak" && d.street !== "PREFLOP" && d.hero_action === "CALL");
    const badRaises = decisions.filter((d) => d.status === "leak" && d.hero_action === "RAISE");
    const miniBets = decisions.filter((d) => d.status === "sizing" && d.note.includes("Mini-apuesta"));
    const tightFolds = decisions.filter((d) => d.hero_action === "FOLD" && (d.recommended_action === "RAISE" || d.recommended_action === "CALL"));
    const missedVal = decisions.filter((d) => d.hero_action === "CHECK" && d.recommended_action === "RAISE");

    if (badCallsPf.length) {
      cards.push({
        level: "high",
        badge: "Prioridad alta",
        title: "Entraste pagando con manos flojas antes del flop",
        count_label: plural(badCallsPf.length),
        tip: "Si tu mano no sirve para subir primero, retírate y ahorra esas fichas.",
      });
    }
    if (badCallsPost.length) {
      cards.push({
        level: "high",
        badge: "Prioridad alta",
        title: "Pagaste apuestas demasiado caras para tu probabilidad",
        count_label: plural(badCallsPost.length),
        tip: "Si tu % de ganar es menor al mínimo que pide el bote (sin proyecto fuerte), retírate.",
      });
    }
    if (badRaises.length) {
      cards.push({
        level: "high",
        badge: "Prioridad alta",
        title: "Subiste con manos débiles para tu posición",
        count_label: plural(badRaises.length),
        tip: "En primeros asientos juega solo cartas fuertes; guarda manos medias para el Botón.",
      });
    }
    if (miniBets.length) {
      cards.push({
        level: "warn",
        badge: "Tamaño",
        title: "Apostaste demasiado poquito tras el flop",
        count_label: plural(miniBets.length),
        tip: "Por valor apuesta entre ½ y ¾ del bote para cobrar bien y proteger tu mano.",
      });
    }
    if (tightFolds.length) {
      cards.push({
        level: "medium",
        badge: "Oportunidad",
        title: "Te retiraste con manos buenas o baratas",
        count_label: plural(tightFolds.length),
        tip: "Compara tu % de ganar contra el mínimo del bote antes de retirarte.",
      });
    }
    if (missedVal.length) {
      cards.push({
        level: "medium",
        badge: "Oportunidad",
        title: "Dejaste de cobrar llevando buena mano",
        count_label: plural(missedVal.length),
        tip: "Si nadie apostó y tienes ventaja clara (>55%), apuesta ½–¾ del bote.",
      });
    }
    cards.push({
      level: "info",
      badge: "Tipo de mesa",
      title: poolStats.detected_profile === "recreational"
        ? "Tus rivales pagan de más (Perfil Pagador)"
        : "Tus mesas son ordenadas (Perfil Normal)",
      count_label: `Entran ${poolStats.rival_vpip_pct}%`,
      tip: poolStats.detected_profile === "recreational"
        ? "Evita faroles y apuesta grande (70–80%) cuando lleves mano hecha."
        : "Mantén disciplina selectiva y respeta las resubidas fuertes.",
    });
    return cards;
  }

  function analyzeHandHistories(rawTexts, options = {}) {
    const blocks = splitRawHands(rawTexts);
    if (!blocks.length) {
      throw new Error("No se encontraron manos válidas de GGPoker / PokerCraft en los archivos .txt.");
    }
    const adv = options.advisor || createAdvisor(global.PREFLOP_RANGES);
    const iterations = options.iterations || 450;
    const poolStats = extractPoolStats(blocks);
    const reqProf = String(options.tableProfile || "auto").toLowerCase();
    const activeProfile = reqProf === "auto" ? poolStats.detected_profile : normalizeProfile(reqProf);

    const hands = [];
    const allDecisions = [];
    const rivalEvents = [];
    let totalNetUsd = 0, totalNetBb = 0;
    let totalRake = 0, totalJp = 0, totalCashout = 0;
    const rawCounts = {
      vpip: { k: 0, n: 0 },
      pfr: { k: 0, n: 0 },
      fold_to_3bet: { k: 0, n: 0 },
      fold_to_flop_cbet: { k: 0, n: 0 },
      fold_to_turn_bet: { k: 0, n: 0 },
      fold_to_river_bet: { k: 0, n: 0 },
      postflop_agg: { k: 0, n: 0 },
      wtsd: { k: 0, n: 0 },
    };

    for (let bIdx = 0; bIdx < blocks.length; bIdx++) {
      const lines = blocks[bIdx].split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
      if (!lines.length) continue;
      const hm = _HAND_HEADER_RE.exec(lines[0]);
      if (!hm) continue;

      const handId = hm[1].trim();
      const sb = parseFloat(hm[2]);
      const bb = parseFloat(hm[3]);
      const anteHdr = hm[4];
      const stakes = `$${sb}/$${bb}` + (anteHdr ? ` ($${anteHdr})` : "");
      const timestamp = hm[5].trim();

      let tableName = "";
      let tableSize = "6-max";
      let btnSeat = 1;
      const seats = [];
      let heroStartStack = 100 * bb;

      for (let i = 1; i < lines.length; i++) {
        const ln = lines[i];
        const tm = _TABLE_RE.exec(ln);
        if (tm) {
          tableName = tm[1];
          tableSize = parseInt(tm[2], 10) >= 7 ? "9-max" : "6-max";
          btnSeat = parseInt(tm[3], 10);
          continue;
        }
        const sm = _SEAT_RE.exec(ln);
        if (sm) {
          const pl = sm[2];
          seats.push([parseInt(sm[1], 10), pl]);
          if (pl === "Hero") heroStartStack = parseFloat(sm[3]);
          continue;
        }
        if (ln.startsWith("*** HOLE CARDS ***")) break;
      }

      seats.sort((a, b) => a[0] - b[0]);
      const posMap = assignPositions(seats, btnSeat);
      if (!posMap.Hero) continue;
      const heroPos = posMap.Hero;

      let heroCards = [];
      let boardCards = [];
      const activePlayers = new Set(seats.map((x) => x[1]));
      let street = "PREFLOP";
      let pot = 0;
      let streetContrib = {};
      for (const [, p] of seats) streetContrib[p] = 0;
      let currentMaxBet = 0;
      let heroInvested = 0, heroCollected = 0;
      let sawFlop = false;
      let handRake = 0, handJp = 0, heroCashoutFee = 0, heroWonPot = false;

      let pfRaisesCount = 0;
      let heroActedAggThisStreet = false;
      const priorHistory = [];
      const streetEvents = { PREFLOP: null, FLOP: null, TURN: null, RIVER: null };
      const handDecisions = [];
      const pfVpip = new Set();
      const pfPfr = new Set();

      const pfFaced3b = new Set();
      let flopRivals = new Set();
      let reachedShowdown = false;
      const firstBetSeen = { FLOP: false, TURN: false, RIVER: false };
      const facedFirstBet = { FLOP: new Set(), TURN: new Set(), RIVER: new Set() };
      let inSummary = false;

      for (let i = 1; i < lines.length; i++) {
        const ln = lines[i];
        if (
          ln.startsWith("*** SUMMARY ***") ||
          ln.startsWith("*** SHOWDOWN ***") ||
          ln.startsWith("*** FIRST SHOWDOWN ***") ||
          ln.startsWith("*** SECOND SHOWDOWN ***")
        ) {
          if (ln.includes("SHOWDOWN") && activePlayers.size >= 2) reachedShowdown = true;
          inSummary = true;
          continue;
        }
        if (inSummary) {
          const spm = _SUMMARY_POT_RE.exec(ln);
          if (spm) {
            handRake = parseFloat(spm[2]);
            handJp = spm[3] ? parseFloat(spm[3]) : 0;
            continue;
          }
          const cm = _COLLECTED_RE.exec(ln);
          if (cm && cm[1] === "Hero") { heroCollected += parseFloat(cm[2]); heroWonPot = true; continue; }
          const cp = _CASHOUT_PAY_RE.exec(ln);
          if (cp && cp[1] === "Hero") { const f = parseFloat(cp[2]); heroInvested += f; heroCashoutFee += f; continue; }
          const cr = _CASHOUT_RCV_RE.exec(ln);
          if (cr && cr[1] === "Hero") { heroCollected += parseFloat(cr[2]); continue; }
          const tbr = _TIMEBANK_RCV_RE.exec(ln);
          if (tbr && tbr[1] === "Hero") { heroCollected += parseFloat(tbr[2]); continue; }
          const tbb = _TIMEBANK_BUY_RE.exec(ln);
          if (tbb && tbb[1] === "Hero") { heroInvested += parseFloat(tbb[2]); continue; }
          continue;
        }

        const dm = _DEALT_HERO_RE.exec(ln);
        if (dm) {
          const c1 = normCardText(dm[1]), c2 = normCardText(dm[2]);
          if (c1 && c2) heroCards = [c1, c2];
          continue;
        }
        const um = _UNCALLED_RE.exec(ln);
        if (um) {
          const amt = parseFloat(um[1]);
          pot = Math.max(0, pot - amt);
          if (um[2] === "Hero") heroInvested = Math.max(0, heroInvested - amt);
          continue;
        }
        const cm = _COLLECTED_RE.exec(ln);
        if (cm) {
          if (cm[1] === "Hero") { heroCollected += parseFloat(cm[2]); heroWonPot = true; }
          continue;
        }
        const cp = _CASHOUT_PAY_RE.exec(ln);
        if (cp) {
          if (cp[1] === "Hero") { const f = parseFloat(cp[2]); heroInvested += f; heroCashoutFee += f; }
          continue;
        }
        const cr = _CASHOUT_RCV_RE.exec(ln);
        if (cr) {
          if (cr[1] === "Hero") heroCollected += parseFloat(cr[2]);
          continue;
        }

        if (ln.startsWith("*** FLOP ***") || ln.startsWith("*** FIRST FLOP ***")) {
          if (streetEvents.PREFLOP) priorHistory.push(streetEvents.PREFLOP);
          street = "FLOP";
          sawFlop = activePlayers.has("Hero");
          flopRivals = new Set([...activePlayers].filter((p) => p !== "Hero"));
          const br = [...ln.matchAll(/\[([^\]]+)\]/g)].map((m) => m[1]);
          if (br.length) boardCards = br[0].split(/\s+/).map(normCardText).filter(Boolean);
          streetContrib = {};
          for (const p of activePlayers) streetContrib[p] = 0;
          currentMaxBet = 0;
          heroActedAggThisStreet = false;
          continue;
        }
        if (ln.startsWith("*** TURN ***") || ln.startsWith("*** FIRST TURN ***")) {
          if (streetEvents.FLOP) priorHistory.push(streetEvents.FLOP);
          street = "TURN";
          const br = [...ln.matchAll(/\[([^\]]+)\]/g)].map((m) => m[1]);
          if (br.length >= 2) {
            boardCards = br[0].split(/\s+/).concat([br[1].trim()]).map(normCardText).filter(Boolean);
          }
          streetContrib = {};
          for (const p of activePlayers) streetContrib[p] = 0;
          currentMaxBet = 0;
          heroActedAggThisStreet = false;
          continue;
        }
        if (ln.startsWith("*** RIVER ***") || ln.startsWith("*** FIRST RIVER ***")) {
          if (streetEvents.TURN) priorHistory.push(streetEvents.TURN);
          street = "RIVER";
          const br = [...ln.matchAll(/\[([^\]]+)\]/g)].map((m) => m[1]);
          if (br.length >= 2) {
            boardCards = br[0].split(/\s+/).concat([br[1].trim()]).map(normCardText).filter(Boolean);
          }
          streetContrib = {};
          for (const p of activePlayers) streetContrib[p] = 0;
          currentMaxBet = 0;
          heroActedAggThisStreet = false;
          continue;
        }

        const pm = _POST_RE.exec(ln);
        if (pm) {
          const pl = pm[1], kind = pm[2], amt = parseFloat(pm[3]);
          pot += amt;
          if (pl === "Hero") heroInvested += amt;
          if (kind !== "ante" && kind !== "missed blind") {
            streetContrib[pl] = (streetContrib[pl] || 0) + amt;
            currentMaxBet = Math.max(currentMaxBet, streetContrib[pl]);
          }
          continue;
        }

        const am = _ACTION_RE.exec(ln);
        if (!am) continue;
        const pl = am[1], verb = am[2];
        const amt1 = am[3] ? parseFloat(am[3]) : 0;
        const amt2 = am[4] ? parseFloat(am[4]) : 0;

        if (pl === "Hero" && heroCards.length === 2 && (boardCards.length === 0 || boardCards.length >= 3)) {
          const heroPutBefore = streetContrib.Hero || 0;
          const heroRemaining = Math.max(0, Math.round((heroStartStack - heroInvested) * 10000) / 10000);
          const rawBetToCall = Math.max(0, Math.round((currentMaxBet - heroPutBefore) * 10000) / 10000);
          const uncallable = Math.max(0, Math.round((rawBetToCall - heroRemaining) * 10000) / 10000);
          const betToCall = Math.min(rawBetToCall, heroRemaining);
          const effPot = Math.max(0, Math.round((pot - uncallable) * 10000) / 10000);
          const effStackBb = bb > 0 ? Math.max(0.5, heroRemaining / bb) : 100;
          const numOpps = Math.max(1, Math.min(8, activePlayers.size - 1));

          const pfScen = street === "PREFLOP"
            ? (pfRaisesCount === 0 ? "rfi" : (pfRaisesCount === 1 ? "vs_raise" : "vs_3bet"))
            : "auto";
          const facingRaise = street === "PREFLOP"
            ? pfRaisesCount >= 2
            : (heroActedAggThisStreet && betToCall > 0);

          let hAct = "CHECK", hAmt = null;
          if (verb === "folds") { hAct = "FOLD"; hAmt = null; }
          else if (verb === "checks") { hAct = "CHECK"; hAmt = null; }
          else if (verb === "calls") { hAct = "CALL"; hAmt = amt1; }
          else if (verb === "bets") { hAct = "RAISE"; hAmt = amt1; }
          else { hAct = "RAISE"; hAmt = amt2; }

          const rec = adv.advise({
            hero_cards: heroCards,
            board_cards: boardCards,
            position: heroPos,
            pot: effPot,
            bet_to_call: betToCall,
            table_profile: activeProfile,
            table_size: tableSize,
            num_opponents: numOpps,
            big_blind: bb,
            preflop_scenario: pfScen,
            facing_raise: facingRaise,
            hand_history: priorHistory.slice(),
            stack_bb: effStackBb,
            use_subgame_solver: false,
            iterations,
            seed: (bIdx * 997 + handDecisions.length * 37 + 42) | 0,
          });

          const [status, sev, note] = evaluateDeviationJs({
            street,
            pfScen,
            heroAction: hAct,
            heroAmount: hAmt,
            pot: effPot,
            betToCall,
            bb,
            recAction: rec.action,
            recSize: rec.suggested_size,
            equity: rec.equity,
            potOdds: rec.pot_odds,
            evCall: rec.ev_call,
          });

          const decObj = {
            hand_id: handId,
            timestamp,
            table_name: tableName,
            table_size: tableSize,
            stakes,
            big_blind: bb,
            street,
            position: heroPos,
            hero_cards: heroCards.slice(),
            board_cards: boardCards.slice(),
            pot: Math.round(effPot * 100) / 100,
            bet_to_call: Math.round(betToCall * 100) / 100,
            num_opponents: numOpps,
            hero_action: hAct,
            hero_amount: hAmt != null ? Math.round(hAmt * 100) / 100 : null,
            recommended_action: rec.action,
            recommended_size: rec.suggested_size,
            equity: Math.round(rec.equity * 10000) / 10000,
            pot_odds: Math.round(rec.pot_odds * 10000) / 10000,
            ev_call: Math.round(rec.ev_call * 100) / 100,
            hand_category: rec.hand_category,
            status,
            severity_score: Math.round(sev * 100) / 100,
            note,
            hand_history: priorHistory.slice(),
            facing_raise: facingRaise,
            preflop_scenario: pfScen,
          };
          handDecisions.push(decObj);
          allDecisions.push(decObj);
        }

        // Layer-2 Bayesian rival pool counts
        if (pl !== "Hero") {
          if (street === "PREFLOP") {
            if (pfRaisesCount === 2 && pfPfr.has(pl) && !pfFaced3b.has(pl)) {
              pfFaced3b.add(pl);
              rawCounts.fold_to_3bet.n++;
              if (verb === "folds") rawCounts.fold_to_3bet.k++;
            }
          } else {
            if (firstBetSeen[street] && !facedFirstBet[street].has(pl) && currentMaxBet > (streetContrib[pl] || 0)) {
              facedFirstBet[street].add(pl);
              if (street === "FLOP") {
                rawCounts.fold_to_flop_cbet.n++;
                if (verb === "folds") rawCounts.fold_to_flop_cbet.k++;
              } else if (street === "TURN") {
                rawCounts.fold_to_turn_bet.n++;
                if (verb === "folds") rawCounts.fold_to_turn_bet.k++;
              } else if (street === "RIVER") {
                rawCounts.fold_to_river_bet.n++;
                if (verb === "folds") rawCounts.fold_to_river_bet.k++;
              }
            }
            if (street === "TURN" || street === "RIVER") {
              rawCounts.postflop_agg.n++;
              if (verb === "bets" || verb === "raises") rawCounts.postflop_agg.k++;
            }
          }
        }
        if ((street === "FLOP" || street === "TURN" || street === "RIVER") && verb === "bets" && !firstBetSeen[street]) {
          firstBetSeen[street] = true;
        }
        if (street === "PREFLOP") {
          if (verb === "calls" || verb === "raises" || verb === "bets") pfVpip.add(pl);
          if (verb === "raises") pfPfr.add(pl);
        }

        // Update pot & active players
        if (verb === "folds") {
          activePlayers.delete(pl);
        } else if (verb === "calls") {
          pot += amt1;
          streetContrib[pl] = (streetContrib[pl] || 0) + amt1;
          if (pl === "Hero") heroInvested += amt1;
        } else if (verb === "bets") {
          const prevPot = pot;
          pot += amt1;
          streetContrib[pl] = (streetContrib[pl] || 0) + amt1;
          currentMaxBet = Math.max(currentMaxBet, streetContrib[pl]);
          if (pl === "Hero") { heroInvested += amt1; heroActedAggThisStreet = true; }
          else if (street !== "PREFLOP" && prevPot > 0 && amt1 >= 0.7 * prevPot) {
            streetEvents[street] = street.toLowerCase() + "_big_bet";
          }
        } else if (verb === "raises") {
          const prevC = streetContrib[pl] || 0;
          const delta = Math.max(0, amt2 - prevC);
          pot += delta;
          streetContrib[pl] = amt2;
          currentMaxBet = Math.max(currentMaxBet, amt2);
          if (pl === "Hero") { heroInvested += delta; heroActedAggThisStreet = true; }
          else {
            if (street === "PREFLOP") streetEvents.PREFLOP = pfRaisesCount >= 1 ? "pf_3bet" : "pf_raise";
            else streetEvents[street] = street.toLowerCase() + "_raise";
          }
          if (street === "PREFLOP") pfRaisesCount++;
        }
      }

      const netUsd = Math.round((heroCollected - heroInvested) * 100) / 100;
      const netBb = bb > 0 ? Math.round((netUsd / bb) * 100) / 100 : 0;
      for (const hd of handDecisions) {
        hd.hero_net_usd = netUsd;
        hd.hero_net_bb = netBb;
      }
      totalNetUsd += netUsd;
      totalNetBb += netBb;
      if (heroWonPot) { totalRake += handRake; totalJp += handJp; }
      totalCashout += heroCashoutFee;

      const rivals = seats.map((x) => x[1]).filter((p) => p !== "Hero");
      rawCounts.vpip.n += rivals.length;
      rawCounts.pfr.n += rivals.length;
      for (const r of rivals) {
        if (pfVpip.has(r)) rawCounts.vpip.k++;
        if (pfPfr.has(r)) rawCounts.pfr.k++;
      }
      rawCounts.wtsd.n += flopRivals.size;
      for (const r of flopRivals) {
        if (reachedShowdown && activePlayers.has(r)) rawCounts.wtsd.k++;
      }
      const contestedRivals = rivals.filter((r) => (sawFlop && flopRivals.has(r)) || (pfVpip.has(r) && pfVpip.has("Hero")));
      const netShare = contestedRivals.length ? Math.round((netUsd / contestedRivals.length) * 10000) / 10000 : 0;
      const handRivals = rivals.map((r) => ({
        rival_id: r,
        hands: 1,
        vpip: pfVpip.has(r) ? 1 : 0,
        pfr: pfPfr.has(r) ? 1 : 0,
        limp: (pfVpip.has(r) && !pfPfr.has(r)) ? 1 : 0,
        fold_flop_k: 0,
        fold_flop_n: 0,
        post_agg_k: 0,
        post_agg_n: 0,
        contested_net_usd: contestedRivals.includes(r) ? netShare : 0,
      }));
      for (const rv of handRivals) rivalEvents.push(rv);

      hands.push({
        hand_id: handId,
        timestamp,
        table_size: tableSize,
        stakes,
        big_blind: bb,
        position: heroPos,
        hero_cards: heroCards,
        board_cards: boardCards,
        hero_net_usd: netUsd,
        hero_net_bb: netBb,
        saw_flop: sawFlop,
        decisions_count: handDecisions.length,
        leaks_count: handDecisions.filter((d) => d.status === "leak" || d.status === "sizing").length,
        rivals_detail: handRivals,
      });
    }

    const totalDecs = allDecisions.length;
    const okCount = allDecisions.filter((d) => d.status === "ok").length;
    const leaksCount = allDecisions.filter((d) => d.status === "leak" || d.status === "sizing").length;
    const minorCount = allDecisions.filter((d) => d.status === "minor").length;
    const agreementPct = totalDecs ? Math.round((okCount / totalDecs) * 1000) / 10 : 100;
    const bbPer100 = hands.length ? Math.round((totalNetBb / hands.length) * 1000) / 10 : 0;

    const streetLabels = { PREFLOP: "Preflop", FLOP: "Flop", TURN: "Turn", RIVER: "River" };
    const streetStats = ["PREFLOP", "FLOP", "TURN", "RIVER"].map((st) => {
      const subset = allDecisions.filter((d) => d.street === st);
      const ok = subset.filter((d) => d.status === "ok").length;
      return {
        street: st,
        label: streetLabels[st],
        ok,
        total: subset.length,
        pct: subset.length ? Math.round((ok / subset.length) * 1000) / 10 : 0,
      };
    });

    const topFindings = allDecisions
      .filter((d) => d.status !== "ok")
      .sort((a, b) => b.severity_score - a.severity_score)
      .slice(0, 30);

    let errHands = 0, errUsd = 0, cleanHands = 0, cleanUsd = 0;
    for (const h of hands) {
      if ((h.leaks_count || 0) > 0) { errHands++; errUsd += h.hero_net_usd || 0; }
      else { cleanHands++; cleanUsd += h.hero_net_usd || 0; }
    }

    return {
      hands_count: hands.length,
      decisions_count: totalDecs,
      ok_count: okCount,
      leaks_count: leaksCount,
      minor_count: minorCount,
      agreement_pct: agreementPct,
      hero_net_usd: Math.round(totalNetUsd * 100) / 100,
      hero_net_bb: Math.round(totalNetBb * 100) / 100,
      hero_bb_per_100: bbPer100,
      loss_breakdown: {
        errors_hands: errHands,
        errors_usd: Math.round(errUsd * 100) / 100,
        clean_hands: cleanHands,
        clean_usd: Math.round(cleanUsd * 100) / 100,
      },
      fees: {
        rake_usd: Math.round(totalRake * 100) / 100,
        jackpot_usd: Math.round(totalJp * 100) / 100,
        cashout_fee_usd: Math.round(totalCashout * 100) / 100,
        total_fees_usd: Math.round((totalRake + totalJp + totalCashout) * 100) / 100,
      },
      active_profile: activeProfile,
      pool_stats: poolStats,
      bayesian_raw_counts: rawCounts,
      bayesian_pool: buildBayesianPoolProfile(rawCounts),
      rival_radar: buildRivalRadar(rivalEvents),
      street_stats: streetStats,
      pattern_cards: buildMobilePatternCards(allDecisions, poolStats),
      top_findings: topFindings,
      decisions: allDecisions,
      hands,
    };
  }

  function mergeMobileTxtReports(prevReport, incomingReport) {
    if (!prevReport || !Array.isArray(prevReport.hands) || !prevReport.hands.length) {
      return {
        ...incomingReport,
        merge_info: { added_hands: incomingReport.hands_count || 0, skipped_duplicates: 0 },
      };
    }
    const existingIds = new Set(prevReport.hands.map((h) => String(h.hand_id)));
    const newHands = (incomingReport.hands || []).filter((h) => !existingIds.has(String(h.hand_id)));
    const newHandIds = new Set(newHands.map((h) => String(h.hand_id)));
    const skipped = (incomingReport.hands || []).length - newHands.length;

    if (!newHands.length) {
      return {
        ...prevReport,
        merge_info: { added_hands: 0, skipped_duplicates: skipped },
      };
    }

    const mergedHands = prevReport.hands.concat(newHands);
    const newDecs = (incomingReport.decisions || []).filter((d) => newHandIds.has(String(d.hand_id)));
    const mergedDecs = (prevReport.decisions || []).concat(newDecs);

    const totalNetUsd = mergedHands.reduce((a, h) => a + Number(h.hero_net_usd || 0), 0);
    const totalNetBb = mergedHands.reduce((a, h) => a + Number(h.hero_net_bb || 0), 0);
    let errHands = 0, errUsd = 0, cleanHands = 0, cleanUsd = 0;
    for (const h of mergedHands) {
      if ((h.leaks_count || 0) > 0) { errHands++; errUsd += Number(h.hero_net_usd || 0); }
      else { cleanHands++; cleanUsd += Number(h.hero_net_usd || 0); }
    }

    const totalDecs = mergedDecs.length;
    const okCount = mergedDecs.filter((d) => d.status === "ok").length;
    const leaksCount = mergedDecs.filter((d) => d.status === "leak" || d.status === "sizing").length;
    const minorCount = mergedDecs.filter((d) => d.status === "minor").length;
    const agreementPct = totalDecs ? Math.round((okCount / totalDecs) * 1000) / 10 : 100;
    const bbPer100 = mergedHands.length ? Math.round((totalNetBb / mergedHands.length) * 1000) / 10 : 0;

    const scaleRatio = (incomingReport.hands || []).length > 0 ? (newHands.length / incomingReport.hands.length) : 0;
    const prevFees = prevReport.fees || { rake_usd: 0, jackpot_usd: 0, cashout_fee_usd: 0 };
    const incFees = incomingReport.fees || { rake_usd: 0, jackpot_usd: 0, cashout_fee_usd: 0 };
    const rake = Math.round((prevFees.rake_usd + incFees.rake_usd * scaleRatio) * 100) / 100;
    const jp = Math.round((prevFees.jackpot_usd + incFees.jackpot_usd * scaleRatio) * 100) / 100;
    const co = Math.round((prevFees.cashout_fee_usd + incFees.cashout_fee_usd * scaleRatio) * 100) / 100;

    const mergedRaw = {};
    const keys = ["vpip", "pfr", "fold_to_3bet", "fold_to_flop_cbet", "fold_to_turn_bet", "fold_to_river_bet", "postflop_agg", "wtsd"];
    for (const k of keys) {
      const a = (prevReport.bayesian_raw_counts && prevReport.bayesian_raw_counts[k]) || { k: 0, n: 0 };
      const b = (incomingReport.bayesian_raw_counts && incomingReport.bayesian_raw_counts[k]) || { k: 0, n: 0 };
      mergedRaw[k] = {
        k: Math.round(a.k + b.k * scaleRatio),
        n: Math.round(a.n + b.n * scaleRatio),
      };
    }

    const rN = mergedRaw.vpip.n || 0;
    const rVpipPct = rN ? Math.round((mergedRaw.vpip.k / rN) * 1000) / 10 : 0;
    const rPfrPct = rN ? Math.round((mergedRaw.pfr.k / rN) * 1000) / 10 : 0;
    const detected =
      ((rVpipPct >= 36 && (rVpipPct - rPfrPct) >= 12) || (rVpipPct >= 30 && (rVpipPct - rPfrPct) >= 16))
        ? "recreational"
        : "standard";
    const poolStats = {
      ...(incomingReport.pool_stats || prevReport.pool_stats || {}),
      hero_hands: mergedHands.length,
      rival_samples: rN,
      rival_vpip_pct: rVpipPct,
      rival_pfr_pct: rPfrPct,
      detected_profile: detected,
    };

    const streetLabels = { PREFLOP: "Preflop", FLOP: "Flop", TURN: "Turn", RIVER: "River" };
    const streetStats = ["PREFLOP", "FLOP", "TURN", "RIVER"].map((st) => {
      const subset = mergedDecs.filter((d) => d.street === st);
      const ok = subset.filter((d) => d.status === "ok").length;
      return {
        street: st,
        label: streetLabels[st],
        ok,
        total: subset.length,
        pct: subset.length ? Math.round((ok / subset.length) * 1000) / 10 : 0,
      };
    });

    const topFindings = mergedDecs
      .filter((d) => d.status !== "ok")
      .sort((a, b) => (b.severity_score || 0) - (a.severity_score || 0))
      .slice(0, 30);

    return {
      hands_count: mergedHands.length,
      decisions_count: totalDecs,
      ok_count: okCount,
      leaks_count: leaksCount,
      minor_count: minorCount,
      agreement_pct: agreementPct,
      hero_net_usd: Math.round(totalNetUsd * 100) / 100,
      hero_net_bb: Math.round(totalNetBb * 100) / 100,
      hero_bb_per_100: bbPer100,
      loss_breakdown: {
        errors_hands: errHands,
        errors_usd: Math.round(errUsd * 100) / 100,
        clean_hands: cleanHands,
        clean_usd: Math.round(cleanUsd * 100) / 100,
      },
      fees: {
        rake_usd: rake,
        jackpot_usd: jp,
        cashout_fee_usd: co,
        total_fees_usd: Math.round((rake + jp + co) * 100) / 100,
      },
      active_profile: detected,
      pool_stats: poolStats,
      bayesian_raw_counts: mergedRaw,
      bayesian_pool: buildBayesianPoolProfile(mergedRaw),
      rival_radar: buildRivalRadar(mergedHands.flatMap((h) => h.rivals_detail || [])),
      street_stats: streetStats,
      pattern_cards: buildMobilePatternCards(mergedDecs, poolStats),
      top_findings: topFindings,
      decisions: mergedDecs,
      hands: mergedHands,
      merge_info: { added_hands: newHands.length, skipped_duplicates: skipped },
    };
  }

  const _STREET_ORDER_EVAL = { PREFLOP: 0, FLOP: 1, TURN: 2, RIVER: 3 };
  const _ACT_SHORT_EVAL = {
    FOLD: "te retiraste",
    CHECK: "pasaste gratis",
    CALL: "pagaste",
    RAISE: "subiste / apostaste",
  };

  function deriveHandUid(spot) {
    const exp = String((spot && spot.hand_uid) || "").trim();
    if (exp) return exp;
    const sid = String((spot && (spot.id || spot.spot_id)) || "").trim();
    const m = sid.match(/^(.+)_(?:PREFLOP|FLOP|TURN|RIVER)$/i);
    return m ? m[1] : sid;
  }

  function _fmtEvalUsd(val, signed) {
    const clean = Math.round(Number(val || 0) * 100) / 100;
    if (signed) return (clean < -0.004 ? "-$" : "+$") + Math.abs(clean).toFixed(2);
    return "$" + Math.abs(clean).toFixed(2);
  }

  function _evalSingleDecisionMoneyJs(d) {
    const street = String(d.street || "PREFLOP").toUpperCase();
    const heroAct = String(d.hero_action || "").toUpperCase();
    const recAct = String(d.recommended_action || "").toUpperCase();
    const pot = Math.max(0, Number(d.pot || 0));
    const bet = Math.max(0, Number(d.bet_to_call || 0));
    const bb = Math.max(0.01, Number(d.big_blind || 1));
    const heroAmt = d.hero_amount != null ? Number(d.hero_amount) : null;
    const recSize = d.recommended_size != null ? Number(d.recommended_size) : null;
    const eq = Math.max(0, Math.min(1, Number(d.equity || 0)));
    const po = Math.max(0, Math.min(1, Number(d.pot_odds || 0)));
    const evCall = Number(d.ev_call || 0);
    const status = String(d.status || "ok").toLowerCase();
    const pfScen = String(d.preflop_scenario || "auto").toLowerCase();

    let savedUsd = 0, mistakeUsd = 0, missedUsd = 0;
    let mistakeReason = "", missedReason = "", saveReason = "";
    if (!heroAct || !recAct) {
      return { saved_usd: 0, mistake_usd: 0, missed_usd: 0, mistake_reason: "", missed_reason: "", save_reason: "" };
    }

    const isRoutineUnopenedPf = street === "PREFLOP" && (pfScen === "rfi" || (bet <= bb * 1.05 && pot <= bb * 2.6));
    if (heroAct === "FOLD" && recAct === "FOLD" && bet > 1e-6 && !isRoutineUnopenedPf) {
      savedUsd = Math.round(Math.min(bet, Math.max(pot, 4 * bb)) * 100) / 100;
      saveReason = `en ${street} evitaste pagar ${_fmtEvalUsd(bet)} con baja probabilidad (${Math.round(eq * 100)}%)`;
    }

    if (heroAct === "CALL" && recAct === "FOLD") {
      const cost = bet > 0 ? bet : Math.max(Math.abs(Math.min(0, evCall)), bb);
      mistakeUsd = Math.round(Math.max(0.01, cost) * 100) / 100;
      mistakeReason = street === "PREFLOP"
        ? `en Preflop pagaste ${_fmtEvalUsd(cost)} con una mano dominada que convenía retirar`
        : `en ${street} pagaste ${_fmtEvalUsd(cost)} teniendo solo ${Math.round(eq * 100)}% de chance (necesitabas ${Math.round(po * 100)}%)`;
    } else if (heroAct === "RAISE" && recAct === "FOLD") {
      const putIn = heroAmt != null && heroAmt > 0 ? heroAmt : Math.max(bet * 2.2, bb * 2.5);
      mistakeUsd = Math.round(Math.max(0.01, Math.min(putIn, Math.max(pot * 1.5, bb * 6))) * 100) / 100;
      mistakeReason = `en ${street} subiste ${_fmtEvalUsd(putIn)} sin respaldo (${Math.round(eq * 100)}% de chance) cuando tocaba retirarse`;
    } else if (heroAct === "RAISE" && (recAct === "CHECK" || recAct === "CALL")) {
      const extraRisk = Math.max(bb, (heroAmt || (bet * 2 + bb)) - bet);
      mistakeUsd = Math.round(Math.max(0.01, Math.min(extraRisk * 0.65, Math.max(pot, bb * 4))) * 100) / 100;
      mistakeReason = `en ${street} arriesgaste fichas de más subiendo cuando convenía ${recAct === "CHECK" ? "pasar gratis" : "solo igualar"}`;
    }

    if (heroAct === "CHECK" && recAct === "RAISE") {
      const target = recSize != null && recSize > 0 ? recSize : Math.max(bb, pot * 0.55);
      missedUsd = Math.round(Math.max(0.01, target * Math.max(0.28, Math.min(0.75, eq * 0.72))) * 100) / 100;
      missedReason = `en ${street} pasaste gratis con ${Math.round(eq * 100)}% de ventaja en vez de apostar ~${_fmtEvalUsd(target)}`;
    } else if (heroAct === "CALL" && recAct === "RAISE") {
      const target = recSize != null && recSize > bet ? recSize : Math.max(bet * 2.5, bet + 2 * bb);
      const extra = Math.max(bb * 0.5, target - bet);
      missedUsd = Math.round(Math.max(0.01, extra * Math.max(0.25, Math.min(0.70, Math.max(0.15, eq - 0.35)))) * 100) / 100;
      missedReason = `en ${street} solo igualaste con mano fuerte (${Math.round(eq * 100)}%) en vez de subir a ~${_fmtEvalUsd(target)}`;
    } else if (heroAct === "FOLD" && (recAct === "CALL" || recAct === "RAISE")) {
      const posEv = evCall > 0 ? evCall : Math.max(pot, bb * 2) * Math.max(0.12, eq - po);
      missedUsd = Math.round(Math.max(0.01, Math.min(posEv, Math.max(pot, bb * 4))) * 100) / 100;
      missedReason = `en ${street} te retiraste teniendo mano rentable para ${recAct === "RAISE" ? "subir" : "pagar"} (${Math.round(eq * 100)}% de chance)`;
    } else if (heroAct === "RAISE" && recAct === "RAISE" && status === "sizing" && heroAmt != null && recSize != null && heroAmt < recSize * 0.6) {
      const est = Math.max(0, recSize - heroAmt) * Math.max(0.25, eq * 0.55);
      if (est >= 0.01) {
        missedUsd = Math.round(est * 100) / 100;
        missedReason = `en ${street} apostaste muy pequeño (${_fmtEvalUsd(heroAmt)} en vez de ~${_fmtEvalUsd(recSize)}) cobrando de menos`;
      }
    }

    return {
      saved_usd: savedUsd,
      mistake_usd: mistakeUsd,
      missed_usd: missedUsd,
      mistake_reason: mistakeReason,
      missed_reason: missedReason,
      save_reason: saveReason,
    };
  }

  function _classifyHandMoneyJs(cfg) {
    if (cfg.is_pending) {
      return {
        ...cfg,
        txt_hand_id: null,
        category: "pending",
        badge_es: "⏳ Pendiente de GGPoker",
        tone: "pending",
        amount_label_es: "Pendiente $",
        impact_usd: 0,
        net_usd: null,
        saved_usd: 0,
        missed_usd: 0,
        mistake_usd: 0,
        unlucky_usd: 0,
        won_well_usd: 0,
        lucky_usd: 0,
        coach_line_es: "Guardada automáticamente. Sube o empareja el .zip/.txt de GGPoker para completar cuántos $ ganaste o perdiste.",
      };
    }

    let totalSaved = 0, totalMissed = 0, totalEstMistake = 0;
    let bestMistakeReason = "", bestMistakeVal = 0;
    let bestMissedReason = "", bestMissedVal = 0;
    let bestSaveReason = "", bestSaveVal = 0;
    for (const d of (cfg.decisions || [])) {
      const ev = _evalSingleDecisionMoneyJs(d);
      totalSaved += ev.saved_usd;
      totalMissed += ev.missed_usd;
      totalEstMistake += ev.mistake_usd;
      if (ev.mistake_usd > bestMistakeVal) { bestMistakeVal = ev.mistake_usd; bestMistakeReason = ev.mistake_reason; }
      if (ev.missed_usd > bestMissedVal) { bestMissedVal = ev.missed_usd; bestMissedReason = ev.missed_reason; }
      if (ev.saved_usd > bestSaveVal) { bestSaveVal = ev.saved_usd; bestSaveReason = ev.save_reason; }
    }
    totalSaved = Math.round(totalSaved * 100) / 100;
    totalMissed = Math.round(totalMissed * 100) / 100;
    totalEstMistake = Math.round(totalEstMistake * 100) / 100;
    const hasMistake = totalEstMistake > 0.004;
    const hasMissed = totalMissed > 0.004;
    const hasSave = totalSaved > 0.004;

    let wonWellUsd = 0, lostMistakeUsd = 0, unluckyUsd = 0, luckyUsd = 0;
    let category = "routine_clean", badgeEs = "✓ Mano limpia", tone = "muted", amountLabelEs = "$0.00", impactUsd = 0.01, coachLineEs = "Decisión limpia sin regalar fichas.";

    if (cfg.net_usd != null) {
      const realNet = Math.round(Number(cfg.net_usd) * 100) / 100;
      if (hasMistake) {
        if (realNet < -0.004) {
          lostMistakeUsd = Math.round(Math.abs(realNet) * 100) / 100;
          category = "mistake_loss"; badgeEs = "🔴 Error evitable"; tone = "bad";
          amountLabelEs = `-$${lostMistakeUsd.toFixed(2)}`; impactUsd = lostMistakeUsd;
          coachLineEs = `Perdiste -$${lostMistakeUsd.toFixed(2)} evitables: ${bestMistakeReason}.`;
        } else if (realNet > 0.004) {
          luckyUsd = realNet;
          category = "lucky_mistake"; badgeEs = "🍀 Ganada con suerte"; tone = "warn";
          amountLabelEs = `+$${realNet.toFixed(2)} (riesgosa)`; impactUsd = totalEstMistake;
          coachLineEs = `Cobraste +$${realNet.toFixed(2)}, pero ojo: ${bestMistakeReason} (a la larga pierde dinero).`;
        } else {
          category = "mistake_loss"; badgeEs = "🔴 Riesgo innecesario"; tone = "bad";
          amountLabelEs = `~-$${totalEstMistake.toFixed(2)} riesgo`; impactUsd = totalEstMistake;
          coachLineEs = `Saliste tablas ($0.00), pero ${bestMistakeReason}.`;
        }
      } else if (realNet > 0.004) {
        wonWellUsd = realNet;
        if (hasMissed && totalMissed >= Math.max(0.02, realNet * 0.25)) {
          category = "missed_opportunity"; badgeEs = "🟡 Ganada + oportunidad dejada"; tone = "warn";
          amountLabelEs = `+$${realNet.toFixed(2)} (~$${totalMissed.toFixed(2)} sin cobrar)`; impactUsd = totalMissed + realNet * 0.5;
          coachLineEs = `Cobraste +$${realNet.toFixed(2)}, aunque pudiste sacar ~$${totalMissed.toFixed(2)} extra: ${bestMissedReason}.`;
        } else {
          category = "won_well"; badgeEs = "🟢 Bien aprovechada"; tone = "good";
          amountLabelEs = `+$${realNet.toFixed(2)}`; impactUsd = realNet;
          coachLineEs = `¡Bien jugada y cobrada! Ganaste +$${realNet.toFixed(2)} tomando las decisiones correctas.`;
        }
      } else if (hasMissed) {
        if (realNet < -0.004) unluckyUsd = Math.round(Math.abs(realNet) * 100) / 100;
        category = "missed_opportunity"; badgeEs = "🟡 Oportunidad sin cobrar"; tone = "warn";
        amountLabelEs = `~$${totalMissed.toFixed(2)} dejados`; impactUsd = totalMissed;
        const netNote = Math.abs(realNet) > 0.004 ? ` (balance en mano ${_fmtEvalUsd(realNet, true)})` : "";
        coachLineEs = `Dejaste ir ~$${totalMissed.toFixed(2)} de valor${netNote}: ${bestMissedReason}.`;
      } else if (hasSave) {
        if (realNet < -0.004) unluckyUsd = Math.round(Math.abs(realNet) * 100) / 100;
        category = "good_save"; badgeEs = "🛡️ Buen retiro a tiempo"; tone = "save";
        amountLabelEs = `+$${totalSaved.toFixed(2)} ahorrados`; impactUsd = totalSaved;
        coachLineEs = `Buen freno: te ahorraste $${totalSaved.toFixed(2)} porque ${bestSaveReason}.`;
      } else if (realNet < -0.004) {
        unluckyUsd = Math.round(Math.abs(realNet) * 100) / 100;
        category = "unlucky_good"; badgeEs = "🔵 Jugada bien (varianza / ciega)"; tone = "luck";
        amountLabelEs = `-$${unluckyUsd.toFixed(2)}`; impactUsd = unluckyUsd * 0.4;
        coachLineEs = unluckyUsd <= cfg.big_blind * 1.05
          ? `Solo pagaste la ciega obligatoria (-$${unluckyUsd.toFixed(2)}) y te retiraste bien sin regalar más fichas.`
          : `Perdiste -$${unluckyUsd.toFixed(2)} jugando bien: tus decisiones fueron correctas (mala suerte normal).`;
      }
    } else {
      if (hasMistake) {
        lostMistakeUsd = totalEstMistake;
        category = "mistake_loss"; badgeEs = "🔴 Error en ensayo"; tone = "bad";
        amountLabelEs = `~-$${lostMistakeUsd.toFixed(2)}`; impactUsd = lostMistakeUsd;
        coachLineEs = `En tu ensayo ${bestMistakeReason} (costo estimado ~$${lostMistakeUsd.toFixed(2)}).`;
      } else if (hasMissed) {
        category = "missed_opportunity"; badgeEs = "🟡 Oportunidad dejada"; tone = "warn";
        amountLabelEs = `~$${totalMissed.toFixed(2)} dejados`; impactUsd = totalMissed;
        coachLineEs = `En tu ensayo ${bestMissedReason}.`;
      } else if (hasSave) {
        category = "good_save"; badgeEs = "🛡️ Buen retiro"; tone = "save";
        amountLabelEs = `+$${totalSaved.toFixed(2)} ahorrados`; impactUsd = totalSaved;
        coachLineEs = `En tu ensayo te ahorraste $${totalSaved.toFixed(2)}: ${bestSaveReason}.`;
      } else {
        const lastD = (cfg.decisions || [])[(cfg.decisions || []).length - 1] || {};
        const estWin = Math.round(Math.max(0, Number(lastD.ev_call || 0)) * 100) / 100;
        wonWellUsd = estWin;
        category = "won_well"; badgeEs = "🟢 Bien decidida"; tone = "good";
        amountLabelEs = estWin > 0 ? `+$${estWin.toFixed(2)} est.` : "Bien jugada";
        impactUsd = Math.max(0.05, estWin);
        coachLineEs = "Tomaste la decisión correcta según las probabilidades de la mesa.";
      }
    }

    return {
      hand_key: cfg.hand_key,
      spot_ids: cfg.spot_ids,
      txt_hand_id: cfg.txt_hand_id,
      timestamp: cfg.timestamp,
      source: cfg.source,
      position: cfg.position,
      big_blind: cfg.big_blind,
      hero_cards: cfg.hero_cards,
      board_cards: cfg.board_cards,
      final_street: cfg.final_street,
      streets_played: cfg.streets_played,
      story_steps: cfg.story_steps,
      category,
      badge_es: badgeEs,
      tone,
      amount_label_es: amountLabelEs,
      impact_usd: Math.round(impactUsd * 100) / 100,
      net_usd: cfg.net_usd != null ? Math.round(Number(cfg.net_usd) * 100) / 100 : null,
      saved_usd: totalSaved,
      missed_usd: hasMissed && !hasMistake ? totalMissed : 0,
      mistake_usd: lostMistakeUsd,
      unlucky_usd: unluckyUsd,
      won_well_usd: wonWellUsd,
      lucky_usd: luckyUsd,
      coach_line_es: coachLineEs,
      note: cfg.note || "",
      load_spot: cfg.load_spot,
    };
  }

  function _aggregateEvaluatedHandsJs(scope, handCards) {
    let wonWellUsd = 0, wonWellCount = 0;
    let lostMistakesUsd = 0, lostMistakesCount = 0;
    let unluckyCleanUsd = 0, unluckyCleanCount = 0;
    let luckyMistakeUsd = 0, luckyMistakeCount = 0;
    let savedFoldsUsd = 0, savedFoldsCount = 0;
    let missedValueUsd = 0, missedValueCount = 0;
    let netRealUsd = 0, evaluatedHands = 0, pendingHands = 0;

    for (const h of handCards) {
      if (h.category === "pending") { pendingHands++; continue; }
      evaluatedHands++;
      if (h.net_usd != null) netRealUsd += Number(h.net_usd);
      if (h.won_well_usd > 0.004) { wonWellUsd += h.won_well_usd; wonWellCount++; }
      else if (h.category === "won_well") wonWellCount++;
      if (h.mistake_usd > 0.004 || h.category === "mistake_loss") { lostMistakesUsd += h.mistake_usd; lostMistakesCount++; }
      if (h.unlucky_usd > 0.004) { unluckyCleanUsd += h.unlucky_usd; unluckyCleanCount++; }
      if (h.lucky_usd > 0.004) { luckyMistakeUsd += h.lucky_usd; luckyMistakeCount++; }
      if (h.saved_usd > 0.004) { savedFoldsUsd += h.saved_usd; savedFoldsCount++; }
      if (h.missed_usd > 0.004) { missedValueUsd += h.missed_usd; missedValueCount++; }
    }

    const catPrio = { mistake_loss: 6, missed_opportunity: 5, lucky_mistake: 4, won_well: 3, good_save: 3, unlucky_good: 2, pending: 1, routine_clean: 0 };
    const sorted = handCards.slice().sort((a, b) =>
      ((catPrio[b.category] || 0) - (catPrio[a.category] || 0)) ||
      ((b.impact_usd || 0) - (a.impact_usd || 0)) ||
      String(b.timestamp || "").localeCompare(String(a.timestamp || ""))
    );

    const r2 = (v) => Math.round(v * 100) / 100;
    wonWellUsd = r2(wonWellUsd); lostMistakesUsd = r2(lostMistakesUsd);
    unluckyCleanUsd = r2(unluckyCleanUsd); luckyMistakeUsd = r2(luckyMistakeUsd);
    savedFoldsUsd = r2(savedFoldsUsd); missedValueUsd = r2(missedValueUsd); netRealUsd = r2(netRealUsd);

    let headlineEs = "";
    if (!handCards.length) {
      headlineEs = "Todavía no hay manos en esta vista. Usa la calculadora (con voz o botones) y cada mano se guardará sola aquí.";
    } else if (evaluatedHands === 0 && pendingHands > 0) {
      headlineEs = `Tienes ${pendingHands} mano(s) guardadas automáticamente. Sube tu .zip/.txt de GGPoker para calificarlas en dólares reales.`;
    } else {
      const parts = [];
      if (wonWellUsd > 0) parts.push(`cobraste +$${wonWellUsd.toFixed(2)} jugando bien`);
      if (savedFoldsUsd > 0) parts.push(`te ahorraste +$${savedFoldsUsd.toFixed(2)} retirándote a tiempo`);
      if (lostMistakesUsd > 0) parts.push(`se escaparon -$${lostMistakesUsd.toFixed(2)} en errores evitables`);
      else parts.push("0 errores costosos con tu dinero");
      if (missedValueUsd > 0) parts.push(`quedaron ~$${missedValueUsd.toFixed(2)} en oportunidades por cobrar más`);
      headlineEs = `En ${evaluatedHands} mano(s) evaluadas: ${parts.join(", ")}${pendingHands > 0 ? ` (${pendingHands} pendiente(s) de GGPoker).` : "."}`;
    }

    return {
      scope,
      total_hands: handCards.length,
      evaluated_hands: evaluatedHands,
      pending_hands: pendingHands,
      cards: {
        won_well_usd: wonWellUsd,
        won_well_count: wonWellCount,
        lost_mistakes_usd: lostMistakesUsd,
        lost_mistakes_count: lostMistakesCount,
        unlucky_clean_usd: unluckyCleanUsd,
        unlucky_clean_count: unluckyCleanCount,
        lucky_mistake_usd: luckyMistakeUsd,
        lucky_mistake_count: luckyMistakeCount,
        saved_folds_usd: savedFoldsUsd,
        saved_folds_count: savedFoldsCount,
        missed_value_usd: missedValueUsd,
        missed_value_count: missedValueCount,
        net_real_usd: netRealUsd,
      },
      headline_es: headlineEs,
      hands: sorted,
    };
  }

  function evaluateAppHandsMoney(contrastItems, txtDecisions) {
    const txtByHand = new Map();
    const txtNetByHand = new Map();
    for (const td of (txtDecisions || [])) {
      const hid = String(td.hand_id || "").trim();
      if (!hid) continue;
      if (!txtByHand.has(hid)) txtByHand.set(hid, []);
      txtByHand.get(hid).push(td);
      if (td.hero_net_usd != null) txtNetByHand.set(hid, Number(td.hero_net_usd));
    }
    for (const arr of txtByHand.values()) {
      arr.sort((a, b) => (_STREET_ORDER_EVAL[String(a.street || "PREFLOP").toUpperCase()] || 0) - (_STREET_ORDER_EVAL[String(b.street || "PREFLOP").toUpperCase()] || 0));
    }

    const groups = new Map();
    const order = [];
    (contrastItems || []).forEach((item, idx) => {
      const rec = item.recorded || {};
      const txt = item.txt;
      const txtHid = txt && txt.hand_id ? String(txt.hand_id).trim() : "";
      const uid = deriveHandUid({ hand_uid: rec.hand_uid, id: item.spot_id });
      const gkey = txtHid ? `txt_${txtHid}` : (uid ? `uid_${uid}` : `item_${idx}`);
      if (!groups.has(gkey)) { groups.set(gkey, []); order.push(gkey); }
      groups.get(gkey).push(item);
    });

    const handCards = [];
    for (const gkey of order) {
      const gItems = groups.get(gkey).slice().sort((a, b) =>
        (_STREET_ORDER_EVAL[String((a.recorded || {}).street || "PREFLOP").toUpperCase()] || 0) -
        (_STREET_ORDER_EVAL[String((b.recorded || {}).street || "PREFLOP").toUpperCase()] || 0)
      );
      const firstRec = gItems[0].recorded || {};
      const lastRec = gItems[gItems.length - 1].recorded || {};
      const spotIds = gItems.map((it) => String(it.spot_id || "")).filter(Boolean);
      const noteSet = [];
      for (const it of gItems) {
        const n = String(it.note || "").trim();
        if (n && !noteSet.includes(n)) noteSet.push(n);
      }
      const storySteps = [];
      for (const it of gItems) {
        for (const ch of ((it.recorded && it.recorded.story_steps) || [])) {
          const sc = String(ch || "").trim();
          if (sc && !storySteps.includes(sc)) storySteps.push(sc);
        }
      }
      if (!storySteps.length) {
        storySteps.push(`Asiento ${firstRec.position || "BTN"}`);
        for (const it of gItems) {
          const sr = it.recorded || {};
          const st = sr.street || "PREFLOP";
          const bet = Number(sr.bet_to_call || 0), pot = Number(sr.pot || 0);
          storySteps.push(bet > 0 ? `${st}: Apuesta $${bet.toFixed(2)} (Bote $${pot.toFixed(2)})` : `${st}: Gratis $0 (Bote $${pot.toFixed(2)})`);
        }
      }

      let matchedHid = null;
      for (const it of gItems) {
        if (it.txt && it.txt.hand_id) { matchedHid = String(it.txt.hand_id); break; }
      }
      const heroCards = lastRec.hero_cards || firstRec.hero_cards || [];
      let deepestBoard = [];
      for (const it of gItems) {
        const bc = (it.recorded && it.recorded.board_cards) || [];
        if (bc.length >= deepestBoard.length) deepestBoard = bc;
      }
      const streetsPlayed = [...new Set(gItems.map((it) => String((it.recorded || {}).street || "PREFLOP").toUpperCase()))];
      const finalStreet = streetsPlayed[streetsPlayed.length - 1] || "PREFLOP";
      const position = String(firstRec.position || "BTN").toUpperCase();
      const bb = Number(firstRec.big_blind || 1);
      const timestamp = String(gItems[gItems.length - 1].recorded_at || "");
      const source = String(gItems[gItems.length - 1].source || "mobile");
      const loadSpot = {
        hero_cards: heroCards,
        board_cards: deepestBoard,
        position,
        table_size: "6-max",
        num_opponents: Number(lastRec.num_opponents || 1),
        big_blind: bb,
        street: finalStreet,
        preflop_scenario: "auto",
        facing_raise: false,
        pot: Number(lastRec.pot || 0),
        bet_to_call: Number(lastRec.bet_to_call || 0),
        hand_history: [],
      };

      if (matchedHid && txtByHand.has(matchedHid)) {
        const realDecs = txtByHand.get(matchedHid);
        const realLast = realDecs[realDecs.length - 1];
        const realBoard = realLast.board_cards || deepestBoard;
        const realPos = String(realDecs[0].position || position).toUpperCase();
        const realBb = Number(realDecs[0].big_blind || bb);
        Object.assign(loadSpot, {
          board_cards: realBoard, position: realPos, big_blind: realBb,
          street: String(realLast.street || finalStreet).toUpperCase(),
          num_opponents: Number(realLast.num_opponents || 1),
          pot: Number(realLast.pot || 0), bet_to_call: Number(realLast.bet_to_call || 0),
        });
        handCards.push(_classifyHandMoneyJs({
          hand_key: gkey, spot_ids: spotIds, txt_hand_id: matchedHid,
          timestamp: timestamp || String(realLast.timestamp || ""),
          source, position: realPos, big_blind: realBb,
          hero_cards: heroCards, board_cards: realBoard,
          final_street: String(realLast.street || finalStreet).toUpperCase(),
          streets_played: [...new Set(realDecs.map((d) => String(d.street || "PREFLOP").toUpperCase()))],
          story_steps: storySteps,
          decisions: realDecs,
          net_usd: txtNetByHand.has(matchedHid) ? txtNetByHand.get(matchedHid) : null,
          is_pending: false,
          note: noteSet.join(" · "),
          load_spot: loadSpot,
        }));
        continue;
      }

      const synthDecs = [];
      let finalHasAction = false;
      gItems.forEach((it, sIdx) => {
        const r = it.recorded || {};
        const isLast = sIdx === gItems.length - 1;
        let uAct = String(r.user_action || "").trim().toUpperCase();
        if (!uAct && !isLast) {
          uAct = Number(r.bet_to_call || 0) > 1e-6 ? "CALL" : (String(r.recommended_action || "").toUpperCase() === "RAISE" ? "RAISE" : "CHECK");
        }
        if (isLast && ["FOLD", "CHECK", "CALL", "RAISE"].includes(uAct)) finalHasAction = true;
        if (["FOLD", "CHECK", "CALL", "RAISE"].includes(uAct)) {
          synthDecs.push({
            street: r.street || "PREFLOP",
            position: r.position || position,
            big_blind: Number(r.big_blind || bb),
            pot: Number(r.pot || 0),
            bet_to_call: Number(r.bet_to_call || 0),
            hero_action: uAct,
            hero_amount: uAct === "RAISE" ? r.recommended_size : (uAct === "CALL" ? r.bet_to_call : null),
            recommended_action: r.recommended_action || "CHECK",
            recommended_size: r.recommended_size,
            equity: Number(r.equity || 0),
            pot_odds: Number(r.pot_odds || 0),
            ev_call: Number(r.ev_call || 0),
            status: uAct === String(r.recommended_action || "").toUpperCase() ? "ok" : "leak",
            preflop_scenario: (String(r.street || "").toUpperCase() === "PREFLOP" && Number(r.bet_to_call || 0) <= 1e-6) ? "rfi" : "auto",
          });
        }
      });

      handCards.push(_classifyHandMoneyJs({
        hand_key: gkey, spot_ids: spotIds, txt_hand_id: null,
        timestamp, source, position, big_blind: bb,
        hero_cards: heroCards, board_cards: deepestBoard,
        final_street: finalStreet, streets_played: streetsPlayed,
        story_steps: storySteps,
        decisions: synthDecs,
        net_usd: null,
        is_pending: !finalHasAction,
        note: noteSet.join(" · "),
        load_spot: loadSpot,
      }));
    }

    return _aggregateEvaluatedHandsJs("app_hands", handCards);
  }

  function evaluateTxtSessionMoney(txtDecisions) {
    const byHand = new Map();
    const order = [];
    for (const td of (txtDecisions || [])) {
      const hid = String(td.hand_id || "").trim();
      if (!hid) continue;
      if (!byHand.has(hid)) { byHand.set(hid, []); order.push(hid); }
      byHand.get(hid).push(td);
    }
    const handCards = [];
    for (const hid of order) {
      const dlist = byHand.get(hid).slice().sort((a, b) =>
        (_STREET_ORDER_EVAL[String(a.street || "PREFLOP").toUpperCase()] || 0) -
        (_STREET_ORDER_EVAL[String(b.street || "PREFLOP").toUpperCase()] || 0)
      );
      const firstD = dlist[0], lastD = dlist[dlist.length - 1];
      const pos = String(firstD.position || "BTN").toUpperCase();
      const bb = Number(firstD.big_blind || 1);
      const finalSt = String(lastD.street || "PREFLOP").toUpperCase();
      const steps = [`Asiento ${pos}`];
      for (const d of dlist) {
        const st = String(d.street || "PREFLOP").toUpperCase();
        const act = String(d.hero_action || "").toUpperCase();
        const amt = d.hero_amount != null ? ` $${Number(d.hero_amount).toFixed(2)}` : "";
        steps.push(`${st}: ${_ACT_SHORT_EVAL[act] || act}${amt}`);
      }
      handCards.push(_classifyHandMoneyJs({
        hand_key: `gg_${hid}`, spot_ids: [], txt_hand_id: hid,
        timestamp: String(firstD.timestamp || ""),
        source: "ggpoker", position: pos, big_blind: bb,
        hero_cards: firstD.hero_cards || [], board_cards: lastD.board_cards || [],
        final_street: finalSt,
        streets_played: [...new Set(dlist.map((d) => String(d.street || "PREFLOP").toUpperCase()))],
        story_steps: steps.slice(0, 6),
        decisions: dlist,
        net_usd: lastD.hero_net_usd != null ? Number(lastD.hero_net_usd) : 0,
        is_pending: false,
        note: "",
        load_spot: {
          hero_cards: firstD.hero_cards || [], board_cards: lastD.board_cards || [],
          position: pos, table_size: lastD.table_size || "6-max",
          num_opponents: Number(lastD.num_opponents || 1), big_blind: bb,
          street: finalSt, preflop_scenario: lastD.preflop_scenario || "auto",
          facing_raise: Boolean(lastD.facing_raise),
          pot: Number(lastD.pot || 0), bet_to_call: Number(lastD.bet_to_call || 0),
          hand_history: lastD.hand_history || [],
        },
      }));
    }
    return _aggregateEvaluatedHandsJs("full_session", handCards);
  }

  function contrastRecordedSpots(recordedSpots, txtDecisions) {
    const ACT_ES = {
      FOLD: "Retirarse (Fold)",
      CHECK: "Pasar gratis (Check)",
      CALL: "Igualar (Call)",
      RAISE: "Subir / Apostar",
    };
    const fmtAct = (a) => ACT_ES[String(a || "").toUpperCase()] || String(a || "—");
    const normList = (arr) => (Array.isArray(arr) ? arr.map(normCardText).filter(Boolean) : []);
    const keyOf = (arr) => arr.slice().sort().join(",");
    const streetOf = (b, fb) => (b.length === 0 ? "PREFLOP" : b.length === 3 ? "FLOP" : b.length === 4 ? "TURN" : b.length === 5 ? "RIVER" : String(fb || "PREFLOP").toUpperCase());

    const normDecs = [];
    const exactIdx = new Map();
    const heroIdx = new Map();
    for (const d of (txtDecisions || [])) {
      const hc = normList(d.hero_cards);
      if (hc.length !== 2) continue;
      const bc = normList(d.board_cards);
      const st = String(d.street || streetOf(bc)).toUpperCase();
      const hk = keyOf(hc);
      const bk = keyOf(bc);
      const idx = normDecs.length;
      normDecs.push({ ...d, _hc: hc, _bc: bc, _hk: hk, _bk: bk, _st: st });
      const ek = `${hk}|${st}|${bk}`;
      if (!exactIdx.has(ek)) exactIdx.set(ek, []);
      exactIdx.get(ek).push(idx);
      if (!heroIdx.has(hk)) heroIdx.set(hk, []);
      heroIdx.get(hk).push(idx);
    }

    function scoreMatch(rec, dec) {
      let s = 0;
      if (String(rec.position || "").toUpperCase() === String(dec.position || "").toUpperCase()) s += 30;
      const rbb = Number(rec.big_blind || 1), dbb = Number(dec.big_blind || 1);
      if (rbb > 0 && dbb > 0 && Math.abs(rbb - dbb) / Math.max(rbb, dbb) <= 0.15) s += 20;
      const diff = Math.abs(Number(rec.pot || 0) - Number(dec.pot || 0)) + Math.abs(Number(rec.bet_to_call || 0) - Number(dec.bet_to_call || 0)) * 1.5;
      return s * 1000 - diff;
    }

    const usedExact = new Set();
    const items = [];
    let matchedExact = 0, matchedHandOnly = 0, unmatched = 0;
    let followedCount = 0, deviatedCount = 0, inputMismatchCount = 0, opponentsMismatchCount = 0, verdictChangedCount = 0;
    let recordedMobileCount = 0, recordedPcCount = 0;

    for (const spot of (recordedSpots || [])) {
      if (String(spot.source || "mobile").toLowerCase() === "mobile") recordedMobileCount++;
      else recordedPcCount++;
      const recHero = normList(spot.hero_cards);
      const recBoard = normList(spot.board_cards);
      const recStreet = String(spot.street || streetOf(recBoard)).toUpperCase();
      const recHkey = keyOf(recHero);
      const recBkey = keyOf(recBoard);
      const recAction = String(spot.recommended_action || "").toUpperCase();
      const recPos = String(spot.position || "").toUpperCase();
      const recPot = Number(spot.pot || 0);
      const recBet = Number(spot.bet_to_call || 0);
      const recBb = Number(spot.big_blind || 1);
      const recOpps = Number(spot.num_opponents || 1);

      let matchType = "unmatched";
      let matchedDec = null;
      const ek = `${recHkey}|${recStreet}|${recBkey}`;
      const exactCands = exactIdx.get(ek) || [];
      if (exactCands.length) {
        const unused = exactCands.filter((i) => !usedExact.has(i));
        const pool = unused.length ? unused : exactCands;
        let bestI = pool[0], bestS = scoreMatch(spot, normDecs[pool[0]]);
        for (let k = 1; k < pool.length; k++) {
          const sc = scoreMatch(spot, normDecs[pool[k]]);
          if (sc > bestS) { bestS = sc; bestI = pool[k]; }
        }
        usedExact.add(bestI);
        matchedDec = normDecs[bestI];
        matchType = "exact";
        matchedExact++;
      } else {
        const sameHero = heroIdx.get(recHkey) || [];
        const rSet = new Set(recBoard);
        const compat = sameHero.filter((i) => {
          const dSet = new Set(normDecs[i]._bc);
          const sub1 = [...rSet].every((c) => dSet.has(c));
          const sub2 = [...dSet].every((c) => rSet.has(c));
          return sub1 || sub2;
        });
        if (compat.length) {
          let bestI = compat[0], bestS = scoreMatch(spot, normDecs[compat[0]]);
          for (let k = 1; k < compat.length; k++) {
            const sc = scoreMatch(spot, normDecs[compat[k]]);
            if (sc > bestS) { bestS = sc; bestI = compat[k]; }
          }
          matchedDec = normDecs[bestI];
          matchType = "same_hand";
          matchedHandOnly++;
        } else {
          unmatched++;
        }
      }

      const recPayload = {
        hand_uid: deriveHandUid(spot),
        story_steps: Array.isArray(spot.story_steps) ? spot.story_steps : [],
        street: recStreet, position: recPos, hero_cards: recHero, board_cards: recBoard,
        pot: Math.round(recPot * 100) / 100, bet_to_call: Math.round(recBet * 100) / 100,
        big_blind: recBb, num_opponents: recOpps, recommended_action: recAction, recommended_size: spot.recommended_size ?? null,
        equity: Number(spot.equity || 0), pot_odds: Number(spot.pot_odds || 0), ev_call: Number(spot.ev_call || 0),
        user_action: spot.user_action || null, hand_category: spot.hand_category || "",
      };

      if (!matchedDec) {
        items.push({
          spot_id: spot.id || "",
          recorded_at: spot.recorded_at || "",
          source: spot.source || "mobile",
          note: spot.note || "",
          match_type: "unmatched",
          adherence: "unmatched",
          priority: 1,
          recorded: recPayload,
          txt: null,
          input_diffs: [],
          verdict_changed: false,
          summary_es: "Esta jugada solo está en tu grabación (aún no aparece en los .txt cargados o fue de otra mesa).",
        });
        continue;
      }

      const txtHeroAct = String(matchedDec.hero_action || "").toUpperCase();
      const txtRecAct = String(matchedDec.recommended_action || "").toUpperCase();
      const txtPos = String(matchedDec.position || "").toUpperCase();
      const txtPot = Number(matchedDec.pot || 0);
      const txtBet = Number(matchedDec.bet_to_call || 0);
      const txtBb = Number(matchedDec.big_blind || 1);
      const txtOpps = Number(matchedDec.num_opponents || 1);
      const tolBb = Math.max(txtBb, recBb, 0.02);

      const inputDiffs = [];
      let oppsMismatch = false;
      if (matchType === "exact") {
        if (recPos && txtPos && recPos !== txtPos) {
          inputDiffs.push(`Posición distinta: grabaste ${recPos}, pero en el .txt eras ${txtPos}.`);
        }
        if (recStreet !== "PREFLOP" && recOpps !== txtOpps) {
          oppsMismatch = true;
          inputDiffs.push(`Rivales distintos en el bote: pusiste ${recOpps}, pero en el .txt había ${txtOpps}.`);
        }
        if (Math.abs(recPot - txtPot) > Math.max(0.75 * tolBb, 0.30 * Math.max(txtPot, 0.01))) {
          inputDiffs.push(`Bote distinto: cargaste $${recPot.toFixed(2)}, pero el bote real en el .txt era $${txtPot.toFixed(2)}.`);
        }
        const isPfUnopenedArtifact = (
          recStreet === "PREFLOP" &&
          recBet <= 1e-6 &&
          Math.abs(txtBet - txtBb) <= Math.max(0.01, 0.15 * txtBb) &&
          txtPot <= (2.5 * txtBb + 0.02)
        );
        if (!isPfUnopenedArtifact && Math.abs(recBet - txtBet) > Math.max(0.50 * tolBb, 0.30 * Math.max(txtBet, 0.01))) {
          inputDiffs.push(`Apuesta distinta: pusiste $${recBet.toFixed(2)}, pero en el .txt te apostaron $${txtBet.toFixed(2)}.`);
        }
      } else {
        inputDiffs.push(`Misma mano en otra calle: grabaste ${recStreet} y en el .txt actuaste en ${matchedDec._st}.`);
      }

      const verdictChanged = Boolean(matchType === "exact" && recAction && txtRecAct && recAction !== txtRecAct);
      if (inputDiffs.length && matchType === "exact") inputMismatchCount++;
      if (oppsMismatch) opponentsMismatchCount++;
      if (verdictChanged) verdictChangedCount++;

      let adherence = "different_street";
      if (matchType === "exact") {
        if (txtHeroAct === recAction) { adherence = "followed"; followedCount++; }
        else { adherence = "deviated"; deviatedCount++; }
      }

      let summaryEs = "";
      let priority = 2;
      if (verdictChanged) {
        summaryEs = `Al cargar un dato distinto al .txt cambió la recomendación: con tus datos salía ${fmtAct(recAction)}, pero con los datos exactos del .txt era ${fmtAct(txtRecAct)} (hiciste ${fmtAct(txtHeroAct)}).`;
        priority = 5;
      } else if (adherence === "deviated") {
        summaryEs = `Te saliste del plan: la app recomendó ${fmtAct(recAction)}, pero en el .txt hiciste ${fmtAct(txtHeroAct)}.`;
        priority = 4;
      } else if (adherence === "followed") {
        summaryEs = inputDiffs.length
          ? `Seguiste la acción (${fmtAct(txtHeroAct)}), aunque algún dato cargado varió frente al .txt.`
          : `Ejecución limpia: cargaste bien el spot y en el .txt seguiste el plan (${fmtAct(txtHeroAct)}).`;
        priority = inputDiffs.length ? 3 : 2;
      } else {
        summaryEs = `Encontramos esta misma mano en el .txt (Mano #${matchedDec.hand_id || ""}) en calle ${matchedDec._st}, donde hiciste ${fmtAct(txtHeroAct)}.`;
        priority = 2;
      }

      items.push({
        spot_id: spot.id || "",
        recorded_at: spot.recorded_at || "",
        source: spot.source || "mobile",
        note: spot.note || "",
        match_type: matchType,
        adherence,
        priority,
        recorded: recPayload,
        txt: {
          hand_id: matchedDec.hand_id || "",
          timestamp: matchedDec.timestamp || "",
          street: matchedDec._st,
          position: txtPos,
          hero_cards: matchedDec._hc,
          board_cards: matchedDec._bc,
          pot: Math.round(txtPot * 100) / 100,
          bet_to_call: Math.round(txtBet * 100) / 100,
          big_blind: txtBb,
          num_opponents: txtOpps,
          hero_action: txtHeroAct,
          hero_amount: matchedDec.hero_amount ?? null,
          recommended_action: txtRecAct,
          recommended_size: matchedDec.recommended_size ?? null,
          equity: Number(matchedDec.equity || 0),
          pot_odds: Number(matchedDec.pot_odds || 0),
          ev_call: Number(matchedDec.ev_call || 0),
          hero_net_usd: matchedDec.hero_net_usd ?? null,
          status: matchedDec.status || "ok",
          note: matchedDec.note || "",
        },
        input_diffs: inputDiffs,
        verdict_changed: verdictChanged,
        summary_es: summaryEs,
      });
    }

    items.sort((a, b) => (b.priority - a.priority) || String(b.recorded_at).localeCompare(String(a.recorded_at)));
    const exactTotal = followedCount + deviatedCount;
    const adherencePct = exactTotal ? Math.round((followedCount / exactTotal) * 1000) / 10 : 0;

    const insightsEs = [];
    if (!(recordedSpots || []).length) {
      insightsEs.push("Activa «Grabar» arriba para ir guardando tus jugadas y luego contrastarlas aquí contra tus archivos .txt.");
    } else if (matchedExact === 0 && matchedHandOnly === 0) {
      insightsEs.push("Ninguna jugada grabada coincidió con los .txt cargados todavía. Sube el archivo .txt de esa sesión para ver el cruce.");
    } else {
      if (exactTotal > 0) {
        insightsEs.push(`En ${followedCount} de ${exactTotal} jugadas exactas (${adherencePct}%) hiciste en la mesa lo mismo que recomendó tu grabación.`);
      }
      if (deviatedCount > 0) {
        insightsEs.push(`En ${deviatedCount} jugada(s) te saliste del plan recomendado: revísalas primero arriba.`);
      }
      if (opponentsMismatchCount > 0) {
        insightsEs.push(`Alerta de rivales: en ${opponentsMismatchCount} jugada(s) postflop pusiste más rivales en el bote de los que había en el .txt (eso desploma tu probabilidad y te hace jugar pasivo).`);
      }
      if (verdictChangedCount > 0) {
        insightsEs.push(`Ojo con la captura: en ${verdictChangedCount} jugada(s), la diferencia de rivales/bote/apuesta/posición cambió el consejo respecto al .txt real.`);
      } else if (inputMismatchCount > 0) {
        insightsEs.push(`En ${inputMismatchCount} jugada(s) hubo una diferencia menor de datos al capturar, pero el consejo no cambió.`);
      }
    }

    return {
      summary: {
        total_recorded: (recordedSpots || []).length,
        recorded_mobile_count: recordedMobileCount,
        recorded_pc_count: recordedPcCount,
        total_txt_decisions: normDecs.length,
        matched_exact: matchedExact,
        matched_hand_only: matchedHandOnly,
        unmatched,
        followed_count: followedCount,
        deviated_count: deviatedCount,
        adherence_pct: adherencePct,
        input_mismatch_count: inputMismatchCount,
        opponents_mismatch_count: opponentsMismatchCount,
        verdict_changed_count: verdictChangedCount,
        insights_es: insightsEs,
      },
      items,
      money_eval: {
        app_hands: evaluateAppHandsMoney(items, normDecs),
        full_session: evaluateTxtSessionMoney(normDecs),
      },
    };
  }

  // --- Offline Client-Side River CFR+ Nash Solver with Exact 52-Card Removal, Node Locking & Size Compare ---
  const RIVER_LOCK_LABELS_ES = {
    none: "Equilibrio GTO puro (sin bloqueo)",
    nit: "Bloqueo Rival Nit (casi sin faroles en River)",
    recreational: "Bloqueo Rival Pagador (paga de más en River)",
    maniac: "Bloqueo Rival Maníaco (sobre-farolea el River)",
  };

  function buildRiverRangeJs(boardInts, rangeSpec, mustInclude, maxCombos) {
    const deadSet = new Set(boardInts);
    const rawCombos = expandVillainRange(rangeSpec, deadSet) || [];
    const riverFilter = { air_weight: 0.25, draw_weight: 0.35, underpair_weight: 0.30 };
    const replicated = weightCombosForBoard(rawCombos, boardInts, riverFilter);
    const counts = new Map();
    for (const [c1, c2] of replicated) {
      const a = c1 < c2 ? c1 : c2;
      const b = c1 < c2 ? c2 : c1;
      const key = a * 52 + b;
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    let maxCnt = 1;
    for (const v of counts.values()) if (v > maxCnt) maxCnt = v;
    const weighted = new Map();
    for (const [key, cnt] of counts.entries()) {
      const c1 = Math.floor(key / 52), c2 = key % 52;
      weighted.set(key, { c1, c2, key, weight: cnt / maxCnt });
    }
    let mustKey = null;
    if (mustInclude) {
      const h1 = cardToInt(mustInclude[0]), h2 = cardToInt(mustInclude[1]);
      if (deadSet.has(h1) || deadSet.has(h2) || h1 === h2) throw new Error("Cartas del Hero colisionan con el River.");
      const a = h1 < h2 ? h1 : h2, b = h1 < h2 ? h2 : h1;
      mustKey = a * 52 + b;
      weighted.set(mustKey, { c1: a, c2: b, key: mustKey, weight: 1.0 });
    }
    const b0 = boardInts[0], b1 = boardInts[1], b2 = boardInts[2], b3 = boardInts[3], b4 = boardInts[4];
    let evaluated = [];
    for (const cb of weighted.values()) {
      // Negate JS evaluate7 (higher=better) so ascending rank = strongest first, matching Python treys!
      const rank = -evaluate7(b0, b1, b2, b3, b4, cb.c1, cb.c2);
      evaluated.push({ ...cb, rank });
    }
    evaluated.sort((x, y) => (x.rank - y.rank) || (x.key - y.key));
    if (evaluated.length > maxCombos) {
      const step = evaluated.length / maxCombos;
      const picked = new Set();
      for (let i = 0; i < maxCombos; i++) picked.add(Math.floor(i * step));
      if (mustKey != null) {
        const idx = evaluated.findIndex((x) => x.key === mustKey);
        if (idx >= 0) picked.add(idx);
      }
      evaluated = [...picked].sort((a, b) => a - b).map((i) => evaluated[i]);
    }
    const totalW = evaluated.reduce((acc, c) => acc + c.weight, 0);
    if (totalW <= 0) throw new Error("Rango vacío en River.");
    return evaluated.map((c) => ({ ...c, weight: c.weight / totalW }));
  }

  function evalFoldEvJs(heroCombos, oppCombos, oppReach, payoff) {
    const out = new Float64Array(heroCombos.length);
    if (payoff === 0) return out;
    let total = 0;
    const byCard = new Float64Array(52);
    const byPair = new Map();
    for (let j = 0; j < oppCombos.length; j++) {
      const w = oppReach[j];
      if (w === 0) continue;
      const cb = oppCombos[j];
      total += w;
      byCard[cb.c1] += w;
      byCard[cb.c2] += w;
      byPair.set(cb.key, (byPair.get(cb.key) || 0) + w);
    }
    for (let i = 0; i < heroCombos.length; i++) {
      const cb = heroCombos[i];
      const validW = total - byCard[cb.c1] - byCard[cb.c2] + (byPair.get(cb.key) || 0);
      out[i] = validW * payoff;
    }
    return out;
  }

  function evalShowdownEvJs(heroCombos, oppCombos, oppReach, winPayoff, losePayoff) {
    const tiePayoff = 0.5 * (winPayoff + losePayoff);
    let totalSum = 0;
    const totalCard = new Float64Array(52);
    for (let j = 0; j < oppCombos.length; j++) {
      const w = oppReach[j];
      if (w === 0) continue;
      const cb = oppCombos[j];
      totalSum += w;
      totalCard[cb.c1] += w;
      totalCard[cb.c2] += w;
    }
    let strongerSum = 0;
    const strongerCard = new Float64Array(52);
    const nH = heroCombos.length, nO = oppCombos.length;
    const out = new Float64Array(nH);
    let hi = 0, oi = 0;
    while (hi < nH) {
      const r = heroCombos[hi].rank;
      while (oi < nO && oppCombos[oi].rank < r) {
        const w = oppReach[oi];
        if (w !== 0) {
          const oc = oppCombos[oi];
          strongerSum += w;
          strongerCard[oc.c1] += w;
          strongerCard[oc.c2] += w;
        }
        oi++;
      }
      let tieSum = 0;
      const tieCard = new Map();
      const tiePair = new Map();
      while (oi < nO && oppCombos[oi].rank === r) {
        const w = oppReach[oi];
        if (w !== 0) {
          const oc = oppCombos[oi];
          tieSum += w;
          tieCard.set(oc.c1, (tieCard.get(oc.c1) || 0) + w);
          tieCard.set(oc.c2, (tieCard.get(oc.c2) || 0) + w);
          tiePair.set(oc.key, (tiePair.get(oc.key) || 0) + w);
        }
        oi++;
      }
      const weakerSum = totalSum - strongerSum - tieSum;
      while (hi < nH && heroCombos[hi].rank === r) {
        const hc = heroCombos[hi];
        const c1 = hc.c1, c2 = hc.c2;
        const loseW = strongerSum - strongerCard[c1] - strongerCard[c2];
        const tc1 = tieCard.get(c1) || 0, tc2 = tieCard.get(c2) || 0;
        const tieW = tieSum - tc1 - tc2 + (tiePair.get(hc.key) || 0);
        const wc1 = totalCard[c1] - strongerCard[c1] - tc1;
        const wc2 = totalCard[c2] - strongerCard[c2] - tc2;
        const winW = weakerSum - wc1 - wc2;
        out[hi] = winW * winPayoff + loseW * losePayoff + tieW * tiePayoff;
        hi++;
      }
      if (tieSum !== 0) {
        strongerSum += tieSum;
        for (const [ci, cw] of tieCard.entries()) strongerCard[ci] += cw;
      }
    }
    return out;
  }

  function buildRiverLockedJs(combos, lockProfile, allowRaise) {
    const n = combos.length, denom = Math.max(1, n - 1);
    const betS = [], fbetS = [], fraS = [];
    for (let i = 0; i < n; i++) {
      const r = i / denom;
      if (lockProfile === "nit") {
        const pb = r <= 0.28 ? 0.90 : r <= 0.42 ? 0.25 : 0.03;
        betS.push([1 - pb, pb]);
        if (allowRaise) fbetS.push(r <= 0.14 ? [0.02, 0.48, 0.50] : r <= 0.34 ? [0.12, 0.85, 0.03] : [0.92, 0.07, 0.01]);
        else { const pc = r <= 0.30 ? 0.95 : r <= 0.42 ? 0.35 : 0.05; fbetS.push([1 - pc, pc]); }
        const pcr = r <= 0.18 ? 0.92 : 0.06;
        fraS.push([1 - pcr, pcr]);
      } else if (lockProfile === "recreational") {
        const pb = r <= 0.36 ? 0.86 : r <= 0.48 ? 0.20 : 0.05;
        betS.push([1 - pb, pb]);
        if (allowRaise) fbetS.push(r <= 0.16 ? [0.02, 0.58, 0.40] : r <= 0.72 ? [0.12, 0.86, 0.02] : [0.78, 0.20, 0.02]);
        else { const pc = r <= 0.68 ? 0.94 : r <= 0.80 ? 0.55 : 0.18; fbetS.push([1 - pc, pc]); }
        const pcr = r <= 0.40 ? 0.88 : 0.25;
        fraS.push([1 - pcr, pcr]);
      } else {
        const pb = r <= 0.40 ? 0.90 : r <= 0.62 ? 0.35 : 0.64;
        betS.push([1 - pb, pb]);
        if (allowRaise) fbetS.push(r <= 0.22 ? [0.02, 0.38, 0.60] : r <= 0.62 ? [0.18, 0.72, 0.10] : [0.55, 0.15, 0.30]);
        else { const pc = r <= 0.58 ? 0.92 : 0.32; fbetS.push([1 - pc, pc]); }
        const pcr = r <= 0.45 ? 0.85 : 0.22;
        fraS.push([1 - pcr, pcr]);
      }
    }
    return [betS, fbetS, fraS];
  }

  function solveRiverCfr(opts) {
    const t0 = performance.now();
    const heroNorm = (opts.hero_cards || []).map(normalizeCard);
    const boardNorm = (opts.board_cards || []).map(normalizeCard);
    if (heroNorm.length !== 2 || boardNorm.length !== 5) throw new Error("River CFR+ requiere 2 cartas propias y 5 en mesa.");
    const P = Math.max(0.01, Number(opts.pot || 10));
    const effStack = Number(opts.effective_stack) > 0 ? Number(opts.effective_stack) : Math.max(P * 1.8, 10);
    const B = Math.min(Number(opts.bet_size) > 0 ? Number(opts.bet_size) : Math.round(P * 0.66 * 100) / 100, effStack);
    const R = Math.min(Math.round(B * 2.5 * 100) / 100, effStack);
    const allowRaise = R > B + 0.05;
    const heroIsIp = opts.hero_is_ip !== false;
    const spotClean = String(opts.spot || "facing_bet").toLowerCase();
    const oopRange = opts.oop_range || "top 30%";
    const ipRange = opts.ip_range || "top 28%";
    const iterations = Math.max(40, Math.min(240, Number(opts.iterations || 120)));
    const maxCombos = Math.max(30, Math.min(84, Number(opts.max_combos || 68)));
    let lockClean = String(opts.villain_lock || "none").trim().toLowerCase();
    if (lockClean === "standard" || lockClean === "gto" || !lockClean) lockClean = "none";
    const trust = lockClean === "none" ? 0 : Math.max(0, Math.min(1, Number(opts.lock_trust ?? 1.0)));

    const boardInts = boardNorm.map(cardToInt);
    const oopCombos = buildRiverRangeJs(boardInts, oopRange, heroIsIp ? null : heroNorm, maxCombos);
    const ipCombos = buildRiverRangeJs(boardInts, ipRange, heroIsIp ? heroNorm : null, maxCombos);
    const nO = oopCombos.length, nI = ipCombos.length;
    const wO = oopCombos.map((c) => c.weight), wI = ipCombos.map((c) => c.weight);
    const nFb = allowRaise ? 3 : 2;

    const lockOop = lockClean !== "none" && heroIsIp;
    const lockIp = lockClean !== "none" && !heroIsIp;
    const [lkORoot, lkOFbet, lkOFra] = lockOop ? buildRiverLockedJs(oopCombos, lockClean, allowRaise) : [[], [], []];
    const [lkIChk, lkIFbet, lkIFra] = lockIp ? buildRiverLockedJs(ipCombos, lockClean, allowRaise) : [[], [], []];

    const mk = (n, k) => Array.from({ length: n }, () => new Array(k).fill(0));
    const regORoot = mk(nO, 2), sumORoot = mk(nO, 2);
    const regIChk = mk(nI, 2), sumIChk = mk(nI, 2);
    const regOFbet = mk(nO, nFb), sumOFbet = mk(nO, nFb);
    const regIFra = mk(nI, 2), sumIFra = mk(nI, 2);
    const regIFbet = mk(nI, nFb), sumIFbet = mk(nI, nFb);
    const regOFra = mk(nO, 2), sumOFra = mk(nO, 2);

    const rmPlus = (reg, k) => reg.map((row) => {
      let s = 0; for (let a = 0; a < k; a++) s += row[a];
      if (s > 1e-12) { const inv = 1 / s; return row.map((x) => x * inv); }
      return new Array(k).fill(1 / k);
    });
    const blend = (free, locked) => {
      if (trust >= 0.999) return locked;
      if (trust <= 0.001) return free;
      const om = 1 - trust;
      return free.map((row, idx) => row.map((v, a) => om * v + trust * locked[idx][a]));
    };

    const warmup = Math.max(8, Math.floor(iterations / 6));
    for (let it = 1; it <= iterations; it++) {
      const linW = it > warmup ? (it - warmup) : 0;
      let sORoot = rmPlus(regORoot, 2), sIChk = rmPlus(regIChk, 2);
      let sOFbet = rmPlus(regOFbet, nFb), sIFra = rmPlus(regIFra, 2);
      let sIFbet = rmPlus(regIFbet, nFb), sOFra = rmPlus(regOFra, 2);
      if (lockOop) { sORoot = blend(sORoot, lkORoot); sOFbet = blend(sOFbet, lkOFbet); sOFra = blend(sOFra, lkOFra); }
      if (lockIp) { sIChk = blend(sIChk, lkIChk); sIFbet = blend(sIFbet, lkIFbet); sIFra = blend(sIFra, lkIFra); }

      const ipCC = wI.map((w, j) => w * sIChk[j][0]);
      const ipCB = wI.map((w, j) => w * sIChk[j][1]);
      const ipFbf = wI.map((w, j) => w * sIFbet[j][0]);
      const ipFbc = wI.map((w, j) => w * sIFbet[j][1]);

      const evOFbC = evalShowdownEvJs(oopCombos, ipCombos, ipCB, P + B, -B);
      let evOFbR = new Float64Array(nO), evOFbet = new Float64Array(nO);
      let evOFraF = new Float64Array(nO), evOFraC = new Float64Array(nO), evOFraN = new Float64Array(nO);
      if (allowRaise) {
        const ipFrf = ipCB.map((w, j) => w * sIFra[j][0]);
        const ipFrc = ipCB.map((w, j) => w * sIFra[j][1]);
        const rf = evalFoldEvJs(oopCombos, ipCombos, ipFrf, P + B);
        const rc = evalShowdownEvJs(oopCombos, ipCombos, ipFrc, P + R, -R);
        for (let i = 0; i < nO; i++) {
          evOFbR[i] = rf[i] + rc[i];
          evOFbet[i] = sOFbet[i][1] * evOFbC[i] + sOFbet[i][2] * evOFbR[i];
        }
        const ipFbr = wI.map((w, j) => w * sIFbet[j][2]);
        evOFraF = evalFoldEvJs(oopCombos, ipCombos, ipFbr, -B);
        evOFraC = evalShowdownEvJs(oopCombos, ipCombos, ipFbr, P + R, -R);
        for (let i = 0; i < nO; i++) evOFraN[i] = sOFra[i][0] * evOFraF[i] + sOFra[i][1] * evOFraC[i];
      } else {
        for (let i = 0; i < nO; i++) evOFbet[i] = sOFbet[i][1] * evOFbC[i];
      }
      const evOChkSd = evalShowdownEvJs(oopCombos, ipCombos, ipCC, P, 0);
      const evOBetF = evalFoldEvJs(oopCombos, ipCombos, ipFbf, P);
      const evOBetC = evalShowdownEvJs(oopCombos, ipCombos, ipFbc, P + B, -B);

      for (let i = 0; i < nO; i++) {
        const chkEv = evOChkSd[i] + evOFbet[i];
        const betEv = evOBetF[i] + evOBetC[i] + evOFraN[i];
        const vR = sORoot[i][0] * chkEv + sORoot[i][1] * betEv;
        regORoot[i][0] = Math.max(0, regORoot[i][0] + chkEv - vR);
        regORoot[i][1] = Math.max(0, regORoot[i][1] + betEv - vR);
        const vFb = evOFbet[i];
        regOFbet[i][0] = Math.max(0, regOFbet[i][0] - vFb);
        regOFbet[i][1] = Math.max(0, regOFbet[i][1] + evOFbC[i] - vFb);
        if (allowRaise) {
          regOFbet[i][2] = Math.max(0, regOFbet[i][2] + evOFbR[i] - vFb);
          const vFr = evOFraN[i];
          regOFra[i][0] = Math.max(0, regOFra[i][0] + evOFraF[i] - vFr);
          regOFra[i][1] = Math.max(0, regOFra[i][1] + evOFraC[i] - vFr);
        }
        if (linW > 0) {
          const ro = wO[i] * linW;
          sumORoot[i][0] += ro * sORoot[i][0]; sumORoot[i][1] += ro * sORoot[i][1];
          const roc = ro * sORoot[i][0];
          sumOFbet[i][0] += roc * sOFbet[i][0]; sumOFbet[i][1] += roc * sOFbet[i][1];
          if (allowRaise) {
            sumOFbet[i][2] += roc * sOFbet[i][2];
            const rob = ro * sORoot[i][1];
            sumOFra[i][0] += rob * sOFra[i][0]; sumOFra[i][1] += rob * sOFra[i][1];
          }
        }
      }

      sORoot = rmPlus(regORoot, 2); sOFbet = rmPlus(regOFbet, nFb); sOFra = rmPlus(regOFra, 2);
      if (lockOop) { sORoot = blend(sORoot, lkORoot); sOFbet = blend(sOFbet, lkOFbet); sOFra = blend(sOFra, lkOFra); }

      const oopChk = wO.map((w, i) => w * sORoot[i][0]);
      const oopBet = wO.map((w, i) => w * sORoot[i][1]);
      const oopCF = oopChk.map((w, i) => w * sOFbet[i][0]);
      const oopCC = oopChk.map((w, i) => w * sOFbet[i][1]);
      const evIChkChk = evalShowdownEvJs(ipCombos, oopCombos, oopChk, P, 0);
      const evICbF = evalFoldEvJs(ipCombos, oopCombos, oopCF, P);
      const evICbC = evalShowdownEvJs(ipCombos, oopCombos, oopCC, P + B, -B);
      const evIFbC = evalShowdownEvJs(ipCombos, oopCombos, oopBet, P + B, -B);
      let evIFraF = new Float64Array(nI), evIFraC = new Float64Array(nI), evIFraN = new Float64Array(nI);
      let evIFbR = new Float64Array(nI), evIFbet = new Float64Array(nI);
      if (allowRaise) {
        const oopCR = oopChk.map((w, i) => w * sOFbet[i][2]);
        evIFraF = evalFoldEvJs(ipCombos, oopCombos, oopCR, -B);
        evIFraC = evalShowdownEvJs(ipCombos, oopCombos, oopCR, P + R, -R);
        for (let j = 0; j < nI; j++) evIFraN[j] = sIFra[j][0] * evIFraF[j] + sIFra[j][1] * evIFraC[j];
        const oopBF = oopBet.map((w, i) => w * sOFra[i][0]);
        const oopBC = oopBet.map((w, i) => w * sOFra[i][1]);
        const rf = evalFoldEvJs(ipCombos, oopCombos, oopBF, P + B);
        const rc = evalShowdownEvJs(ipCombos, oopCombos, oopBC, P + R, -R);
        for (let j = 0; j < nI; j++) {
          evIFbR[j] = rf[j] + rc[j];
          evIFbet[j] = sIFbet[j][1] * evIFbC[j] + sIFbet[j][2] * evIFbR[j];
        }
      } else {
        for (let j = 0; j < nI; j++) evIFbet[j] = sIFbet[j][1] * evIFbC[j];
      }

      for (let j = 0; j < nI; j++) {
        const betEv = evICbF[j] + evICbC[j] + evIFraN[j];
        const vIc = sIChk[j][0] * evIChkChk[j] + sIChk[j][1] * betEv;
        regIChk[j][0] = Math.max(0, regIChk[j][0] + evIChkChk[j] - vIc);
        regIChk[j][1] = Math.max(0, regIChk[j][1] + betEv - vIc);
        const vIfb = evIFbet[j];
        regIFbet[j][0] = Math.max(0, regIFbet[j][0] - vIfb);
        regIFbet[j][1] = Math.max(0, regIFbet[j][1] + evIFbC[j] - vIfb);
        if (allowRaise) {
          regIFbet[j][2] = Math.max(0, regIFbet[j][2] + evIFbR[j] - vIfb);
          const vIfr = evIFraN[j];
          regIFra[j][0] = Math.max(0, regIFra[j][0] + evIFraF[j] - vIfr);
          regIFra[j][1] = Math.max(0, regIFra[j][1] + evIFraC[j] - vIfr);
        }
        if (linW > 0) {
          const ri = wI[j] * linW;
          sumIChk[j][0] += ri * sIChk[j][0]; sumIChk[j][1] += ri * sIChk[j][1];
          sumIFbet[j][0] += ri * sIFbet[j][0]; sumIFbet[j][1] += ri * sIFbet[j][1];
          if (allowRaise) {
            sumIFbet[j][2] += ri * sIFbet[j][2];
            const rib = ri * sIChk[j][1];
            sumIFra[j][0] += rib * sIFra[j][0]; sumIFra[j][1] += rib * sIFra[j][1];
          }
        }
      }
    }

    const avgORoot = lockOop ? blend(rmPlus(sumORoot, 2), lkORoot) : rmPlus(sumORoot, 2);
    const avgIChk = lockIp ? blend(rmPlus(sumIChk, 2), lkIChk) : rmPlus(sumIChk, 2);
    const avgOFbet = lockOop ? blend(rmPlus(sumOFbet, nFb), lkOFbet) : rmPlus(sumOFbet, nFb);
    const avgIFra = lockIp ? blend(rmPlus(sumIFra, 2), lkIFra) : rmPlus(sumIFra, 2);
    const avgIFbet = lockIp ? blend(rmPlus(sumIFbet, nFb), lkIFbet) : rmPlus(sumIFbet, nFb);
    const avgOFra = lockOop ? blend(rmPlus(sumOFra, 2), lkOFra) : rmPlus(sumOFra, 2);

    const h1 = cardToInt(heroNorm[0]), h2 = cardToInt(heroNorm[1]);
    const heroKey = (h1 < h2 ? h1 : h2) * 52 + (h1 < h2 ? h2 : h1);
    const heroList = heroIsIp ? ipCombos : oopCombos;
    const heroIdx = heroList.findIndex((c) => c.key === heroKey);
    const condEv = (raw, mass) => mass > 1e-12 ? Math.round((raw / mass) * 100) / 100 : 0;

    const aIpCC = wI.map((w, j) => w * avgIChk[j][0]);
    const aIpCB = wI.map((w, j) => w * avgIChk[j][1]);
    const aIpFbf = wI.map((w, j) => w * avgIFbet[j][0]);
    const aIpFbc = wI.map((w, j) => w * avgIFbet[j][1]);
    const aOopChk = wO.map((w, i) => w * avgORoot[i][0]);
    const aOopBet = wO.map((w, i) => w * avgORoot[i][1]);

    let actionsOut = [];
    let spotLabel = "";
    if (spotClean === "root_oop" || (!heroIsIp && spotClean === "bet_or_check")) {
      const mass = evalFoldEvJs(oopCombos, ipCombos, wI, 1)[heroIdx];
      const oFbC = evalShowdownEvJs(oopCombos, ipCombos, aIpCB, P + B, -B);
      let oFbR = new Float64Array(nO), oFraEv = 0;
      if (allowRaise) {
        const rf = evalFoldEvJs(oopCombos, ipCombos, aIpCB.map((w, j) => w * avgIFra[j][0]), P + B);
        const rc = evalShowdownEvJs(oopCombos, ipCombos, aIpCB.map((w, j) => w * avgIFra[j][1]), P + R, -R);
        for (let i = 0; i < nO; i++) oFbR[i] = rf[i] + rc[i];
        const ipFbr = wI.map((w, j) => w * avgIFbet[j][2]);
        oFraEv = avgOFra[heroIdx][0] * evalFoldEvJs(oopCombos, ipCombos, ipFbr, -B)[heroIdx] +
                 avgOFra[heroIdx][1] * evalShowdownEvJs(oopCombos, ipCombos, ipFbr, P + R, -R)[heroIdx];
      }
      const chkEv = evalShowdownEvJs(oopCombos, ipCombos, aIpCC, P, 0)[heroIdx] + avgOFbet[heroIdx][1] * oFbC[heroIdx] + (allowRaise ? avgOFbet[heroIdx][2] * oFbR[heroIdx] : 0);
      const betEv = evalFoldEvJs(oopCombos, ipCombos, aIpFbf, P)[heroIdx] + evalShowdownEvJs(oopCombos, ipCombos, aIpFbc, P + B, -B)[heroIdx] + oFraEv;
      actionsOut = [
        { action: "CHECK", freq: Math.round(avgORoot[heroIdx][0] * 10000) / 10000, ev_usd: condEv(chkEv, mass) },
        { action: `BET $${B}`, freq: Math.round(avgORoot[heroIdx][1] * 10000) / 10000, ev_usd: condEv(betEv, mass) },
      ];
      spotLabel = "OOP en el River (primero en hablar)";
    } else if (spotClean === "ip_after_check" || (heroIsIp && spotClean === "bet_or_check")) {
      const mass = evalFoldEvJs(ipCombos, oopCombos, aOopChk, 1)[heroIdx];
      const chkEv = evalShowdownEvJs(ipCombos, oopCombos, aOopChk, P, 0)[heroIdx];
      let betEv = evalFoldEvJs(ipCombos, oopCombos, aOopChk.map((w, i) => w * avgOFbet[i][0]), P)[heroIdx] +
                  evalShowdownEvJs(ipCombos, oopCombos, aOopChk.map((w, i) => w * avgOFbet[i][1]), P + B, -B)[heroIdx];
      if (allowRaise) {
        const oopCR = aOopChk.map((w, i) => w * avgOFbet[i][2]);
        betEv += avgIFra[heroIdx][0] * evalFoldEvJs(ipCombos, oopCombos, oopCR, -B)[heroIdx] +
                 avgIFra[heroIdx][1] * evalShowdownEvJs(ipCombos, oopCombos, oopCR, P + R, -R)[heroIdx];
      }
      actionsOut = [
        { action: "CHECK", freq: Math.round(avgIChk[heroIdx][0] * 10000) / 10000, ev_usd: condEv(chkEv, mass) },
        { action: `BET $${B}`, freq: Math.round(avgIChk[heroIdx][1] * 10000) / 10000, ev_usd: condEv(betEv, mass) },
      ];
      spotLabel = "IP en el River (tras Check del rival)";
    } else if (spotClean === "facing_raise" && allowRaise) {
      if (heroIsIp) {
        const oopCR = aOopChk.map((w, i) => w * avgOFbet[i][2]);
        const mass = evalFoldEvJs(ipCombos, oopCombos, oopCR, 1)[heroIdx];
        actionsOut = [
          { action: "FOLD", freq: Math.round(avgIFra[heroIdx][0] * 10000) / 10000, ev_usd: condEv(evalFoldEvJs(ipCombos, oopCombos, oopCR, -B)[heroIdx], mass) },
          { action: `CALL $${Math.round((R - B) * 100) / 100}`, freq: Math.round(avgIFra[heroIdx][1] * 10000) / 10000, ev_usd: condEv(evalShowdownEvJs(ipCombos, oopCombos, oopCR, P + R, -R)[heroIdx], mass) },
        ];
      } else {
        const ipFbr = wI.map((w, j) => w * avgIFbet[j][2]);
        const mass = evalFoldEvJs(oopCombos, ipCombos, ipFbr, 1)[heroIdx];
        actionsOut = [
          { action: "FOLD", freq: Math.round(avgOFra[heroIdx][0] * 10000) / 10000, ev_usd: condEv(evalFoldEvJs(oopCombos, ipCombos, ipFbr, -B)[heroIdx], mass) },
          { action: `CALL $${Math.round((R - B) * 100) / 100}`, freq: Math.round(avgOFra[heroIdx][1] * 10000) / 10000, ev_usd: condEv(evalShowdownEvJs(oopCombos, ipCombos, ipFbr, P + R, -R)[heroIdx], mass) },
        ];
      }
      spotLabel = `Frente a Resubida en River ($${R})`;
    } else {
      if (heroIsIp) {
        const mass = evalFoldEvJs(ipCombos, oopCombos, aOopBet, 1)[heroIdx];
        const callEv = evalShowdownEvJs(ipCombos, oopCombos, aOopBet, P + B, -B)[heroIdx];
        actionsOut = [
          { action: "FOLD", freq: Math.round(avgIFbet[heroIdx][0] * 10000) / 10000, ev_usd: 0 },
          { action: `CALL $${B}`, freq: Math.round(avgIFbet[heroIdx][1] * 10000) / 10000, ev_usd: condEv(callEv, mass) },
        ];
        if (allowRaise) {
          const raiseEv = evalFoldEvJs(ipCombos, oopCombos, aOopBet.map((w, i) => w * avgOFra[i][0]), P + B)[heroIdx] +
                          evalShowdownEvJs(ipCombos, oopCombos, aOopBet.map((w, i) => w * avgOFra[i][1]), P + R, -R)[heroIdx];
          actionsOut.push({ action: `RAISE $${R}`, freq: Math.round(avgIFbet[heroIdx][2] * 10000) / 10000, ev_usd: condEv(raiseEv, mass) });
        }
      } else {
        const mass = evalFoldEvJs(oopCombos, ipCombos, aIpCB, 1)[heroIdx];
        const callEv = evalShowdownEvJs(oopCombos, ipCombos, aIpCB, P + B, -B)[heroIdx];
        actionsOut = [
          { action: "FOLD", freq: Math.round(avgOFbet[heroIdx][0] * 10000) / 10000, ev_usd: 0 },
          { action: `CALL $${B}`, freq: Math.round(avgOFbet[heroIdx][1] * 10000) / 10000, ev_usd: condEv(callEv, mass) },
        ];
        if (allowRaise) {
          const raiseEv = evalFoldEvJs(oopCombos, ipCombos, aIpCB.map((w, j) => w * avgIFra[j][0]), P + B)[heroIdx] +
                          evalShowdownEvJs(oopCombos, ipCombos, aIpCB.map((w, j) => w * avgIFra[j][1]), P + R, -R)[heroIdx];
          actionsOut.push({ action: `CHECK-RAISE $${R}`, freq: Math.round(avgOFbet[heroIdx][2] * 10000) / 10000, ev_usd: condEv(raiseEv, mass) });
        }
      }
      spotLabel = `Frente a apuesta en River ($${B} en bote $${P})`;
    }

    let sizeComparison = null;
    if (opts.compare_sizes && (spotClean === "root_oop" || spotClean === "ip_after_check" || spotClean === "bet_or_check")) {
      const cands = [
        ["33% bote", Math.round(Math.min(effStack, P * 0.33) * 100) / 100],
        ["66% bote", Math.round(Math.min(effStack, P * 0.66) * 100) / 100],
        ["100% bote", Math.round(Math.min(effStack, P) * 100) / 100],
      ];
      if (effStack > P * 1.15) cands.push(["All-in", Math.round(effStack * 100) / 100]);
      const seen = new Set();
      sizeComparison = [];
      for (const [lbl, cb] of cands) {
        if (cb <= 0 || seen.has(cb)) continue;
        seen.add(cb);
        const sub = solveRiverCfr({
          ...opts,
          bet_size: cb,
          iterations: 65,
          max_combos: Math.min(maxCombos, 54),
          compare_sizes: false,
        });
        const chkA = sub.actions.find((a) => a.action === "CHECK");
        const betA = sub.actions.find((a) => a.action.startsWith("BET"));
        const chkEv = chkA ? chkA.ev_usd : 0;
        const betEv = betA ? betA.ev_usd : chkEv;
        sizeComparison.push({
          label: lbl,
          bet_size_usd: cb,
          bet_freq: betA ? betA.freq : 0,
          bet_ev_usd: betEv,
          check_ev_usd: chkEv,
          ev_gain_usd: Math.round((betEv - chkEv) * 100) / 100,
        });
      }
      sizeComparison.sort((a, b) => b.bet_ev_usd - a.bet_ev_usd);
    }

    const betS = B / P;
    const alpha = betS / (1 + betS);
    const mdf = 1 - alpha;
    const postA = analyzePostflopHand(heroNorm, boardNorm);
    const blockers = analyzeBlockers(heroNorm, boardNorm, postA.rank_class);
    const bestAct = actionsOut.reduce((a, b) => (b.freq > a.freq ? b : a), actionsOut[0]);

    return {
      hero_cards: heroNorm,
      board_cards: boardNorm,
      spot_label: spotLabel,
      pot_usd: Math.round(P * 100) / 100,
      bet_size_usd: Math.round(B * 100) / 100,
      alpha: Math.round(alpha * 10000) / 10000,
      mdf: Math.round(mdf * 10000) / 10000,
      villain_lock: lockClean,
      lock_trust: trust,
      lock_label_es: RIVER_LOCK_LABELS_ES[lockClean] || RIVER_LOCK_LABELS_ES.none,
      recommended_action: bestAct ? bestAct.action : "CHECK",
      actions: actionsOut,
      size_comparison: sizeComparison,
      blockers,
      elapsed_ms: Math.round((performance.now() - t0) * 10) / 10,
    };
  }

  // --- Exact Software Button Order, Pre-Calculated Plan B & Hands-Free Spanish Voice Parser ---
  function buildButtonOrder({
    street,
    action,
    suggestedSize,
    suggestedLabel,
    pot,
    betToCall,
    bigBlind,
    isRfi = false,
    isVs3Bet = false,
  }) {
    const isAllin = Boolean(suggestedLabel && String(suggestedLabel).startsWith("All-in"));
    if (action === "FOLD") {
      return { headline_es: "RETÍRATE", button_label_es: "FOLD", pot_pct_bucket: null, bb_mult: null, spoken_short_es: "Retírate" };
    }
    if (action === "CHECK") {
      return { headline_es: "PASA GRATIS", button_label_es: "CHECK", pot_pct_bucket: null, bb_mult: null, spoken_short_es: "Pasa gratis" };
    }
    if (action === "CALL") {
      return {
        headline_es: isAllin ? "PAGA ALL-IN" : "PAGA",
        button_label_es: isAllin ? "CALL ALL-IN" : "CALL",
        pot_pct_bucket: null,
        bb_mult: null,
        spoken_short_es: isAllin ? "Paga todo" : "Paga",
      };
    }
    if (isAllin) {
      return { headline_es: "VE ALL-IN", button_label_es: "ALL-IN", pot_pct_bucket: 100, bb_mult: null, spoken_short_es: "Ve all in" };
    }
    if (street === "PREFLOP") {
      if (isRfi || betToCall <= 0) {
        const rawBb = (suggestedSize || 2.5 * bigBlind) / Math.max(bigBlind, 1e-6);
        const snappedBb = Math.round(rawBb * 2) / 2;
        const bbTxt = Math.abs(snappedBb - Math.round(snappedBb)) < 1e-6 ? String(Math.round(snappedBb)) : snappedBb.toFixed(1);
        return {
          headline_es: `PULSA ${bbTxt} BB`,
          button_label_es: `${bbTxt} BB`,
          pot_pct_bucket: null,
          bb_mult: snappedBb,
          spoken_short_es: `Pulsa ${bbTxt.replace(".5", " y medio")} ciegas`,
        };
      }
      const multTxt = isVs3Bet ? "2.5x" : "3x";
      return {
        headline_es: `SUBE ${multTxt}`,
        button_label_es: `SUBE ${multTxt}`,
        pot_pct_bucket: null,
        bb_mult: isVs3Bet ? 2.5 : 3.0,
        spoken_short_es: isVs3Bet ? "Sube dos y medio equis" : "Sube tres equis",
      };
    }
    if (betToCall <= 0) {
      const basePot = Math.max(pot, bigBlind, 1e-6);
      const ratio = (suggestedSize || 0.5 * basePot) / basePot;
      if (ratio >= 1.15) {
        const pctOver = Math.round((ratio * 100) / 5) * 5;
        return {
          headline_es: "PULSA BOTE+",
          button_label_es: `${pctOver}% BOTE`,
          pot_pct_bucket: 125,
          bb_mult: null,
          spoken_short_es: "Apuesta fuerte",
        };
      }
      const bucket = ratio < 0.36 ? 25 : ratio < 0.62 ? 50 : ratio < 0.88 ? 75 : 100;
      return {
        headline_es: `PULSA ${bucket}%`,
        button_label_es: `${bucket}% BOTE`,
        pot_pct_bucket: bucket,
        bb_mult: null,
        spoken_short_es: `Pulsa ${bucket}`,
      };
    }
    return {
      headline_es: "SUBE 3x",
      button_label_es: "SUBE 3x",
      pot_pct_bucket: 100,
      bb_mult: 3.0,
      spoken_short_es: "Sube tres equis",
    };
  }

  function formatPlanBPayload({ normalAction, normalEs, allinAction, allinEs, memoryEvent }) {
    let summaryEs, spokenEs, tone;
    if (normalAction === "FOLD" && allinAction === "FOLD") {
      summaryEs = "Si te resuben → FOLD";
      spokenEs = "Si resuben, retírate";
      tone = "fold";
    } else if (normalEs === allinEs) {
      summaryEs = `Si te resuben → ${normalEs}`;
      spokenEs = normalEs.includes("ALL-IN") || normalAction === "RAISE" ? "Si resuben, all in" : "Si resuben, paga";
      tone = normalAction === "RAISE" ? "raise" : "call";
    } else {
      summaryEs = `Si te resuben → ${normalEs} · (All-in: ${allinEs})`;
      spokenEs = normalAction === "RAISE" ? "Si resuben, resube" : normalAction === "CALL" ? "Si resuben, solo paga" : "Si resuben, retírate";
      tone = normalAction === "RAISE" ? "raise" : normalAction === "CALL" ? "call" : "fold";
    }
    return {
      normal_action: normalAction,
      normal_es: normalEs,
      allin_action: allinAction,
      allin_es: allinEs,
      summary_es: summaryEs,
      spoken_es: spokenEs,
      tone,
      memory_event: memoryEvent,
    };
  }

  function buildPreflopPlanB({
    action,
    suggestedLabel,
    canonical,
    pos,
    profile,
    lowConf,
    stackBb,
    isRfi,
    isVs3Bet,
    isVs5Bet,
  }) {
    const isAllin = Boolean(suggestedLabel && String(suggestedLabel).startsWith("All-in"));
    if (action !== "RAISE" || isAllin || isVs5Bet) return null;

    let allinAction = "FOLD", allinEs = "FOLD";
    if (FIVE_BET_SHOVE.has(canonical)) {
      allinAction = "RAISE";
      allinEs = "PAGA ALL-IN";
    } else if (
      (FIVE_BET_CALL_STD.has(canonical) && (profile === "standard" || profile === "recreational")) ||
      (FIVE_BET_CALL_MANIAC.has(canonical) && profile === "maniac" && !lowConf)
    ) {
      allinAction = "CALL";
      allinEs = "PAGA ALL-IN";
    }

    if (isVs3Bet || !isRfi) {
      const normAct = allinAction === "FOLD" ? "FOLD" : allinAction;
      const normEs = FIVE_BET_SHOVE.has(canonical) ? "VE ALL-IN" : allinEs;
      return formatPlanBPayload({ normalAction: normAct, normalEs: normEs, allinAction, allinEs, memoryEvent: "pf_5bet" });
    }

    const isIp = pos === "CO" || pos === "BTN";
    let fourBetSet, call3BetSet;
    if (profile === "nit" && !lowConf) {
      fourBetSet = FOUR_BET_NIT;
      call3BetSet = CALL_3BET_NIT;
    } else if (profile === "maniac" && !lowConf) {
      fourBetSet = FOUR_BET_MANIAC;
      call3BetSet = CALL_3BET_MANIAC;
    } else if (profile === "recreational") {
      fourBetSet = FOUR_BET_REC;
      call3BetSet = CALL_3BET_REC;
    } else {
      fourBetSet = (pos === "CO" || pos === "BTN" || pos === "SB") ? FOUR_BET_STD_LATE : FOUR_BET_STD_EARLY;
      call3BetSet = isIp ? CALL_3BET_STD_IP : CALL_3BET_STD_OOP;
    }

    let normalAction = "FOLD", normalEs = "FOLD";
    if (fourBetSet.has(canonical)) {
      normalAction = "RAISE";
      normalEs = stackBb <= 28 ? "VE ALL-IN" : "RESUBE (4-Bet)";
    } else if (stackBb <= 24 && !isIp && !["JJ", "TT", "AQs"].includes(canonical)) {
      normalAction = "FOLD";
      normalEs = "FOLD";
    } else if (call3BetSet.has(canonical)) {
      normalAction = "CALL";
      normalEs = "SOLO PAGA";
    }

    return formatPlanBPayload({ normalAction, normalEs, allinAction, allinEs, memoryEvent: "pf_3bet" });
  }

  function buildPostflopPlanB({
    street,
    action,
    suggestedLabel,
    analysis,
    isUnpairedAir,
    equity,
    profile,
    conf,
    raiseLevel,
  }) {
    const isAllin = Boolean(suggestedLabel && String(suggestedLabel).startsWith("All-in"));
    if (action !== "RAISE" || isAllin || raiseLevel >= 2 || !analysis) return null;

    let allinAction = "FOLD", allinEs = "FOLD";
    if (analysis.rank_class <= 6) {
      allinAction = "CALL";
      allinEs = "PAGA ALL-IN";
    } else if (analysis.rank_class === 7 && (profile !== "nit" || equity >= 0.76) && equity >= 0.68) {
      allinAction = "CALL";
      allinEs = "PAGA ALL-IN";
    } else if (street === "FLOP" && analysis.draw_outs >= 12 && equity >= 0.50) {
      allinAction = "CALL";
      allinEs = "PAGA ALL-IN";
    }

    let normalAction = "FOLD", normalEs = "FOLD";
    if (isUnpairedAir && !analysis.has_strong_draw) {
      normalAction = "FOLD"; normalEs = "FOLD";
    } else if (analysis.rank_class <= 6) {
      normalAction = "RAISE"; normalEs = "VE ALL-IN";
    } else if (analysis.rank_class === 7) {
      if (profile === "nit" && conf >= 0.70 && equity < 0.78) { normalAction = "CALL"; normalEs = "SOLO PAGA"; }
      else if (equity >= 0.74) { normalAction = "RAISE"; normalEs = "RESUBE / ALL-IN"; }
      else { normalAction = "CALL"; normalEs = "SOLO PAGA"; }
    } else if (street === "FLOP" && analysis.draw_outs >= 12 && equity >= 0.48) {
      normalAction = "RAISE"; normalEs = "VE ALL-IN";
    } else if (analysis.has_strong_draw && (street === "FLOP" || street === "TURN") && equity >= 0.35) {
      normalAction = "CALL"; normalEs = "SOLO PAGA";
    } else if (analysis.is_top_or_overpair) {
      if (profile === "nit" && conf >= 0.70) { normalAction = "FOLD"; normalEs = "FOLD"; }
      else if (equity >= 0.55) { normalAction = "CALL"; normalEs = "SOLO PAGA"; }
    }

    return formatPlanBPayload({
      normalAction,
      normalEs,
      allinAction,
      allinEs,
      memoryEvent: `${String(street).toLowerCase()}_raise`,
    });
  }

  const _VOICE_RANK_MAP = {
    as: "A", ases: "A", haz: "A", has: "A", ace: "A", a: "A",
    rey: "K", reyes: "K", ka: "K", kas: "K", k: "K", king: "K",
    dama: "Q", damas: "Q", reina: "Q", reinas: "Q", cu: "Q", q: "Q", queen: "Q",
    jota: "J", jotas: "J", jack: "J", j: "J",
    diez: "T", dieces: "T", dies: "T", "10": "T", t: "T",
    nueve: "9", nueves: "9", "9": "9",
    ocho: "8", ochos: "8", "8": "8",
    siete: "7", sietes: "7", "7": "7",
    seis: "6", seises: "6", "6": "6",
    cinco: "5", cincos: "5", "5": "5",
    cuatro: "4", cuatros: "4", "4": "4",
    tres: "3", treses: "3", "3": "3",
    dos: "2", doses: "2", "2": "2",
  };
  const _VOICE_SUIT_MAP = {
    pica: "s", picas: "s", espada: "s", espadas: "s", negra: "s", negro: "s",
    corazon: "h", corazones: "h", roja: "h", rojo: "h",
    diamante: "d", diamantes: "d", coco: "d", cocos: "d", rombo: "d", rombos: "d", azul: "d",
    trebol: "c", treboles: "c", flor: "c", flores: "c", verde: "c",
  };
  const _VOICE_FILLERS = new Set(["de", "del", "con", "y", "el", "la", "los", "las", "un", "una"]);
  const _VOICE_UNITS = {
    cero: 0, un: 1, uno: 1, una: 1, dos: 2, tres: 3, cuatro: 4,
    cinco: 5, seis: 6, siete: 7, ocho: 8, nueve: 9,
  };
  const _VOICE_10_29 = {
    diez: 10, dies: 10, once: 11, doce: 12, trece: 13, catorce: 14, quince: 15,
    dieciseis: 16, diecisiete: 17, dieciocho: 18, diecinueve: 19,
    veinte: 20, veintiun: 21, veintiuno: 21, veintidos: 22, veintitres: 23,
    veinticuatro: 24, veinticinco: 25, veintiseis: 26, veintisiete: 27,
    veintiocho: 28, veintinueve: 29,
  };
  const _VOICE_TENS = {
    treinta: 30, cuarenta: 40, cincuenta: 50, sesenta: 60,
    setenta: 70, ochenta: 80, noventa: 90,
  };
  const _VOICE_HUNDREDS = {
    cien: 100, ciento: 100, doscientos: 200, trescientos: 300, cuatrocientos: 400,
    quinientos: 500, seiscientos: 600, setecientos: 700, ochocientos: 800, novecientos: 900,
  };
  const _VOICE_POT_TRIGGERS = new Set(["bote", "pozo"]);
  const _VOICE_CALL_TRIGGERS = new Set(["call", "col", "cal", "pagar", "pago", "igualar", "cobran", "piden"]);
  const _VOICE_STACK_TRIGGERS = new Set(["stack", "estac", "caja", "tiene", "efectivo"]);
  const _VOICE_STACK_BB_UNITS = new Set(["ciegas", "ciega", "bb"]);
  const _VOICE_AMT_SKIP = new Set(["de", "del", "en", "a", "es", "son"]);
  const _VOICE_CURRENCY_WORDS = new Set(["dolar", "dolares", "ficha", "fichas"]);

  function _isVoiceCardStart(tokens, idx) {
    if (idx >= tokens.length) return false;
    if (!_VOICE_RANK_MAP[tokens[idx]]) return false;
    const n1 = tokens[idx + 1] || "";
    const n2 = tokens[idx + 2] || "";
    if (_VOICE_SUIT_MAP[n1]) return true;
    if ((n1 === "de" || n1 === "del") && _VOICE_SUIT_MAP[n2]) return true;
    return false;
  }

  function _readSpokenSub100(tokens, idx) {
    if (idx >= tokens.length || _isVoiceCardStart(tokens, idx)) return null;
    const tk = tokens[idx];
    if (/^\d+$/.test(tk)) {
      const v = parseInt(tk, 10);
      if (v <= 99) return { val: v, next: idx + 1 };
      return null;
    }
    if (Object.prototype.hasOwnProperty.call(_VOICE_UNITS, tk)) {
      return { val: _VOICE_UNITS[tk], next: idx + 1 };
    }
    if (Object.prototype.hasOwnProperty.call(_VOICE_10_29, tk)) {
      return { val: _VOICE_10_29[tk], next: idx + 1 };
    }
    if (Object.prototype.hasOwnProperty.call(_VOICE_TENS, tk)) {
      let val = _VOICE_TENS[tk];
      let next = idx + 1;
      if (
        tokens[next] === "y" &&
        next + 1 < tokens.length &&
        !_isVoiceCardStart(tokens, next + 1) &&
        Object.prototype.hasOwnProperty.call(_VOICE_UNITS, tokens[next + 1]) &&
        _VOICE_UNITS[tokens[next + 1]] > 0
      ) {
        val += _VOICE_UNITS[tokens[next + 1]];
        next += 2;
      }
      return { val, next };
    }
    return null;
  }

  function _readSpokenWholeInt(tokens, idx) {
    if (idx >= tokens.length || _isVoiceCardStart(tokens, idx)) return null;
    const tk = tokens[idx];
    if (/^\d+\.\d+$/.test(tk)) {
      return { val: parseFloat(tk), next: idx + 1, isLiteralFloat: true, hadHundreds: false };
    }
    if (/^\d+$/.test(tk)) {
      const v = parseInt(tk, 10);
      return { val: v, next: idx + 1, isLiteralFloat: false, hadHundreds: v >= 100 };
    }
    let total = 0;
    let cur = idx;
    let matched = false;
    let hadHundreds = false;

    if (tokens[cur] === "mil") {
      total += 1000;
      cur++;
      matched = true;
      hadHundreds = true;
    } else if (
      Object.prototype.hasOwnProperty.call(_VOICE_UNITS, tokens[cur]) &&
      _VOICE_UNITS[tokens[cur]] > 0 &&
      tokens[cur + 1] === "mil"
    ) {
      total += _VOICE_UNITS[tokens[cur]] * 1000;
      cur += 2;
      matched = true;
      hadHundreds = true;
    }

    if (cur < tokens.length && !_isVoiceCardStart(tokens, cur) && Object.prototype.hasOwnProperty.call(_VOICE_HUNDREDS, tokens[cur])) {
      total += _VOICE_HUNDREDS[tokens[cur]];
      cur++;
      matched = true;
      hadHundreds = true;
    }

    const sub = _readSpokenSub100(tokens, cur);
    if (sub && (!matched || sub.val > 0)) {
      total += sub.val;
      cur = sub.next;
      matched = true;
    }
    if (!matched) return null;
    return { val: total, next: cur, isLiteralFloat: false, hadHundreds };
  }

  function _readSpokenSingleDigit(tokens, idx) {
    if (idx >= tokens.length || _isVoiceCardStart(tokens, idx)) return null;
    const tk = tokens[idx];
    if (Object.prototype.hasOwnProperty.call(_VOICE_UNITS, tk)) return _VOICE_UNITS[tk];
    if (/^\d$/.test(tk)) return parseInt(tk, 10);
    return null;
  }

  function _readSpokenDecimalFrac(tokens, idx) {
    if (idx >= tokens.length || _isVoiceCardStart(tokens, idx)) return null;
    const tk = tokens[idx];
    if (/^\d+$/.test(tk)) {
      return { frac: parseFloat("0." + tk), next: idx + 1 };
    }
    const d0 = _readSpokenSingleDigit(tokens, idx);
    if (d0 !== null) {
      const d1 = _readSpokenSingleDigit(tokens, idx + 1);
      if (d0 === 0 || d1 !== null) {
        if (d0 === 0 && d1 === null) {
          const subAfterZero = _readSpokenSub100(tokens, idx + 1);
          if (subAfterZero && subAfterZero.val >= 10) {
            return { frac: parseFloat("0.0" + String(subAfterZero.val)), next: subAfterZero.next };
          }
        }
        let s = String(d0);
        let p = idx + 1;
        while (s.length < 3) {
          const dn = _readSpokenSingleDigit(tokens, p);
          if (dn === null) break;
          s += String(dn);
          p++;
        }
        return { frac: parseFloat("0." + s), next: p };
      }
      return { frac: d0 / 10, next: idx + 1 };
    }
    const sub = _readSpokenSub100(tokens, idx);
    if (sub) return { frac: sub.val / 100, next: sub.next };
    return null;
  }

  function _parseSpokenAmountAfterKw(tokens, afterKwIdx, allowFreeWord) {
    let p = afterKwIdx;
    while (p < tokens.length && _VOICE_AMT_SKIP.has(tokens[p])) p++;
    if (p >= tokens.length) return null;

    if (allowFreeWord && (tokens[p] === "gratis" || tokens[p] === "nada")) {
      return { val: 0, next: p + 1 };
    }
    if (tokens[p] === "medio" || tokens[p] === "media") {
      let nx = p + 1;
      if (_VOICE_CURRENCY_WORDS.has(tokens[nx])) nx++;
      return { val: 0.5, next: nx };
    }
    if (tokens[p] === "punto" || tokens[p] === "coma") {
      const df = _readSpokenDecimalFrac(tokens, p + 1);
      if (df) return { val: Math.round(df.frac * 1000) / 1000, next: df.next };
      return null;
    }

    const whole = _readSpokenWholeInt(tokens, p);
    if (!whole) return null;
    let val = whole.val;
    let cur = whole.next;

    if (_VOICE_CURRENCY_WORDS.has(tokens[cur])) cur++;
    if (tokens[cur] === "centavos" || tokens[cur] === "centavo") {
      return { val: Math.round((val / 100) * 1000) / 1000, next: cur + 1 };
    }

    if (!whole.isLiteralFloat) {
      if (tokens[cur] === "y" && (tokens[cur + 1] === "medio" || tokens[cur + 1] === "media")) {
        val += 0.5;
        cur += 2;
      } else if (tokens[cur] === "punto" || tokens[cur] === "coma" || tokens[cur] === "con") {
        const df = _readSpokenDecimalFrac(tokens, cur + 1);
        if (df) {
          val += df.frac;
          cur = df.next;
        }
      } else if (!whole.hadHundreds && val < 100) {
        const subCents = _readSpokenSub100(tokens, cur);
        if (subCents && subCents.val >= 10 && subCents.val <= 99) {
          val += subCents.val / 100;
          cur = subCents.next;
        } else if (val === 0 && subCents && subCents.val >= 1 && subCents.val <= 9) {
          const df0 = _readSpokenDecimalFrac(tokens, cur);
          if (df0) {
            val += df0.frac;
            cur = df0.next;
          }
        }
      }
    }
    if (_VOICE_CURRENCY_WORDS.has(tokens[cur])) cur++;
    return { val: Math.round(val * 1000) / 1000, next: cur };
  }

  const _VOICE_BET_VERBS = new Set(["subio", "subieron", "aposto", "apostaron", "abrio", "abrieron"]);
  const _VOICE_RERAISE_VERBS = new Set(["resubio", "resubieron"]);
  const _VOICE_PCT_SKIP = new Set(["a", "al", "un", "el", "de", "del"]);

  function _parseSpokenPercentAt(tokens, startIdx) {
    let p = startIdx;
    const hadEl = tokens[p] === "el" || tokens[p] === "al";
    while (p < tokens.length && _VOICE_PCT_SKIP.has(tokens[p])) p++;
    if (p >= tokens.length || _isVoiceCardStart(tokens, p)) return null;

    if (tokens[p] === "medio" && tokens[p + 1] === "bote") return { pct: 50, next: p + 2 };
    if (tokens[p] === "tercio") {
      let nx = p + 1;
      if ((tokens[nx] === "de" || tokens[nx] === "del") && tokens[nx + 1] === "bote") nx += 2;
      else if (tokens[nx] === "bote") nx += 1;
      return { pct: 33, next: nx };
    }
    if (tokens[p] === "dos" && tokens[p + 1] === "tercios") {
      let nx = p + 2;
      if ((tokens[nx] === "de" || tokens[nx] === "del") && tokens[nx + 1] === "bote") nx += 2;
      return { pct: 66, next: nx };
    }
    if (tokens[p] === "tres" && tokens[p + 1] === "cuartos") {
      let nx = p + 2;
      if ((tokens[nx] === "de" || tokens[nx] === "del") && tokens[nx + 1] === "bote") nx += 2;
      return { pct: 75, next: nx };
    }
    if (tokens[p] === "bote" && tokens[p + 1] === "entero") return { pct: 100, next: p + 2 };
    if (tokens[p] === "bote" && hadEl) return { pct: 100, next: p + 1 };
    if (tokens[p] === "doble") return { pct: 100, next: p + 1 };
    if (tokens[p] === "triple") return { pct: 200, next: p + 1 };

    const litPct = tokens[p].match(/^(\d+(?:\.\d+)?)%$/);
    if (litPct) return { pct: parseFloat(litPct[1]), next: p + 1 };

    const whole = _readSpokenWholeInt(tokens, p);
    if (whole && whole.val > 0 && whole.val <= 500) {
      if (tokens[whole.next] === "%") return { pct: whole.val, next: whole.next + 1 };
      if (tokens[whole.next] === "por" && tokens[whole.next + 1] === "ciento") {
        return { pct: whole.val, next: whole.next + 2 };
      }
    }
    return null;
  }

  function _extractSequentialBetEvents(rawTokens, consumed) {
    const events = [];
    const mark = (from, to) => { for (let k = from; k < to; k++) consumed[k] = true; };
    let ti = 0;
    while (ti < rawTokens.length) {
      if (consumed[ti]) { ti++; continue; }
      let p = ti;
      if ((rawTokens[p] === "y" || rawTokens[p] === "que") && p + 1 < rawTokens.length && !consumed[p + 1]) {
        p++;
      }
      if (p >= rawTokens.length || consumed[p]) { ti++; continue; }

      // A) "dos pagaron / igualaron"
      if (rawTokens[p] === "dos" && (rawTokens[p + 1] === "pagaron" || rawTokens[p + 1] === "igualaron")) {
        events.push({ kind: "call", callers: 2 });
        mark(ti, p + 2);
        ti = p + 2;
        continue;
      }

      // B) "[el]? otro [rival]? ..."
      let q = p;
      if (rawTokens[q] === "el" && rawTokens[q + 1] === "otro") q++;
      if (rawTokens[q] === "otro") {
        let vIdx = q + 1;
        if (rawTokens[vIdx] === "rival") vIdx++;
        const vw = rawTokens[vIdx] || "";
        if (vw === "pago" || vw === "igualo") {
          events.push({ kind: "call", callers: 1 });
          mark(ti, vIdx + 1);
          ti = vIdx + 1;
          continue;
        }
        if (vw === "fue" && rawTokens[vIdx + 1] === "all" && rawTokens[vIdx + 2] === "in") {
          events.push({ kind: "other_allin" });
          mark(ti, vIdx + 3);
          ti = vIdx + 3;
          continue;
        }
        if (_VOICE_BET_VERBS.has(vw) || _VOICE_RERAISE_VERBS.has(vw)) {
          const pctRes = _parseSpokenPercentAt(rawTokens, vIdx + 1);
          if (pctRes) {
            events.push({ kind: "raise_pct", pct: pctRes.pct });
            mark(ti, pctRes.next);
            ti = pctRes.next;
            continue;
          }
          const amtRes = _parseSpokenAmountAfterKw(rawTokens, vIdx + 1, false);
          if (amtRes) {
            events.push({ kind: "raise_amt", amount: amtRes.val });
            mark(ti, amtRes.next);
            ti = amtRes.next;
            continue;
          }
          events.push({ kind: "raise_pct", pct: 75 });
          mark(ti, vIdx + 1);
          ti = vIdx + 1;
          continue;
        }
      }

      // C) "(uno | un rival) (pago | igualo)"
      if (
        (rawTokens[p] === "uno" && (rawTokens[p + 1] === "pago" || rawTokens[p + 1] === "igualo")) ||
        (rawTokens[p] === "un" && rawTokens[p + 1] === "rival" && (rawTokens[p + 2] === "pago" || rawTokens[p + 2] === "igualo"))
      ) {
        const endIdx = rawTokens[p] === "uno" ? p + 2 : p + 3;
        events.push({ kind: "call", callers: 1 });
        mark(ti, endIdx);
        ti = endIdx;
        continue;
      }

      // D) "[me]? (resubio | resubieron) <pct | amt>" (only when followed by explicit pct or amount!)
      let rIdx = p;
      if (rawTokens[rIdx] === "me" && _VOICE_RERAISE_VERBS.has(rawTokens[rIdx + 1])) rIdx++;
      if (_VOICE_RERAISE_VERBS.has(rawTokens[rIdx])) {
        const pctRes = _parseSpokenPercentAt(rawTokens, rIdx + 1);
        if (pctRes) {
          events.push({ kind: "raise_pct", pct: pctRes.pct });
          mark(ti, pctRes.next);
          ti = pctRes.next;
          continue;
        }
        const amtRes = _parseSpokenAmountAfterKw(rawTokens, rIdx + 1, false);
        if (amtRes) {
          events.push({ kind: "raise_amt", amount: amtRes.val });
          mark(ti, amtRes.next);
          ti = amtRes.next;
          continue;
        }
      }

      // E) Primary bet/raise: "[uno | un rival | el rival | me]? (subio|subieron|aposto|apostaron|abrio) <pct | amt>"
      let bIdx = p;
      if (rawTokens[bIdx] === "uno" || rawTokens[bIdx] === "me") {
        if (_VOICE_BET_VERBS.has(rawTokens[bIdx + 1])) bIdx += 1;
      } else if ((rawTokens[bIdx] === "un" || rawTokens[bIdx] === "el") && rawTokens[bIdx + 1] === "rival") {
        if (_VOICE_BET_VERBS.has(rawTokens[bIdx + 2])) bIdx += 2;
      }
      if (_VOICE_BET_VERBS.has(rawTokens[bIdx])) {
        const pctRes = _parseSpokenPercentAt(rawTokens, bIdx + 1);
        if (pctRes) {
          events.push({ kind: "bet_pct", pct: pctRes.pct });
          mark(ti, pctRes.next);
          ti = pctRes.next;
          continue;
        }
        const amtRes = _parseSpokenAmountAfterKw(rawTokens, bIdx + 1, false);
        if (amtRes) {
          events.push({ kind: "bet_amt", amount: amtRes.val });
          mark(ti, amtRes.next);
          ti = amtRes.next;
          continue;
        }
      }

      ti++;
    }
    return events;
  }

  function parseVoiceCommand(rawText) {
    const clean = String(rawText || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/(\d)[.,](\d)/g, "$1.$2")
      .replace(/[^a-z0-9%.]+/g, " ")
      .replace(/\s*\.\s*/g, (m, off, s) => (/\d/.test(s[off - 1] || "") && /\d/.test(s[off + m.length] || "") ? "." : " "))
      .replace(/\s+/g, " ")
      .trim();

    const out = {
      raw: rawText || "",
      clean,
      resetHand: false,
      passHand: false,
      clearBoard: false,
      undoCard: false,
      undoStep: false,
      fixLastRank: null,
      heroAction: null,
      betEvents: [],
      seats: null,
      position: null,
      opponents: null,
      potAmount: null,
      callAmount: null,
      stackBB: null,
      stackAmount: null,
      actionIntent: null, // "free" | "raise" | "reraise" | "allin" | "p25" | "p50" | "p75" | "p100"
      profile: null,
      autoPairRank: null,
      autoCombo: null, // { r1, r2, suited: boolean }
      cards: [],
    };
    if (!clean) return out;

    let workClean = clean;
    const mFix = workClean.match(/\b(?:no\s+)?(?:era|es|cambia\s+a)\s+(?:un\s+|una\s+|la\s+|el\s+)?(as|a|ka|rey|dama|reina|cu|jota|diez)\b/);
    if (mFix) {
      out.fixLastRank = _VOICE_RANK_MAP[mFix[1]] || null;
      workClean = workClean.replace(mFix[0], " ").replace(/\s+/g, " ").trim();
    }

    const cleanNoHeadsUp = workClean.replace(/\bmano a mano\b/g, "heads_up");
    if (/\b(mano|nueva|otra mano|mano nueva|reiniciar)\b/.test(cleanNoHeadsUp) && !/\bsiguiente mano\b/.test(cleanNoHeadsUp)) {
      out.resetHand = true;
    }
    if (/\b(yo pague|\bpague\b|yo iguale)\b/.test(workClean)) out.heroAction = "CALL";
    else if (/\b(yo subi|\bsubi\b|yo aposte)\b/.test(workClean)) out.heroAction = "RAISE";
    else if (/\b(yo pase)\b/.test(workClean)) out.heroAction = "CHECK";
    else if (/\b(yo me retire|me retire|foldee)\b/.test(workClean)) out.heroAction = "FOLD";

    if (/\b(paso|pase|siguiente mano|foldee|me retire)\b/.test(workClean) && !/\byo pase\b/.test(workClean)) out.passHand = true;
    if (/\b(limpiar mesa|limpia mesa|borrar mesa)\b/.test(workClean)) out.clearBoard = true;
    if (/\b(borra eso|borrar eso|quita eso|quitar eso|deshacer paso|corrige eso)\b/.test(workClean)) {
      out.undoStep = true;
    }
    if (!out.clearBoard && !out.undoStep && !/\bborrar memoria\b/.test(workClean) && /\b(borrar ultima|borrar carta|quitar carta|borrar|atras|deshacer)\b/.test(workClean)) {
      out.undoCard = true;
    }

    // Extract "bote <num>", "call <num>", and sequential opponent betEvents first so amounts never trigger % presets or cards
    const rawTokens = workClean.split(/\s+/).filter(Boolean);
    const consumed = new Array(rawTokens.length).fill(false);
    for (let ti = 0; ti < rawTokens.length; ti++) {
      if (consumed[ti]) continue;
      const w = rawTokens[ti];
      if (_VOICE_POT_TRIGGERS.has(w) && rawTokens[ti + 1] !== "entero") {
        const parsedPot = _parseSpokenAmountAfterKw(rawTokens, ti + 1, false);
        if (parsedPot) {
          out.potAmount = parsedPot.val;
          for (let c = ti; c < parsedPot.next; c++) consumed[c] = true;
          if (rawTokens[parsedPot.next] === "y" && _VOICE_CALL_TRIGGERS.has(rawTokens[parsedPot.next + 1])) {
            consumed[parsedPot.next] = true;
          }
          ti = parsedPot.next - 1;
          continue;
        }
      }
      if (_VOICE_CALL_TRIGGERS.has(w)) {
        const parsedCall = _parseSpokenAmountAfterKw(rawTokens, ti + 1, true);
        if (parsedCall) {
          out.callAmount = parsedCall.val;
          for (let c = ti; c < parsedCall.next; c++) consumed[c] = true;
          if (rawTokens[parsedCall.next] === "y" && _VOICE_POT_TRIGGERS.has(rawTokens[parsedCall.next + 1])) {
            consumed[parsedCall.next] = true;
          }
          ti = parsedCall.next - 1;
          continue;
        }
      }
      const isStackTwoWord = (w === "le" || w === "me") && (rawTokens[ti + 1] === "queda" || rawTokens[ti + 1] === "quedan");
      const isStackSingle = _VOICE_STACK_TRIGGERS.has(w);
      let isQuedanCiegas = false;
      if (w === "quedan") {
        const probe = _parseSpokenAmountAfterKw(rawTokens, ti + 1, false);
        if (probe && probe.val >= 5 && _VOICE_STACK_BB_UNITS.has(rawTokens[probe.next])) {
          isQuedanCiegas = true;
        }
      }
      if (isStackSingle || isStackTwoWord || isQuedanCiegas) {
        const kwEnd = isStackTwoWord ? ti + 2 : ti + 1;
        const parsedStack = _parseSpokenAmountAfterKw(rawTokens, kwEnd, false);
        if (parsedStack && parsedStack.val > 0) {
          let endIdx = parsedStack.next;
          if (_VOICE_STACK_BB_UNITS.has(rawTokens[endIdx])) {
            out.stackBB = parsedStack.val;
            endIdx++;
          } else {
            out.stackAmount = parsedStack.val;
          }
          for (let c = ti; c < endIdx; c++) consumed[c] = true;
          ti = endIdx - 1;
          continue;
        }
      }
    }

    out.betEvents = _extractSequentialBetEvents(rawTokens, consumed);

    const remTokens = rawTokens.filter((_, idx) => !consumed[idx]);
    const remClean = remTokens.join(" ");

    // Active opponents remaining in hand (1 / 2 / 3+)
    if (
      /\b(un rival|1 rival|solo un rival|hay un rival|solo hay un rival|uno rival|mano a mano|uno contra uno|rival 1|rival uno|rivales 1|rivales uno|queda uno|queda 1|quedan uno|quedan 1|queda un rival|quede contra uno|quede con uno|somos dos|somos 2|contra uno|contra 1|contra un rival|quedamos dos|quedamos 2)\b/.test(remClean)
    ) {
      out.opponents = 1;
    } else if (
      /\b(dos rivales|2 rivales|hay dos rivales|hay 2 rivales|tengo dos rivales|tengo 2 rivales|contra dos rivales|somos tres|somos 3|tres en la mano|rival 2|rival dos|rivales 2|rivales dos|quedan dos|quedan 2|quedan dos rivales|quedan 2 rivales|contra dos|contra 2|quedamos tres|quedamos 3)\b/.test(remClean)
    ) {
      out.opponents = 2;
    } else if (
      /\b(tres rivales|3 rivales|hay tres rivales|hay 3 rivales|tengo tres rivales|somos cuatro|somos 4|cuatro rivales|4 rivales|hay cuatro rivales|cinco rivales|5 rivales|varios rivales|hay varios rivales|multibote|rival 3|rival tres|rivales 3|rivales tres|rivales 4|rivales cuatro|rivales 5|rivales cinco|quedan tres|quedan 3|quedan cuatro|quedan 4|quedan cinco|quedan 5|quedan tres rivales|quedan cuatro rivales|contra tres|contra 3|contra cuatro|contra 4|quedamos cuatro|quedamos 4|quedamos cinco)\b/.test(remClean)
    ) {
      out.opponents = 3;
    }

    // Seated players at table (4 / 5 / 6) — guarded against "quedan/quedamos X jugadores"
    const cleanForSeats = remClean.replace(/\b(?:quedan|quedamos|contra)\s+(?:4|5|6|cuatro|cinco|seis)\s+(?:jugadores|personas)\b/g, "");
    const mSeats = cleanForSeats.match(/\b(?:mesa de |somos |hay )?(4|5|6|cuatro|cinco|seis)\s+(?:jugadores|personas)\b/) ||
                   cleanForSeats.match(/\bmesa de\s+(4|5|6|cuatro|cinco|seis)\b/);
    if (mSeats) {
      const w = mSeats[1];
      out.seats = w === "4" || w === "cuatro" ? 4 : w === "5" || w === "cinco" ? 5 : 6;
    }

    // Position
    if (/\b(antes del boton|antes de d|corte|cutoff|\bco\b)\b/.test(remClean)) out.position = "CO";
    else if (/\b(estoy en boton|soy boton|boton|dealer|\bbtn\b)\b/.test(remClean)) out.position = "BTN";
    else if (/\b(soy ciega grande|estoy en ciega grande|ciega grande|\bbb\b)\b/.test(remClean)) out.position = "BB";
    else if (/\b(soy ciega chica|ciega chica|ciega pequena|\bsb\b)\b/.test(remClean)) out.position = "SB";
    else if (/\b(posicion media|asiento medio|\bmedio\b|\bmp\b)\b/.test(remClean)) out.position = "MP";
    else if (/\b(primero en hablar|hablo de primero|\bprimero\b|\butg\b)\b/.test(remClean)) out.position = "UTG";

    // Rival profile override
    if (/\b(rival pagador|pagador|fish)\b/.test(remClean)) out.profile = "recreational";
    else if (/\b(rival loco|maniaco|loco)\b/.test(remClean)) out.profile = "maniac";
    else if (/\b(rival cerrado|cerrado|nit)\b/.test(remClean)) out.profile = "nit";
    else if (/\b(rival normal)\b/.test(remClean)) out.profile = "standard";

    // Betting situation / percentages (only evaluated on non-amount tokens!)
    if (/\b(all in|allin|olin|todo adentro|fue all in)\b/.test(remClean)) out.actionIntent = "allin";
    else if (/\b(me resubieron|me subieron|resubieron|resubida|check raise|tres bet|3 bet)\b/.test(remClean)) out.actionIntent = "reraise";
    else if (/\b(veinticinco|25%|25 por ciento|apuesta chica)\b/.test(remClean)) out.actionIntent = "p25";
    else if (/\b(setenta y cinco|75%|75 por ciento|apuesta fuerte)\b/.test(remClean)) out.actionIntent = "p75";
    else if (/\b(cien por ciento|100%|bote entero)\b/.test(remClean)) out.actionIntent = "p100";
    else if (/\b(cincuenta|50%|50 por ciento|medio bote|apuesta media)\b/.test(remClean)) out.actionIntent = "p50";
    else if (/\b(nadie subio|nadie aposto|\bnadie\b|pasaron|me toca gratis|gratis)\b/.test(remClean)) out.actionIntent = "free";
    else if (/\b(rival subio|subieron|una subida|aposto)\b/.test(remClean)) out.actionIntent = "raise";

    // Card extraction (requires explicit Suit or explicit Pair/Suited/Offsuit cue so bare numbers never misfire)
    const tokens = remTokens;
    const seen = new Set();
    const pushCard = (r, s) => {
      if (!r || !s) return;
      const code = r + s;
      if (!seen.has(code)) {
        seen.add(code);
        out.cards.push(code);
      }
    };

    let i = 0;
    while (i < tokens.length) {
      const tk = tokens[i];
      // Pattern A: "par (de)? [las/los]? <rank> [<suit1> (y|con)? <suit2>]"
      if (tk === "par" || tk === "pareja") {
        let j = i + 1;
        while (j < tokens.length && _VOICE_FILLERS.has(tokens[j])) j++;
        const r = _VOICE_RANK_MAP[tokens[j]];
        if (r) {
          let k = j + 1;
          while (k < tokens.length && _VOICE_FILLERS.has(tokens[k])) k++;
          const s1 = _VOICE_SUIT_MAP[tokens[k]];
          if (s1) {
            pushCard(r, s1);
            let m = k + 1;
            while (m < tokens.length && _VOICE_FILLERS.has(tokens[m])) m++;
            const s2 = _VOICE_SUIT_MAP[tokens[m]];
            if (s2 && s2 !== s1) {
              pushCard(r, s2);
              i = m + 1;
              continue;
            }
            i = k + 1;
            continue;
          }
          out.autoPairRank = r;
          i = j + 1;
          continue;
        }
      }

      const r1 = _VOICE_RANK_MAP[tk];
      if (r1) {
        // Guard against "5 jugadores", "2 rivales", "25 por ciento", etc.
        const nextRaw = tokens[i + 1] || "";
        if (["jugadores", "personas", "rivales", "rival", "por", "ciegas", "bb"].includes(nextRaw)) {
          i += 2;
          continue;
        }
        let j = i + 1;
        while (j < tokens.length && _VOICE_FILLERS.has(tokens[j])) j++;
        const s1 = _VOICE_SUIT_MAP[tokens[j]];
        if (s1) {
          // Pattern B: "<rank> (de)? <suit>"
          pushCard(r1, s1);
          i = j + 1;
          continue;
        }
        // Pattern C: "<rank1> (y)? <rank2> ((de)? <suit> | mismo palo | distinto palo)"
        const r2 = _VOICE_RANK_MAP[tokens[j]];
        if (r2 && r2 !== r1) {
          let k = j + 1;
          while (k < tokens.length && _VOICE_FILLERS.has(tokens[k])) k++;
          const sShared = _VOICE_SUIT_MAP[tokens[k]];
          if (sShared) {
            pushCard(r1, sShared);
            pushCard(r2, sShared);
            i = k + 1;
            continue;
          }
          if ((tokens[k] === "mismo" && tokens[k + 1] === "palo") || tokens[k] === "suited") {
            out.autoCombo = { r1, r2, suited: true };
            i = tokens[k] === "mismo" ? k + 2 : k + 1;
            continue;
          }
          if (((tokens[k] === "distinto" || tokens[k] === "diferente") && tokens[k + 1] === "palo") || tokens[k] === "offsuit") {
            out.autoCombo = { r1, r2, suited: false };
            i = (tokens[k] === "distinto" || tokens[k] === "diferente") ? k + 2 : k + 1;
            continue;
          }
        }
      }
      i++;
    }

    return out;
  }

  const PokerEngine = {
    evaluateCards,
    evaluate7,
    cardToInt,
    canonicalizeStartingHand,
    describeCanonicalHand,
    calculatePotOdds,
    calculateEquityDetailed,
    analyzePostflopHand,
    analyzeBoardTexture,
    analyzeBlockers,
    explainExactOuts,
    auditVerdict,
    computeBayesianEstimate,
    buildBayesianPoolProfile,
    classifyIndividualPlayer,
    buildRivalRadar,
    solveRiverCfr,
    createAdvisor,
    splitRawHands,
    analyzeHandHistories,
    mergeMobileTxtReports,
    contrastRecordedSpots,
    deriveHandUid,
    evaluateAppHandsMoney,
    evaluateTxtSessionMoney,
    buildButtonOrder,
    parseVoiceCommand,
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = PokerEngine;
  } else {
    global.PokerEngine = PokerEngine;
  }
})(typeof window !== "undefined" ? window : globalThis);
